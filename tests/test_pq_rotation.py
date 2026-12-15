from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase, override_settings
from rest_framework import status
from rest_framework.test import APIRequestFactory, force_authenticate

from locker_server.api.sub.notifications.serializers import UpdateNotificationSerializer
from locker_server.api.v1_0.emergency_access.serializers import UpdateEmergencyAccessKeySerializer
from locker_server.api.v1_0.sharing.serializers import RotateSharingKeySerializer
from locker_server.api.v1_0.sharing.views import SharingPwdViewSet
from locker_server.core.exceptions.cipher_exception import CipherRevisionConflictException
from locker_server.core.exceptions.emergency_access_exception import EmergencyAccessRecoveryInProgressException, \
    EmergencyAccessKeyInvalidException
from locker_server.core.exceptions.team_exception import SharingRotateInvalidException, \
    SharingMembersChangedException
from locker_server.core.services.cipher_service import CipherService
from locker_server.core.services.emergency_access_service import EmergencyAccessService
from locker_server.core.services.sharing_rotation import RotationMemberState, RotationState, build_rotation_plan
from locker_server.core.services.sharing_service import SharingService
from locker_server.shared.constants.emergency_access import EMERGENCY_ACCESS_STATUS_CONFIRMED, \
    EMERGENCY_ACCESS_STATUS_RECOVERY_INITIATED, EMERGENCY_ACCESS_STATUS_RECOVERY_APPROVED
from locker_server.shared.utils.app import convert_readable_date
from locker_server.shared.utils.pq_keys import get_key_type, is_pq_wrapped_key, revision_date_matches, \
    revision_date_is_before


PQ_KEY = "7.aGVsbG8=|d29ybGQ=|Zm9v|YmFy"
RSA_KEY = "4.cnNhLWtleQ=="
OLD_RSA_KEY = "cnNhLWtleS13aXRob3V0LXByZWZpeA=="
REVISION_DATE = 1765533600
REVISION_ISO = convert_readable_date(REVISION_DATE)


class KeyTypeTestCase(SimpleTestCase):
    def test_key_type(self):
        self.assertIsNone(get_key_type(None))
        self.assertIsNone(get_key_type(""))
        self.assertEqual(get_key_type(PQ_KEY), 7)
        self.assertEqual(get_key_type(RSA_KEY), 4)
        self.assertEqual(get_key_type("6.abc|def"), 6)
        # The old RSA format has no prefix: it must not come back as None
        self.assertEqual(get_key_type(OLD_RSA_KEY), 3)

    def test_pq_wrapped_key(self):
        self.assertTrue(is_pq_wrapped_key(PQ_KEY))
        for key in [None, "", RSA_KEY, OLD_RSA_KEY, "7.", "7.abc def", "7." + "A" * 9000]:
            self.assertFalse(is_pq_wrapped_key(key), key)

    def test_revision_dates(self):
        self.assertTrue(revision_date_matches(REVISION_DATE, REVISION_ISO))
        self.assertTrue(revision_date_matches(REVISION_DATE, REVISION_ISO[:19] + "Z"))
        self.assertFalse(revision_date_matches(REVISION_DATE + 1, REVISION_ISO))
        self.assertFalse(revision_date_matches(REVISION_DATE, None))
        self.assertFalse(revision_date_matches(REVISION_DATE, "not a date"))
        self.assertTrue(revision_date_is_before(REVISION_ISO, REVISION_DATE + 60))
        self.assertFalse(revision_date_is_before(REVISION_ISO, REVISION_DATE))
        self.assertFalse(revision_date_is_before(None, REVISION_DATE))


def member(member_id, key=RSA_KEY, user_id=None, pq=True, group_ids=None):
    return RotationMemberState(
        member_id=member_id, user_id=user_id, key=key, has_pq_public_key=pq, group_ids=group_ids or []
    )


def cipher_data(cipher_id="c1", revision=REVISION_ISO):
    return {"id": cipher_id, "type": 1, "data": {"name": "2.x"}, "last_known_revision_date": revision}


