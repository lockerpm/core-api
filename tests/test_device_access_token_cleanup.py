"""
Creating a device access token also deletes the expired tokens of the user. This cleanup must not lock the devices of
the user, and a database error (a deadlock) in it must not fail the login
"""
from unittest.mock import MagicMock, patch

from django.db import OperationalError
from django.test import SimpleTestCase, override_settings

from locker_server.api_orm.models.users import device_access_tokens as module
from locker_server.api_orm.models.users.device_access_tokens import DeviceAccessTokenORM
from locker_server.api_orm.models.users.devices import DeviceORM

USER_ID = 7
DEADLOCK = OperationalError(1213, "Deadlock found when trying to get lock; try restarting transaction")


class DeviceAccessTokenCleanupTestCase(SimpleTestCase):
    def setUp(self):
        self.expired_queryset = MagicMock()
        self.delete_queryset = MagicMock()
        self.objects = MagicMock()
        self.objects.filter.side_effect = lambda **kwargs: (
            self.delete_queryset if "id__in" in kwargs else self.expired_queryset
        )
        for patcher in (
            patch.object(DeviceAccessTokenORM, "objects", self.objects), patch.object(module, "now", lambda: 1000)
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        log_patcher = patch.object(module, "CyLog")
        self.cylog = log_patcher.start()
        self.addCleanup(log_patcher.stop)

    def _set_expired_ids(self, ids):
        self.expired_queryset.order_by.return_value.values_list.return_value = ids

    def test_expired_tokens_are_deleted_by_id_only(self):
        self._set_expired_ids([1, 2])
        DeviceAccessTokenORM.delete_expired(user_id=USER_ID)

        read, delete = [call.kwargs for call in self.objects.filter.call_args_list]
        self.assertEqual(read, {"device__user_id": USER_ID, "expired_time__lt": 1000})
        self.assertEqual(delete, {"id__in": [1, 2]})
        self.delete_queryset.delete.assert_called_once_with()
        self.expired_queryset.delete.assert_not_called()
        self.cylog.warning.assert_not_called()

    def test_nothing_is_deleted_without_expired_tokens(self):
        self._set_expired_ids([])
        DeviceAccessTokenORM.delete_expired(user_id=USER_ID)
        self.delete_queryset.delete.assert_not_called()

    @override_settings(SECRET_KEY="test-secret-key-with-at-least-32-bytes")
    def test_a_deadlock_in_the_cleanup_still_returns_the_new_token(self):
        self._set_expired_ids([1])
        self.delete_queryset.delete.side_effect = DEADLOCK
        device = DeviceORM(id=3, client_id="mobile", device_identifier="device-1", user_id=USER_ID)
        device._state.fields_cache["user"] = MagicMock(internal_id="internal-id", activated=True)

        with patch.object(DeviceAccessTokenORM, "save") as save:
            token = DeviceAccessTokenORM.create(device=device, access_token="access_token", credential_key="key")

        self.assertEqual(save.call_count, 2)
        self.assertEqual(token.device_id, 3)
        self.assertNotEqual(token.access_token, "access_token")
        message = self.cylog.warning.call_args.kwargs["message"]
        self.assertIn(str(USER_ID), message)
        self.assertIn("1213", message)

    def test_an_error_outside_the_database_is_raised(self):
        self._set_expired_ids([1])
        self.delete_queryset.delete.side_effect = ValueError("bug")
        with self.assertRaises(ValueError):
            DeviceAccessTokenORM.delete_expired(user_id=USER_ID)
        self.cylog.warning.assert_not_called()
