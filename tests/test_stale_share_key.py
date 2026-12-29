"""
A device that has not synced since the share key was rotated must not store data encrypted with the old key:
the revision check on the item updates, the key ID of the share checked on every write, and the sync after a rotation
"""
import base64
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase, override_settings
from rest_framework import status
from rest_framework.test import APIRequestFactory, force_authenticate

from locker_server.api.v1_0.ciphers.views import CipherPwdViewSet
from locker_server.api.v1_0.sharing.serializers import RotateSharingKeySerializer
from locker_server.api.v1_0.sharing.views import SharingPwdViewSet
from locker_server.api_orm.repositories import team_repository as team_repository_module
from locker_server.api_orm.repositories.team_repository import TeamORMRepository
from locker_server.core.exceptions.cipher_exception import CipherRevisionConflictException
from locker_server.core.exceptions.team_exception import SharingKeyChangedException
from locker_server.core.services.cipher_service import CipherService
from locker_server.core.services.sharing_rotation import RotationMemberState, RotationResult, RotationState, \
    build_rotation_plan
from locker_server.core.services.sharing_service import SharingService
from locker_server.shared.utils.app import convert_readable_date
from locker_server.shared.utils.pq_keys import is_valid_share_key_id, share_key_id_matches

PQ_KEY = "7.aGVsbG8=|d29ybGQ=|Zm9v|YmFy"
KEY_ID = base64.b64encode(b"0123456789abcdef").decode()
OTHER_KEY_ID = base64.b64encode(b"fedcba9876543210").decode()
REVISION_DATE = 1765533600
REVISION_ISO = convert_readable_date(REVISION_DATE)


def run_write(team_id, key_id, write):
    return write()


class ShareKeyIdTestCase(SimpleTestCase):
    def test_valid_key_id(self):
        self.assertEqual(len(KEY_ID), 24)
        self.assertTrue(is_valid_share_key_id(KEY_ID))
        too_short = base64.b64encode(b"0123456789abcde").decode()
        too_long = base64.b64encode(b"0123456789abcdefg").decode()
        for value in [None, "", 123, too_short, too_long, "!" * 24, "A" * 23 + "!"]:
            self.assertFalse(is_valid_share_key_id(value), value)

    def test_matches(self):
        # A share never rotated has no key ID: not checked
        self.assertTrue(share_key_id_matches(None, None))
        self.assertTrue(share_key_id_matches(None, KEY_ID))
        self.assertTrue(share_key_id_matches(KEY_ID, KEY_ID))
        # A missing value is a mismatch
        for sent in [None, "", OTHER_KEY_ID, 123]:
            self.assertFalse(share_key_id_matches(KEY_ID, sent), sent)


class RunLockedShareWriteTestCase(SimpleTestCase):
    def _run(self, stored_key_id, sent_key_id, team_id="1"):
        write = MagicMock(return_value="written")
        team_orm_model = MagicMock()
        team_orm_model.objects.select_for_update.return_value.filter.return_value.values_list.return_value. \
            first.return_value = stored_key_id
        with patch.object(team_repository_module, "TeamORM", team_orm_model), \
                patch.object(team_repository_module.transaction, "atomic", MagicMock()):
            try:
                return TeamORMRepository().run_locked_share_write(
                    team_id=team_id, key_id=sent_key_id, write=write
                ), write, team_orm_model
            except SharingKeyChangedException:
                return None, write, team_orm_model

    def test_the_share_row_is_locked_then_written(self):
        result, write, team_orm_model = self._run(stored_key_id=KEY_ID, sent_key_id=KEY_ID)
        self.assertEqual(result, "written")
        team_orm_model.objects.select_for_update.assert_called_once()
        write.assert_called_once()

    def test_a_different_or_missing_key_id_is_rejected(self):
        for sent in [OTHER_KEY_ID, None]:
            result, write, _ = self._run(stored_key_id=KEY_ID, sent_key_id=sent)
            self.assertIsNone(result)
            write.assert_not_called()

    def test_a_share_never_rotated_is_not_checked(self):
        result, write, _ = self._run(stored_key_id=None, sent_key_id=None)
        self.assertEqual(result, "written")

    def test_no_share_no_lock(self):
        result, write, team_orm_model = self._run(stored_key_id=KEY_ID, sent_key_id=None, team_id=None)
        self.assertEqual(result, "written")
        team_orm_model.objects.select_for_update.assert_not_called()