class BuildRotationPlanTestCase(SimpleTestCase):
    def setUp(self):
        self.state = RotationState(
            owner_member_id="owner",
            members={
                "owner": member("owner", user_id=1),
                "m1": member("m1", user_id=2),
                "m2": member("m2", user_id=3),
                # Invited, without a key: does not need to be listed
                "invited": member("invited", key=None, user_id=None, pq=False),
                "g1": member("g1", user_id=4, group_ids=["eg1"]),
            },
            group_ids={"eg1"},
            cipher_revision_dates={"c1": REVISION_DATE},
        )
        self.request = {
            "sharing_key": PQ_KEY,
            "cipher": cipher_data(),
            "members": [{"id": "m1", "key": PQ_KEY}],
            "groups": [{"id": "eg1", "members": [{"user_id": 4, "key": PQ_KEY}]}],
            "remove_members": ["m2"],
        }

    def test_plan(self):
        plan = build_rotation_plan(self.state, self.request)
        self.assertEqual(plan.sharing_key, PQ_KEY)
        self.assertEqual(plan.member_keys, {"m1": PQ_KEY, "g1": PQ_KEY})
        self.assertEqual(plan.deleted_member_ids, ["m2"])
        self.assertEqual(plan.moved_to_group_member_ids, [])
        self.assertEqual(list(plan.ciphers.keys()), ["c1"])
        self.assertIsNone(plan.folder_name)

    def test_member_holding_a_key_must_be_listed(self):
        self.request["remove_members"] = []
        with self.assertRaises(SharingMembersChangedException):
            build_rotation_plan(self.state, self.request)

    def test_group_member_holding_a_key_must_be_listed(self):
        self.request["groups"] = []
        with self.assertRaises(SharingMembersChangedException):
            build_rotation_plan(self.state, self.request)

    def test_unknown_member_or_group(self):
        for change in [{"members": [{"id": "gone", "key": PQ_KEY}]},
                       {"groups": [{"id": "eg-gone", "members": []}]},
                       {"remove_members": ["m2", "gone"]}]:
            with self.assertRaises(SharingMembersChangedException):
                build_rotation_plan(self.state, {**self.request, **change})

    def test_member_without_key_can_not_get_one(self):
        self.request["members"].append({"id": "invited", "key": PQ_KEY})
        with self.assertRaises(SharingMembersChangedException):
            build_rotation_plan(self.state, self.request)

    def test_member_without_pq_public_key(self):
        self.state.members["m1"].has_pq_public_key = False
        with self.assertRaises(SharingRotateInvalidException):
            build_rotation_plan(self.state, self.request)

    def test_owner_can_not_be_listed_or_removed(self):
        for change in [{"members": [{"id": "owner", "key": PQ_KEY}]}, {"remove_members": ["m2", "owner"]}]:
            with self.assertRaises(SharingRotateInvalidException):
                build_rotation_plan(self.state, {**self.request, **change})

    def test_member_given_a_key_and_removed(self):
        self.request["remove_members"] = ["m2", "m1"]
        with self.assertRaises(SharingRotateInvalidException):
            build_rotation_plan(self.state, self.request)

    def test_two_different_keys(self):
        self.state.members["m1"].group_ids = ["eg1"]
        self.request["groups"][0]["members"].append({"user_id": 2, "key": "7.b3RoZXI="})
        with self.assertRaises(SharingRotateInvalidException):
            build_rotation_plan(self.state, self.request)

    def test_removed_member_in_a_group_stays_with_a_new_key(self):
        self.state.members["m2"].group_ids = ["eg1"]
        # Without a key from the group: an RSA copy would be left behind
        with self.assertRaises(SharingMembersChangedException):
            build_rotation_plan(self.state, self.request)
        self.request["groups"][0]["members"].append({"user_id": 3, "key": PQ_KEY})
        plan = build_rotation_plan(self.state, self.request)
        self.assertEqual(plan.moved_to_group_member_ids, ["m2"])
        self.assertEqual(plan.deleted_member_ids, [])
        self.assertEqual(plan.member_keys["m2"], PQ_KEY)

    def test_every_cipher_is_required(self):
        self.state.cipher_revision_dates["c2"] = REVISION_DATE
        with self.assertRaises(SharingRotateInvalidException):
            build_rotation_plan(self.state, self.request)

    def test_revision_conflict(self):
        self.request["cipher"] = cipher_data(revision=convert_readable_date(REVISION_DATE - 10))
        with self.assertRaises(CipherRevisionConflictException):
            build_rotation_plan(self.state, self.request)

    def test_folder_share(self):
        self.state.collection_id = "col1"
        self.state.cipher_revision_dates = {"c1": REVISION_DATE, "c2": REVISION_DATE}
        request = {**self.request, "cipher": None, "folder": {
            "id": "col1", "name": "2.folder", "ciphers": [cipher_data("c1"), cipher_data("c2")]
        }}
        plan = build_rotation_plan(self.state, request)
        self.assertEqual(plan.folder_name, "2.folder")
        self.assertEqual(set(plan.ciphers.keys()), {"c1", "c2"})
        # A cipher is sent for a folder share
        with self.assertRaises(SharingRotateInvalidException):
            build_rotation_plan(self.state, self.request)
        # Another folder
        with self.assertRaises(SharingRotateInvalidException):
            build_rotation_plan(self.state, {**request, "folder": {**request["folder"], "id": "col2"}})


