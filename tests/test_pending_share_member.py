"""
A pending member of a share (invited, or accepted but not confirmed by the owner) must not write to it, whatever the
role: the sharing endpoints, the items created in or moved to the share, and the import (WhiteHub #5283)
"""
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase, override_settings
from rest_framework import status
from rest_framework.test import APIRequestFactory, force_authenticate

from locker_server.api.permissions import app as app_permission_module
from locker_server.api.permissions.locker_permissions.sharing_pwd_permission import SharingPwdPermission
from locker_server.api.v1_0.sharing.views import SharingPwdViewSet
from locker_server.api_orm.repositories import team_member_repository as team_member_repository_module
from locker_server.api_orm.repositories.team_member_repository import TeamMemberORMRepository
from locker_server.core.entities.member.member_role import MemberRole
from locker_server.core.entities.member.team_member import TeamMember
from locker_server.core.entities.team.team import Team
from locker_server.core.exceptions.team_exception import TeamDoesNotExistException
from locker_server.core.services.cipher_service import CipherService
from locker_server.shared.constants.members import MEMBER_ROLE_ADMIN, MEMBER_ROLE_MANAGER, MEMBER_ROLE_MEMBER, \
    MEMBER_ROLE_OWNER, PM_MEMBER_STATUS_ACCEPTED, PM_MEMBER_STATUS_CONFIRMED, PM_MEMBER_STATUS_INVITED

ALL_ROLES = [MEMBER_ROLE_OWNER, MEMBER_ROLE_ADMIN, MEMBER_ROLE_MANAGER, MEMBER_ROLE_MEMBER]
PENDING_STATUSES = [PM_MEMBER_STATUS_INVITED, PM_MEMBER_STATUS_ACCEPTED]
OWNER_ACTIONS = [
    "update_role", "update_group_role", "invitation_confirm", "stop_share", "add_member", "stop_share_cipher_folder",
    "delete_share_folder", "stop_share_folder", "remove_item_share_folder", "rotate_key"
]
EDITOR_ACTIONS = ["add_item_share_folder", "update_share_folder"]
LEAVE_ROLES = [MEMBER_ROLE_ADMIN, MEMBER_ROLE_MANAGER, MEMBER_ROLE_MEMBER]


def build_member(member_status, role=MEMBER_ROLE_ADMIN):
    return TeamMember(
        team_member_id="m1", status=member_status, role=MemberRole(name=role), team=Team(team_id="1", key="share-key")
    )


class SharingPermissionTestCase(SimpleTestCase):
    def _allowed(self, action, member_status, role):
        service = MagicMock()
        service.get_team_member.return_value = build_member(member_status=member_status, role=role)
        with patch.object(app_permission_module, "team_member_service", service):
            return SharingPwdPermission().has_object_permission(
                request=MagicMock(), view=MagicMock(action=action), obj=Team(team_id="1")
            )

    def test_a_pending_member_can_only_leave(self):
        for member_status in PENDING_STATUSES:
            for role in ALL_ROLES:
                for action in OWNER_ACTIONS + EDITOR_ACTIONS + ["invitation_group_confirm", "another_action"]:
                    self.assertFalse(self._allowed(action, member_status, role), (action, member_status, role))
                self.assertEqual(self._allowed("leave", member_status, role), role in LEAVE_ROLES)

    def test_a_confirmed_member_keeps_the_rights_of_the_role(self):
        allowed_roles = {action: [MEMBER_ROLE_OWNER] for action in OWNER_ACTIONS}
        allowed_roles.update({action: [MEMBER_ROLE_OWNER, MEMBER_ROLE_ADMIN] for action in EDITOR_ACTIONS})
        allowed_roles.update({
            "invitation_group_confirm": ALL_ROLES, "leave": LEAVE_ROLES,
            "another_action": [MEMBER_ROLE_OWNER, MEMBER_ROLE_ADMIN],
        })
        for action, roles in allowed_roles.items():
            for role in ALL_ROLES:
                self.assertEqual(
                    self._allowed(action, PM_MEMBER_STATUS_CONFIRMED, role), role in roles, (action, role)
                )


@override_settings(SELF_HOSTED=False)
class SharingViewTestCase(SimpleTestCase):
    CIPHER = {"id": "c1", "name": "2.x", "notes": None, "type": 2, "secureNote": {"type": 0}}

    def _call(self, member_status, action, method, data, **kwargs):
        """
        Call the endpoint with the real permission class
        """
        sharing_service = MagicMock()
        sharing_service.get_by_id.return_value = Team(team_id="1", key="share-key")
        sharing_service.update_share_folder.return_value = MagicMock(collection_id="f1")
        member_service = MagicMock()
        member_service.get_team_member.return_value = build_member(member_status=member_status)
        request = getattr(APIRequestFactory(), method)("/sharing/1", data, format="json")
        force_authenticate(request, user=MagicMock(user_id=2), token=MagicMock())
        with patch.object(app_permission_module, "team_member_service", member_service), \
                patch.object(SharingPwdPermission, "has_permission", return_value=True), \
                patch.object(SharingPwdViewSet, "get_throttles", return_value=[]), \
                patch.object(SharingPwdViewSet, "sharing_service", sharing_service):
            response = SharingPwdViewSet.as_view({method: action})(request, pk="1", **kwargs)
        return response, getattr(sharing_service, action)

    def _assert_only_confirmed(self, action, method, data, **kwargs):
        for member_status in PENDING_STATUSES:
            response, write = self._call(member_status, action, method, data, **kwargs)
            self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN, (action, member_status))
            write.assert_not_called()
        response, write = self._call(PM_MEMBER_STATUS_CONFIRMED, action, method, data, **kwargs)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        write.assert_called_once()

    def test_rename_folder(self):
        self._assert_only_confirmed("update_share_folder", "put", {"name": "2.x"}, folder_id="f1")

    def test_add_item_to_folder(self):
        self._assert_only_confirmed("add_item_share_folder", "post", {"cipher": self.CIPHER}, folder_id="f1")

    def test_confirm_group_members(self):
        # A pending member of a group must not confirm itself with a key of its choice
        self._assert_only_confirmed(
            "invitation_group_confirm", "post", {"members": [{"user_id": 2, "key": "any"}]}, group_id="g1"
        )


