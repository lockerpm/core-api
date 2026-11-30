from unittest.mock import MagicMock

from django.test import SimpleTestCase

from locker_server.core.exceptions.emergency_access_exception import EmergencyAccessDoesNotExistException
from locker_server.core.services.emergency_access_service import EmergencyAccessService
from locker_server.shared.constants.ciphers import CIPHER_TYPE_MASTER_PASSWORD
from locker_server.shared.constants.emergency_access import EMERGENCY_ACCESS_TYPE_VIEW, \
    EMERGENCY_ACCESS_TYPE_TAKEOVER, EMERGENCY_ACCESS_STATUS_RECOVERY_APPROVED, \
    EMERGENCY_ACCESS_STATUS_RECOVERY_INITIATED


GRANTOR_ID = 2


def emergency_access(emergency_access_type: str, status_value: str):
    return MagicMock(
        emergency_access_type=emergency_access_type, status=status_value, grantor=MagicMock(user_id=GRANTOR_ID)
    )


class EmergencyAccessViewTestCase(SimpleTestCase):
    def setUp(self):
        self.cipher_repository = MagicMock()
        self.cipher_repository.get_multiple_by_user.return_value = [MagicMock()]
        self.team_member_repository = MagicMock()
        self.team_member_repository.list_members_by_user_id.return_value = []
        self.service = EmergencyAccessService(
            emergency_access_repository=MagicMock(),
            device_repository=MagicMock(),
            notification_setting_repository=MagicMock(),
            user_repository=MagicMock(),
            cipher_repository=self.cipher_repository,
            team_member_repository=self.team_member_repository,
        )

    def test_view_excludes_master_password_item(self):
        # The report #5068: the view grantee received the grantor's master password item (type 8)
        ciphers, team_members = self.service.view_emergency_access(
            emergency_access=emergency_access(EMERGENCY_ACCESS_TYPE_VIEW, EMERGENCY_ACCESS_STATUS_RECOVERY_APPROVED)
        )
        self.cipher_repository.get_multiple_by_user.assert_called_once_with(
            user_id=GRANTOR_ID, exclude_types=[CIPHER_TYPE_MASTER_PASSWORD]
        )
        self.assertEqual(ciphers, self.cipher_repository.get_multiple_by_user.return_value)
        self.assertEqual(team_members, [])

    def test_not_approved_or_takeover_emergency_access_can_not_view(self):
        for obj in [emergency_access(EMERGENCY_ACCESS_TYPE_VIEW, EMERGENCY_ACCESS_STATUS_RECOVERY_INITIATED),
                    emergency_access(EMERGENCY_ACCESS_TYPE_TAKEOVER, EMERGENCY_ACCESS_STATUS_RECOVERY_APPROVED)]:
            with self.assertRaises(EmergencyAccessDoesNotExistException):
                self.service.view_emergency_access(emergency_access=obj)
        self.cipher_repository.get_multiple_by_user.assert_not_called()