class RotateSharingKeySerializerTestCase(SimpleTestCase):
    def _data(self, **overrides):
        data = {
            "sharing_key": PQ_KEY,
            "cipher": {"id": "c1", "type": 1, "name": "2.x", "notes": None, "lastKnownRevisionDate": REVISION_ISO},
            "members": [{"id": "m1", "key": PQ_KEY}],
            "groups": [{"id": "eg1", "members": [{"username": "a@example.com", "key": PQ_KEY}]}],
            "remove_members": ["m2"],
        }
        data.update(overrides)
        return data

    def test_valid(self):
        serializer = RotateSharingKeySerializer(data=self._data())
        self.assertTrue(serializer.is_valid(), serializer.errors)
        request = serializer.save()
        self.assertEqual(request["cipher"]["last_known_revision_date"], REVISION_ISO)
        self.assertEqual(request["groups"][0]["members"][0]["username"], "a@example.com")
        self.assertEqual(request["remove_members"], ["m2"])

    def test_every_key_must_be_type_7(self):
        for overrides in [{"sharing_key": RSA_KEY}, {"members": [{"id": "m1", "key": RSA_KEY}]},
                          {"groups": [{"id": "eg1", "members": [{"username": "a@example.com", "key": OLD_RSA_KEY}]}]}]:
            serializer = RotateSharingKeySerializer(data=self._data(**overrides))
            self.assertFalse(serializer.is_valid(), overrides)

    def test_cipher_or_folder(self):
        self.assertFalse(RotateSharingKeySerializer(data=self._data(cipher=None)).is_valid())
        both = self._data(folder={"id": "f", "name": "2.x", "ciphers": []})
        self.assertFalse(RotateSharingKeySerializer(data=both).is_valid())

    def test_last_known_revision_date_is_required(self):
        cipher = {"id": "c1", "type": 1, "name": "2.x", "notes": None}
        self.assertFalse(RotateSharingKeySerializer(data=self._data(cipher=cipher)).is_valid())


