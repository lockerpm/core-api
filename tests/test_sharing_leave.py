from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from locker_server.core.services.sharing_service import SharingService
from locker_server.shared.external_services.pm_sync import SYNC_EVENT_CIPHER_SHARE, SYNC_EVENT_MEMBER_REMOVE, \
    SYNC_ACTION_DELETE


@patch("locker_server.core.services.sharing_service.PwdSync")
class LeaveSharingTeamTestCase(SimpleTestCase):
    def setUp(self):
        self.repositories = {name: MagicMock() for name in [
            "sharing_repository", "team_repository", "team_member_repository", "team_group_repository",
            "user_repository", "notification_setting_repository", "device_repository", "cipher_repository",
            "folder_repository", "enterprise_repository", "enterprise_group_repository",
            "enterprise_group_member_repository",
        ]}
        self.service = SharingService(**self.repositories)
        self.user = MagicMock(user_id=2)
        self.sharing = MagicMock(team_id="10")
        member = MagicMock()
        member.role.name = "member"
        self.repositories["team_member_repository"].get_user_team_member.return_value = member
        self.repositories["sharing_repository"].leave_sharing.return_value = 2
        # A cipher share, not a folder share
        self.repositories["team_repository"].list_team_collection_ids.return_value = []

    def test_leave_cipher_share(self, pwd_sync):
        self.repositories["sharing_repository"].get_share_cipher.return_value = MagicMock(cipher_id="c1")
        self.service.leave_sharing_team(user=self.user, sharing=self.sharing)
        self.repositories["sharing_repository"].leave_sharing.assert_called_once()
        self.assertEqual(pwd_sync.call_args.kwargs["event"], SYNC_EVENT_CIPHER_SHARE)
        pwd_sync.return_value.send.assert_called_once_with(
            data={"id": "c1", "ids": ["c1"], "action": SYNC_ACTION_DELETE}
        )

    def test_leave_empty_share(self, pwd_sync):
        # The cipher of the share was deleted or moved out: leaving must not crash
        self.repositories["sharing_repository"].get_share_cipher.return_value = None
        self.service.leave_sharing_team(user=self.user, sharing=self.sharing)
        self.repositories["sharing_repository"].leave_sharing.assert_called_once()
        self.repositories["user_repository"].delete_sync_cache_data.assert_called_once_with(user_id=2)
        pwd_sync.assert_called_once_with(event=SYNC_EVENT_MEMBER_REMOVE, user_ids=[2])
        pwd_sync.return_value.send.assert_called_once_with()