class CipherServiceTestCase(SimpleTestCase):
    def setUp(self):
        self.cipher_repository = MagicMock()
        self.team_repository = MagicMock()
        self.team_repository.run_locked_share_write.side_effect = lambda team_id, key_id, write: write()
        self.team_repository.get_default_collection.return_value = None
        self.team_repository.list_team_collection_ids.return_value = ["f1"]
        self.team_member_repository = MagicMock()
        self.team_member_repository.list_group_member_roles.return_value = []
        self.service = CipherService(
            cipher_repository=self.cipher_repository, folder_repository=MagicMock(),
            team_repository=self.team_repository, team_member_repository=self.team_member_repository,
            user_plan_repository=MagicMock()
        )
        self.user = MagicMock(user_id=2)

    def _set_member(self, member_status, role=MEMBER_ROLE_ADMIN):
        self.team_member_repository.get_user_team_member.return_value = build_member(member_status, role=role)

    def _create(self):
        return self.service.create_cipher(
            user=self.user, cipher_data={"organizationId": "1", "collectionIds": ["f1"]}, view_action="create",
            check_plan=False
        )

    def _move_personal_item(self, cipher_data):
        return self.service.update_cipher(
            cipher=MagicMock(cipher_id="c1", team=None), user=self.user, cipher_data=cipher_data, view_action="update"
        )

    def test_a_pending_member_can_not_create_an_item(self):
        for member_status in PENDING_STATUSES:
            self._set_member(member_status)
            with self.assertRaises(TeamDoesNotExistException):
                self._create()
        self.cipher_repository.create_cipher.assert_not_called()

    def test_a_pending_member_can_not_move_an_item_to_the_share(self):
        # Without collectionIds, the ID of the share alone was enough
        for member_status in PENDING_STATUSES:
            self._set_member(member_status)
            for cipher_data in [{"organizationId": "1"}, {"organizationId": "1", "collectionIds": ["f1"]}]:
                with self.assertRaises(TeamDoesNotExistException):
                    self._move_personal_item(cipher_data)
        self.cipher_repository.update_cipher.assert_not_called()

    def test_the_role_of_a_group_does_not_help_a_pending_member(self):
        self.team_member_repository.list_group_member_roles.return_value = [MEMBER_ROLE_ADMIN]
        for member_status in PENDING_STATUSES:
            self._set_member(member_status, role=MEMBER_ROLE_MEMBER)
            with self.assertRaises(TeamDoesNotExistException):
                self._move_personal_item({"organizationId": "1"})
        self.cipher_repository.update_cipher.assert_not_called()

    def test_a_confirmed_member_still_writes(self):
        self._set_member(PM_MEMBER_STATUS_CONFIRMED)
        self._create()
        self.cipher_repository.create_cipher.assert_called_once()
        self._move_personal_item({"organizationId": "1", "collectionIds": ["f1"]})
        self.cipher_repository.update_cipher.assert_called_once()

    def test_personal_items_are_not_checked(self):
        self.service.create_cipher(user=self.user, cipher_data={}, view_action="create", check_plan=False)
        self._move_personal_item({})
        self.team_member_repository.get_user_team_member.assert_not_called()
        self.cipher_repository.create_cipher.assert_called_once()
        self.cipher_repository.update_cipher.assert_called_once()


class ImportAuthzMapTestCase(SimpleTestCase):
    def test_only_the_confirmed_memberships_are_read(self):
        team_member_orm = MagicMock()
        team_member_orm.objects.filter.return_value.values.return_value = [
            {"team_id": "1", "id": "m1", "role_id": MEMBER_ROLE_ADMIN, "team__key": "share-key", "team__locked": False}
        ]
        with patch.object(team_member_repository_module, "TeamMemberORM", team_member_orm):
            authz = TeamMemberORMRepository().get_user_teams_authz_map(user_id=2, team_ids=["1"])
        team_member_orm.objects.filter.assert_called_once_with(
            user_id=2, team_id__in=["1"], status=PM_MEMBER_STATUS_CONFIRMED
        )
        self.assertEqual(authz["1"]["role"], MEMBER_ROLE_ADMIN)