@override_settings(SELF_HOSTED=False)
class RotateKeyViewTestCase(SimpleTestCase):
    def _post(self, side_effect=None):
        service = MagicMock()
        service.rotate_sharing_key.side_effect = side_effect
        view = SharingPwdViewSet.as_view({"post": "rotate_key"})
        request = APIRequestFactory().post("/v3/cystack_platform/pm/sharing/1/rotate_key", {
            "sharing_key": PQ_KEY,
            "cipher": {"id": "c1", "type": 1, "name": "2.x", "notes": None, "lastKnownRevisionDate": REVISION_ISO},
        }, format="json")
        force_authenticate(request, user=MagicMock(user_id=1), token=MagicMock())
        with patch.object(SharingPwdViewSet, "sharing_service", service), \
                patch.object(SharingPwdViewSet, "get_personal_share", return_value=MagicMock(team_id="1")), \
                patch.object(SharingPwdViewSet, "get_permissions", return_value=[]), \
                patch.object(SharingPwdViewSet, "get_throttles", return_value=[]):
            return view(request, pk="1"), service

    def test_rotated(self):
        response, service = self._post()
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data, {})
        service.rotate_sharing_key.assert_called_once()

    def test_errors(self):
        cases = [
            (SharingRotateInvalidException(details={"members": ["x"]}), status.HTTP_400_BAD_REQUEST, None),
            (SharingMembersChangedException, status.HTTP_409_CONFLICT, "members_changed"),
            (CipherRevisionConflictException, status.HTTP_409_CONFLICT, "revision_conflict"),
        ]
        for error, status_code, code in cases:
            response, _ = self._post(side_effect=error)
            self.assertEqual(response.status_code, status_code)
            if code:
                self.assertEqual(response.data["code"], code)


class SharingServiceTestCase(SimpleTestCase):
    def setUp(self):
        self.repositories = {name: MagicMock() for name in [
            "sharing_repository", "team_repository", "team_member_repository", "team_group_repository",
            "user_repository", "notification_setting_repository", "device_repository", "cipher_repository",
            "folder_repository", "enterprise_repository", "enterprise_group_repository",
            "enterprise_group_member_repository",
        ]}
        self.service = SharingService(**self.repositories)

    def test_list_my_share_key_types(self):
        team = MagicMock(team_id="1", key=PQ_KEY)
        team.name = "share"
        self.repositories["sharing_repository"].list_my_personal_share_teams.return_value = [team]
        direct_member = MagicMock(key=OLD_RSA_KEY, user=None, email="a@example.com")
        direct_member.role.name = "member"
        self.repositories["team_member_repository"].list_member_by_teams.return_value = [direct_member]
        self.repositories["team_member_repository"].get_user_team_member.return_value = MagicMock(key=PQ_KEY)
        group = MagicMock()
        group.role.name = "member"
        self.repositories["team_group_repository"].list_groups_by_sharing_id.return_value = [group]
        group_member = MagicMock()
        group_member.member = MagicMock(key=None, status="invited", email="b@example.com", user=None)
        self.repositories["team_group_repository"].list_group_members.return_value = [group_member]

        with patch.object(SharingService, "get_personal_share_type", return_value="Edit"):
            teams = self.service.list_my_share(user_id=1)

        self.assertEqual(teams[0]["owner_key_type"], 7)
        self.assertEqual(teams[0]["members"][0]["key_type"], 3)
        self.assertIsNone(teams[0]["groups"][0]["members"][0]["key_type"])

    @patch("locker_server.core.services.sharing_service.PwdSync")
    def test_rotate_requires_the_owner(self, pwd_sync):
        owner = MagicMock()
        owner.role.name = "admin"
        self.repositories["team_member_repository"].get_user_team_member.return_value = owner
        from locker_server.core.exceptions.team_exception import TeamDoesNotExistException
        with self.assertRaises(TeamDoesNotExistException):
            self.service.rotate_sharing_key(user=MagicMock(user_id=1), sharing=MagicMock(team_id="1"),
                                            rotation_request={})
        self.repositories["sharing_repository"].rotate_sharing_key.assert_not_called()

    @patch("locker_server.core.services.sharing_service.PwdSync")
    def test_rotate_syncs_the_members(self, pwd_sync):
        owner = MagicMock()
        owner.role.name = "owner"
        self.repositories["team_member_repository"].get_user_team_member.return_value = owner
        self.repositories["sharing_repository"].rotate_sharing_key.return_value = [5]
        self.service.rotate_sharing_key(user=MagicMock(user_id=1), sharing=MagicMock(team_id="1"), rotation_request={})
        self.repositories["sharing_repository"].rotate_sharing_key.assert_called_once()
        self.repositories["user_repository"].delete_sync_cache_data.assert_any_call(user_id=5)
        self.assertEqual(pwd_sync.call_count, 2)


