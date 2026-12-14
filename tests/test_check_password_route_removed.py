from types import SimpleNamespace

from django.contrib.auth.models import AnonymousUser
from django.test import SimpleTestCase
from django.urls import Resolver404, resolve

from locker_server.api.permissions.locker_permissions.user_pwd_permission import UserPwdPermission
from locker_server.api.v1_0.users.views import UserPwdViewSet


class CheckPasswordRouteRemovedTestCase(SimpleTestCase):
    """
    The unauthenticated master password check (WhiteHub #4823) must stay removed from core.
    The view action is kept because Locker Cloud subclasses UserPwdViewSet and routes it itself
    """

    def test_route_is_not_resolvable(self):
        with self.assertRaises(Resolver404):
            resolve("/v3/cystack_platform/pm/users/me/check_password")

    def test_view_action_is_kept_for_subclasses(self):
        self.assertTrue(hasattr(UserPwdViewSet, "check_password"))

    def test_anonymous_request_is_denied(self):
        request = SimpleNamespace(user=AnonymousUser(), auth=None, META={})
        view = SimpleNamespace(action="check_password")
        self.assertFalse(UserPwdPermission().has_permission(request, view))