class CipherServiceTestCase(SimpleTestCase):
    def setUp(self):
        self.cipher_repository = MagicMock()
        self.team_repository = MagicMock()
        self.team_repository.run_locked_share_write.side_effect = run_write
        self.service = CipherService(
            cipher_repository=self.cipher_repository, folder_repository=MagicMock(),
            team_repository=self.team_repository, team_member_repository=MagicMock(), user_plan_repository=MagicMock()
        )
        self.team = MagicMock(team_id="t1")
        # The validations of the folder and of the team are tested elsewhere
        patchers = [
            patch.object(CipherService, "_validate_folder"),
            patch.object(CipherService, "_validated_team", side_effect=self._validated_team),
        ]
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)

    def _validated_team(self, user, data, view_action, specific_validate_collections_func=None):
        data["team"] = self.team if data.get("organizationId") else None
        return data

    def _shared_cipher(self):
        cipher = MagicMock(cipher_id="c1")
        cipher.team = self.team
        return cipher

    def _update(self, cipher, cipher_data, key_id=KEY_ID):
        # The user is not the owner: the team does not change. Skip the role checks of the collections
        with patch.object(self.service.team_member_repository, "get_user_team_member") as get_member, \
                patch.object(self.service.team_member_repository, "list_group_member_roles", return_value=[]):
            get_member.return_value.role.name = "owner"
            return self.service.update_cipher(
                cipher=cipher, user=MagicMock(user_id=1), cipher_data=cipher_data, key_id=key_id
            )

    def test_update_older_than_the_stored_revision_is_rejected(self):
        self.cipher_repository.get_revision_date_for_update.return_value = REVISION_DATE + 60
        with self.assertRaises(CipherRevisionConflictException):
            self._update(self._shared_cipher(), {"organizationId": "t1", "lastKnownRevisionDate": REVISION_ISO})
        self.cipher_repository.update_cipher.assert_not_called()
        self.team_repository.run_locked_share_write.assert_called_once()
        self.assertEqual(self.team_repository.run_locked_share_write.call_args.kwargs["team_id"], "t1")
        self.assertEqual(self.team_repository.run_locked_share_write.call_args.kwargs["key_id"], KEY_ID)

    def test_update_with_the_current_or_no_revision_date(self):
        self.cipher_repository.get_revision_date_for_update.return_value = REVISION_DATE
        for last_known in [REVISION_ISO, None]:
            self._update(self._shared_cipher(), {"organizationId": "t1", "lastKnownRevisionDate": last_known})
        self.assertEqual(self.cipher_repository.update_cipher.call_count, 2)

    def test_key_changed_is_raised(self):
        self.team_repository.run_locked_share_write.side_effect = SharingKeyChangedException
        with self.assertRaises(SharingKeyChangedException):
            self._update(self._shared_cipher(), {"organizationId": "t1"}, key_id=None)
        self.cipher_repository.update_cipher.assert_not_called()

    def test_personal_update_is_not_locked(self):
        cipher = MagicMock(cipher_id="c1", team=None)
        self._update(cipher, {"lastKnownRevisionDate": None}, key_id=None)
        self.team_repository.run_locked_share_write.assert_not_called()
        self.cipher_repository.update_cipher.assert_called_once()

    def test_create_in_a_share_is_checked(self):
        self.service.create_cipher(user=MagicMock(user_id=1), cipher_data={"organizationId": "t1"},
                                   check_plan=False, key_id=KEY_ID)
        self.team_repository.run_locked_share_write.assert_called_once()
        self.assertEqual(self.team_repository.run_locked_share_write.call_args.kwargs["team_id"], "t1")
        self.cipher_repository.create_cipher.assert_called_once()

    def test_personal_create_is_not_checked(self):
        self.service.create_cipher(user=MagicMock(user_id=1), cipher_data={}, check_plan=False)
        self.team_repository.run_locked_share_write.assert_not_called()
        self.cipher_repository.create_cipher.assert_called_once()