class StaleCipherUpdateTestCase(SimpleTestCase):
    def setUp(self):
        self.service = CipherService(
            cipher_repository=MagicMock(), folder_repository=MagicMock(), team_repository=MagicMock(),
            team_member_repository=MagicMock(), user_plan_repository=MagicMock()
        )

    def test_update_older_than_the_rotation_is_rejected(self):
        cipher = MagicMock()
        cipher.team.key_rotation_date = REVISION_DATE + 60
        with self.assertRaises(CipherRevisionConflictException):
            self.service.update_cipher(cipher=cipher, user=MagicMock(user_id=1),
                                       cipher_data={"lastKnownRevisionDate": REVISION_ISO})
        self.service.cipher_repository.update_cipher.assert_not_called()

    def test_update_is_not_checked_without_rotation_or_date(self):
        for key_rotation_date, last_known in [(None, REVISION_ISO), (REVISION_DATE + 60, None),
                                              (REVISION_DATE, REVISION_ISO)]:
            cipher = MagicMock()
            cipher.team.key_rotation_date = key_rotation_date
            with patch.object(CipherService, "_validate_folder", side_effect=RuntimeError("checked")):
                with self.assertRaisesMessage(RuntimeError, "checked"):
                    self.service.update_cipher(cipher=cipher, user=MagicMock(user_id=1),
                                               cipher_data={"lastKnownRevisionDate": last_known})


class EmergencyAccessKeyTestCase(SimpleTestCase):
    def setUp(self):
        self.repository = MagicMock()
        self.service = EmergencyAccessService(
            emergency_access_repository=self.repository, device_repository=MagicMock(),
            notification_setting_repository=MagicMock(), user_repository=MagicMock(),
            cipher_repository=MagicMock(), team_member_repository=MagicMock(),
        )

    def _emergency_access(self, status_value=EMERGENCY_ACCESS_STATUS_CONFIRMED, key=RSA_KEY, pq_public_key="pub"):
        return MagicMock(status=status_value, key_encrypted=key, grantee=MagicMock(pq_public_key=pq_public_key))

    def test_replaced(self):
        emergency_access = self._emergency_access()
        self.service.update_emergency_access_key(emergency_access=emergency_access, key=PQ_KEY)
        self.repository.update_key_encrypted.assert_called_once_with(emergency_access, key_encrypted=PQ_KEY)

    def test_recovery_in_progress(self):
        for status_value in [EMERGENCY_ACCESS_STATUS_RECOVERY_INITIATED, EMERGENCY_ACCESS_STATUS_RECOVERY_APPROVED]:
            with self.assertRaises(EmergencyAccessRecoveryInProgressException):
                self.service.update_emergency_access_key(self._emergency_access(status_value=status_value), PQ_KEY)
        self.repository.update_key_encrypted.assert_not_called()

    def test_no_key_or_no_pq_public_key(self):
        for emergency_access in [self._emergency_access(key=None), self._emergency_access(pq_public_key=None),
                                 MagicMock(status=EMERGENCY_ACCESS_STATUS_CONFIRMED, key_encrypted=RSA_KEY,
                                           grantee=None)]:
            with self.assertRaises(EmergencyAccessKeyInvalidException):
                self.service.update_emergency_access_key(emergency_access, PQ_KEY)

    def test_key_must_be_type_7(self):
        self.assertTrue(UpdateEmergencyAccessKeySerializer(data={"key": PQ_KEY}).is_valid())
        self.assertFalse(UpdateEmergencyAccessKeySerializer(data={"key": RSA_KEY}).is_valid())


class NotificationMetadataTestCase(SimpleTestCase):
    def test_added_emails(self):
        serializer = UpdateNotificationSerializer(data={
            "read": True, "metadata": {"clicked": False, "added_emails": ["a@example.com"], "sharing_id": "1"}
        })
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data["metadata"],
                         {"clicked": False, "added_emails": ["a@example.com"]})
        self.assertFalse(UpdateNotificationSerializer(data={
            "read": True, "metadata": {"added_emails": ["not an email"]}
        }).is_valid())
