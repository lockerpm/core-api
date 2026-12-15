from unittest.mock import MagicMock

from django.test import SimpleTestCase

from locker_server.api.v1_0.backup_credentials.serializers import CreateBackupCredentialSerializer, \
    UpdateBackupCredentialSerializer
from locker_server.core.exceptions.user_exception import UserPasswordInvalidException
from locker_server.core.services.backup_credential_service import BackupCredentialService


class BackupCredentialSerializerTestCase(SimpleTestCase):
    def test_create_requires_main_master_password_hash(self):
        serializer = CreateBackupCredentialSerializer(data={"master_password_hash": "backup-mp"})
        self.assertFalse(serializer.is_valid())
        self.assertIn("main_master_password_hash", serializer.errors)

    def test_create_rejects_blank_main_master_password_hash(self):
        serializer = CreateBackupCredentialSerializer(data={
            "master_password_hash": "backup-mp", "main_master_password_hash": ""
        })
        self.assertFalse(serializer.is_valid())
        self.assertIn("main_master_password_hash", serializer.errors)

    def test_create_accepts_main_master_password_hash(self):
        serializer = CreateBackupCredentialSerializer(data={
            "master_password_hash": "backup-mp", "main_master_password_hash": "main-mp"
        })
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_update_requires_current_master_password_hash(self):
        serializer = UpdateBackupCredentialSerializer(data={"master_password_hash": "new-backup-mp"})
        self.assertFalse(serializer.is_valid())
        self.assertIn("current_master_password_hash", serializer.errors)

    def test_update_rejects_blank_current_master_password_hash(self):
        serializer = UpdateBackupCredentialSerializer(data={
            "master_password_hash": "new-backup-mp", "current_master_password_hash": ""
        })
        self.assertFalse(serializer.is_valid())
        self.assertIn("current_master_password_hash", serializer.errors)

    def test_update_accepts_current_master_password_hash(self):
        serializer = UpdateBackupCredentialSerializer(data={
            "master_password_hash": "new-backup-mp", "current_master_password_hash": "backup-mp"
        })
        self.assertTrue(serializer.is_valid(), serializer.errors)


class BackupCredentialServiceMasterPasswordTestCase(SimpleTestCase):
    def setUp(self):
        self.user_repository = MagicMock()
        self.backup_credential_repository = MagicMock()
        self.backup_credential_repository.count_backup_credentials.return_value = 0
        self.auth_repository = MagicMock()
        self.service = BackupCredentialService(
            user_repository=self.user_repository,
            backup_credential_repository=self.backup_credential_repository,
            auth_repository=self.auth_repository,
        )
        self.current_user = MagicMock(user_id=1)

    def _create(self, main_master_password_hash):
        return self.service.create_backup_credential(
            current_user=self.current_user,
            keys={},
            backup_credential_create_data={"master_password_hash": "backup-mp"},
            main_master_password_hash=main_master_password_hash,
        )

    def _update(self, current_master_password_hash):
        return self.service.update_backup_credential(
            backup_credential_id="bc-id",
            update_data={"master_password_hash": "new-backup-mp"},
            current_master_password_hash=current_master_password_hash,
        )

    def test_create_with_wrong_main_master_password_is_rejected(self):
        self.auth_repository.check_main_master_password.return_value = False
        with self.assertRaises(UserPasswordInvalidException):
            self._create("wrong-mp")
        self.backup_credential_repository.create_backup_credential.assert_not_called()

    def test_create_with_empty_main_master_password_is_rejected(self):
        for value in [None, ""]:
            with self.assertRaises(UserPasswordInvalidException):
                self._create(value)
        self.auth_repository.check_main_master_password.assert_not_called()
        self.backup_credential_repository.create_backup_credential.assert_not_called()

    def test_create_with_correct_main_master_password_is_created(self):
        self.auth_repository.check_main_master_password.return_value = True
        self._create("main-mp")
        self.auth_repository.check_main_master_password.assert_called_once()
        self.backup_credential_repository.create_backup_credential.assert_called_once()

    def test_update_with_wrong_current_master_password_is_rejected(self):
        self.backup_credential_repository.check_master_password.return_value = False
        with self.assertRaises(UserPasswordInvalidException):
            self._update("wrong-mp")
        self.backup_credential_repository.update_backup_credential.assert_not_called()

    def test_update_with_empty_current_master_password_is_rejected(self):
        for value in [None, ""]:
            with self.assertRaises(UserPasswordInvalidException):
                self._update(value)
        self.backup_credential_repository.check_master_password.assert_not_called()
        self.backup_credential_repository.update_backup_credential.assert_not_called()

    def test_update_with_correct_current_master_password_is_updated(self):
        self.backup_credential_repository.check_master_password.return_value = True
        self._update("backup-mp")
        self.backup_credential_repository.check_master_password.assert_called_once_with(
            backup_credential_id="bc-id", raw_password="backup-mp"
        )
        self.backup_credential_repository.update_backup_credential.assert_called_once()