class SharingServiceKeyIdTestCase(SimpleTestCase):
    def setUp(self):
        self.repositories = {name: MagicMock() for name in [
            "sharing_repository", "team_repository", "team_member_repository", "team_group_repository",
            "user_repository", "notification_setting_repository", "device_repository", "cipher_repository",
            "folder_repository", "enterprise_repository", "enterprise_group_repository",
            "enterprise_group_member_repository",
        ]}
        self.repositories["team_repository"].run_locked_share_write.side_effect = run_write
        self.service = SharingService(**self.repositories)
        self.sharing = MagicMock(team_id="t1")

    def _assert_checked(self, key_id=KEY_ID):
        locked = self.repositories["team_repository"].run_locked_share_write
        locked.assert_called_once()
        self.assertEqual(locked.call_args.kwargs["team_id"], "t1")
        self.assertEqual(locked.call_args.kwargs["key_id"], key_id)

    @patch("locker_server.core.services.sharing_service.PwdSync")
    def test_rename_folder(self, pwd_sync):
        self.service.update_share_folder(user=MagicMock(user_id=1), sharing=self.sharing, folder_id="f1",
                                         new_name="2.x", key_id=KEY_ID)
        self._assert_checked()
        self.repositories["sharing_repository"].update_share_folder.assert_called_once()

    @patch("locker_server.core.services.sharing_service.PwdSync")
    def test_rename_folder_with_the_old_key(self, pwd_sync):
        self.repositories["team_repository"].run_locked_share_write.side_effect = SharingKeyChangedException
        with self.assertRaises(SharingKeyChangedException):
            self.service.update_share_folder(user=MagicMock(user_id=1), sharing=self.sharing, folder_id="f1",
                                             new_name="2.x", key_id=None)
        pwd_sync.assert_not_called()

    @patch("locker_server.core.services.sharing_service.PwdSync")
    def test_add_and_remove_items(self, pwd_sync):
        collection = MagicMock(collection_id="f1")
        collection.team.team_id = "t1"
        self.repositories["team_repository"].get_team_collection_by_id.return_value = collection
        self.repositories["cipher_repository"].get_by_id.return_value = MagicMock(cipher_id="c1", team=None, user=None)
        self.service.add_item_share_folder(user=MagicMock(user_id=1), sharing=self.sharing, folder_id="f1",
                                           cipher={"id": "c1"}, key_id=KEY_ID)
        self._assert_checked()
        self.repositories["cipher_repository"].update_cipher.assert_called_once()
        self.repositories["sharing_repository"].update_share_folder.assert_called_once()

        self.repositories["team_repository"].run_locked_share_write.reset_mock()
        self.service.remove_item_share_folder(user=MagicMock(user_id=1), sharing=self.sharing, folder_id="f1",
                                              cipher={"id": "c1"}, key_id=KEY_ID)
        self._assert_checked()

    @patch("locker_server.core.services.sharing_service.send_localized_fcm")
    @patch("locker_server.core.services.sharing_service.PwdSync")
    def test_confirm_member(self, pwd_sync, send_fcm):
        invitation = MagicMock()
        invitation.team.team_id = "t1"
        self.service.invitation_confirm(user=MagicMock(user_id=1), sharing_invitation=invitation, key=PQ_KEY,
                                        key_id=KEY_ID)
        self._assert_checked()
        self.repositories["sharing_repository"].confirm_invitation.assert_called_once()

    @patch("locker_server.core.services.sharing_service.PwdSync")
    def test_confirm_group(self, pwd_sync):
        group_member = MagicMock()
        group_member.member.user.user_id = 5
        self.repositories["team_group_repository"].list_group_members.return_value = [group_member]
        self.service.invitation_group_confirm(user=MagicMock(user_id=1), sharing=self.sharing, group_id="eg1",
                                              members=[{"user_id": 5, "key": PQ_KEY}], key_id=KEY_ID)
        self._assert_checked()
        self.repositories["sharing_repository"].confirm_invitation.assert_called_once()

    @patch("locker_server.core.services.sharing_service.PwdSync")
    def test_add_member(self, pwd_sync):
        self.repositories["sharing_repository"].add_members.return_value = ([5], [])
        self.service.add_member(user=MagicMock(user_id=1), sharing=self.sharing, members=[], groups=[],
                                key_id=KEY_ID)
        self._assert_checked()
        self.repositories["sharing_repository"].add_members.assert_called_once()


