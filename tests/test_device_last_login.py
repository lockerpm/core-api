"""
The last login time of a device is saved at each login, and the report of the new users still takes the first device
the user created, not the one which has not logged in for the longest time
"""
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

# The services must be loaded before the repositories: the sharing modules import each other
import locker_server.core.services  # noqa: F401
from locker_server.api_orm.repositories import device_repository as module
from locker_server.api_orm.repositories.device_repository import DeviceORMRepository
from locker_server.api_orm.repositories.user_repository import UserORMRepository

DeviceORM = module.DeviceORM


class DeviceLastLoginTestCase(SimpleTestCase):
    def setUp(self):
        for patcher in (
            patch.object(DeviceORM, "objects", MagicMock()), patch.object(DeviceORM, "save", autospec=True),
            patch.object(module, "ModelParser")
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        module.ModelParser.user_parser.return_value.parse_device.side_effect = lambda device_orm: device_orm

    def test_the_last_login_is_the_only_saved_field(self):
        device_orm = DeviceORM(id=3, user_id=7, fcm_id="fcm")
        DeviceORM.objects.get.return_value = device_orm

        device = DeviceORMRepository().set_last_login(device_id=3, last_login=1000)

        self.assertEqual(device.last_login, 1000)
        DeviceORM.save.assert_called_once_with(device_orm, update_fields=["last_login"])

    def test_a_missing_device_is_not_saved(self):
        DeviceORM.objects.get.side_effect = DeviceORM.DoesNotExist
        self.assertIsNone(DeviceORMRepository().set_last_login(device_id=3, last_login=1000))
        DeviceORM.save.assert_not_called()


class NewUsersFirstDeviceTestCase(SimpleTestCase):
    def test_the_first_device_is_the_first_created_one(self):
        annotations = UserORMRepository().list_new_users().query.annotations
        for name in ("first_device_client_id", "first_device_name"):
            self.assertEqual(annotations[name].query.order_by, ("created_time",), name)
