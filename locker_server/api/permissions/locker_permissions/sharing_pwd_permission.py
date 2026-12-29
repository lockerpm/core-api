from rest_framework.exceptions import ValidationError

from locker_server.api.permissions.app import APIPermission
from locker_server.shared.constants.members import *
from locker_server.shared.error_responses.error import gen_error


class SharingPwdPermission(APIPermission):
    # scope = 'cipher'

    def has_permission(self, request, view):
        is_authenticated = self.is_auth(request) and request.user.activated
        if not is_authenticated:
            return False
        if self.is_locked_by_enterprise(user=request.user):
            raise ValidationError({"non_field_errors": [gen_error("1009")]})
        return True

    def has_object_permission(self, request, view, obj):
        if view.action in ["public_key"]:
            return True
        member = self.get_team_member(user=request.user, obj=obj)
        role = member.role
        if view.action in ["leave"]:
            return role.name in [MEMBER_ROLE_ADMIN, MEMBER_ROLE_MANAGER, MEMBER_ROLE_MEMBER]

        # A pending member (invited, or accepted but not confirmed by the owner) can only leave the share
        if member.status != PM_MEMBER_STATUS_CONFIRMED:
            return False

        if view.action in ["update_role", "update_group_role", "invitation_confirm", "stop_share", "add_member",
                           "stop_share_cipher_folder", "delete_share_folder",
                           "stop_share_folder", "remove_item_share_folder", "rotate_key"]:
            return role.name in [MEMBER_ROLE_OWNER]

        elif view.action in ["add_item_share_folder", "update_share_folder"]:
            return role.name in [MEMBER_ROLE_OWNER, MEMBER_ROLE_ADMIN]
        elif view.action in ["invitation_group_confirm"]:
            return role.name in [MEMBER_ROLE_OWNER, MEMBER_ROLE_ADMIN, MEMBER_ROLE_MANAGER, MEMBER_ROLE_MEMBER]

        return role.name in [MEMBER_ROLE_OWNER, MEMBER_ROLE_ADMIN]