class RotationSyncTestCase(SimpleTestCase):
    def setUp(self):
        self.repositories = {name: MagicMock() for name in [
            "sharing_repository", "team_repository", "team_member_repository", "team_group_repository",
            "user_repository", "notification_setting_repository", "device_repository", "cipher_repository",
            "folder_repository", "enterprise_repository", "enterprise_group_repository",
            "enterprise_group_member_repository",
        ]}
        owner = MagicMock()
        owner.role.name = "owner"
        self.repositories["team_member_repository"].get_user_team_member.return_value = owner
        self.service = SharingService(**self.repositories)

    @patch("locker_server.core.services.sharing_service.PwdSync")
    def test_folder_share_syncs_its_items_and_folder_only(self, pwd_sync):
        self.repositories["sharing_repository"].rotate_sharing_key.return_value = RotationResult(
            deleted_user_ids=[], key_holder_user_ids=[1, 2, 3], cipher_ids=["c1", "c2"], collection_id="f1"
        )
        self.service.rotate_sharing_key(user=MagicMock(user_id=1), sharing=MagicMock(team_id="t1"),
                                        rotation_request={})
        calls = [(c.kwargs["event"], sorted(c.kwargs["user_ids"])) for c in pwd_sync.call_args_list]
        self.assertEqual(calls, [("cipher_update", [1, 2, 3]), ("collection_update", [1, 2, 3])])
        sent = [c.kwargs.get("data") for c in pwd_sync.return_value.send.call_args_list]
        self.assertEqual(sent, [{"ids": ["c1", "c2"]}, {"id": "f1"}])

    @patch("locker_server.core.services.sharing_service.PwdSync")
    def test_no_vault_sync(self, pwd_sync):
        self.repositories["sharing_repository"].rotate_sharing_key.return_value = RotationResult(
            deleted_user_ids=[], key_holder_user_ids=[2], cipher_ids=["c1"], collection_id=None
        )
        self.service.rotate_sharing_key(user=MagicMock(user_id=1), sharing=MagicMock(team_id="t1"),
                                        rotation_request={})
        events = [c.kwargs["event"] for c in pwd_sync.call_args_list]
        self.assertNotIn("sync_vault", events)
        # The owner's other devices sync too
        self.assertEqual(sorted(pwd_sync.call_args_list[0].kwargs["user_ids"]), [1, 2])


class RotationKeyIdTestCase(SimpleTestCase):
    def _data(self, **overrides):
        data = {
            "sharing_key": PQ_KEY,
            "cipher": {"id": "c1", "type": 1, "name": "2.x", "notes": None, "lastKnownRevisionDate": REVISION_ISO},
        }
        data.update(overrides)
        return data

    def test_serializer(self):
        serializer = RotateSharingKeySerializer(data=self._data(key_id=KEY_ID))
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.save()["key_id"], KEY_ID)
        # Required: a missing or null key ID is rejected
        for data in [self._data(), self._data(key_id=None)]:
            serializer = RotateSharingKeySerializer(data=data)
            self.assertFalse(serializer.is_valid())
            self.assertIn("key_id", serializer.errors)
        for key_id in ["not base64!", base64.b64encode(b"short").decode(), ""]:
            self.assertFalse(RotateSharingKeySerializer(data=self._data(key_id=key_id)).is_valid(), key_id)

    def test_plan_carries_the_key_id(self):
        state = RotationState(
            owner_member_id="owner",
            members={"owner": RotationMemberState(member_id="owner", user_id=1, key=PQ_KEY, has_pq_public_key=True)},
            group_ids=set(),
            cipher_revision_dates={"c1": REVISION_DATE},
        )
        request = {
            "sharing_key": PQ_KEY, "key_id": KEY_ID,
            "cipher": {"id": "c1", "type": 1, "data": {}, "last_known_revision_date": REVISION_ISO},
            "members": [], "groups": [], "remove_members": [],
        }
        self.assertEqual(build_rotation_plan(state, request).key_id, KEY_ID)
        request.pop("key_id")
        self.assertIsNone(build_rotation_plan(state, request).key_id)


@override_settings(SELF_HOSTED=False)
class ShareKeyChangedViewTestCase(SimpleTestCase):
    def _call(self, viewset, actions, method, path, data, kwargs, patches):
        view = viewset.as_view(actions)
        request = getattr(APIRequestFactory(), method)(path, data, format="json")
        force_authenticate(request, user=MagicMock(user_id=1), token=MagicMock())
        with patch.object(viewset, "get_permissions", return_value=[]), \
                patch.object(viewset, "get_throttles", return_value=[]):
            for patcher in patches:
                patcher.start()
            try:
                return view(request, **kwargs)
            finally:
                for patcher in patches:
                    patcher.stop()

    def test_rename_folder(self):
        service = MagicMock()
        service.update_share_folder.side_effect = SharingKeyChangedException
        response = self._call(
            SharingPwdViewSet, {"put": "update_share_folder"}, "put", "/sharing/1/folders/f1",
            {"name": "2.x", "key_id": KEY_ID}, {"pk": "1", "folder_id": "f1"}, [
                patch.object(SharingPwdViewSet, "sharing_service", service),
                patch.object(SharingPwdViewSet, "get_personal_share", return_value=MagicMock(team_id="1")),
            ]
        )
        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(response.data["code"], "share_key_changed")
        self.assertEqual(service.update_share_folder.call_args.kwargs["key_id"], KEY_ID)

    def _cipher_call(self, action, method, side_effect, data):
        service = MagicMock()
        getattr(service, "update_cipher" if action == "update" else "create_cipher").side_effect = side_effect
        serializer = MagicMock()
        serializer.save.return_value = {"organizationId": "t1"}
        cipher = MagicMock(cipher_type=1)
        kwargs = {"pk": "c1"} if action == "update" else {}
        response = self._call(
            CipherPwdViewSet, {method: action}, method, "/ciphers/c1", data, kwargs, [
                patch.object(CipherPwdViewSet, "cipher_service", service),
                patch.object(CipherPwdViewSet, "get_serializer", return_value=serializer),
                patch.object(CipherPwdViewSet, "get_object", return_value=cipher),
            ]
        )
        return response, service

    def test_cipher_update(self):
        response, service = self._cipher_call("update", "put", SharingKeyChangedException,
                                              {"keyId": KEY_ID, "lastKnownRevisionDate": REVISION_ISO})
        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(response.data["code"], "share_key_changed")
        self.assertEqual(service.update_cipher.call_args.kwargs["key_id"], KEY_ID)

        response, _ = self._cipher_call("update", "put", CipherRevisionConflictException,
                                        {"key_id": KEY_ID, "lastKnownRevisionDate": REVISION_ISO})
        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(response.data["code"], "revision_conflict")

    def test_cipher_create(self):
        response, service = self._cipher_call("vaults", "post", SharingKeyChangedException, {"key_id": KEY_ID})
        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(response.data["code"], "share_key_changed")
        self.assertEqual(service.create_cipher.call_args.kwargs["key_id"], KEY_ID)
