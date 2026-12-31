"""
The offline sync updates only the personal items of the user: an item deleted or shared from another device while the
client was offline is skipped, and does not fail the whole sync
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

# The services must be loaded before the repositories, otherwise the imports are circular
import locker_server.core.services  # noqa: F401
from locker_server.api_orm.repositories import cipher_repository as cipher_repository_module
from locker_server.api_orm.repositories.cipher_repository import CipherORMRepository
from locker_server.shared.constants.ciphers import CIPHER_TYPE_LOGIN

USER_ID = 805
OWNED_ID = "11111111-1111-4111-8111-111111111111"
MISSING_ID = "22222222-2222-4222-8222-222222222222"


def login_item(cipher_id, name="2.name"):
    return {
        "id": cipher_id, "type": CIPHER_TYPE_LOGIN, "organizationId": None, "folderId": None, "name": name,
        "notes": None, "reprompt": 0, "score": 0, "login": {"username": "2.username", "password": "2.password"},
    }


class SyncOfflineUpdateTestCase(SimpleTestCase):
    def _sync(self, ciphers, owned_ids):
        owned_ciphers = [SimpleNamespace(id=cipher_id) for cipher_id in owned_ids]
        user_orm = MagicMock(user_id=USER_ID)
        user_orm.ciphers.filter.side_effect = lambda id__in: [c for c in owned_ciphers if c.id in id__in]
        cipher_orm_model = MagicMock()
        with patch.object(CipherORMRepository, "_get_user_orm", return_value=user_orm), \
                patch.object(cipher_repository_module, "CipherORM", cipher_orm_model), \
                patch.object(cipher_repository_module, "FolderORM", MagicMock()), \
                patch.object(cipher_repository_module, "bump_account_revision_date") as bump:
            CipherORMRepository().sync_personal_cipher_offline(
                user_id=USER_ID, ciphers=ciphers, folders=[], folder_relationships=[]
            )
        bump.assert_called_once_with(user=user_orm)
        created = cipher_orm_model.objects.bulk_create.call_args.args[0]
        updated = cipher_orm_model.objects.bulk_update.call_args.args[0]
        return created, updated

    def test_the_item_of_the_user_is_updated(self):
        created, updated = self._sync([login_item(OWNED_ID, name="2.new")], owned_ids=[OWNED_ID])
        self.assertEqual(created, [])
        self.assertEqual([c.id for c in updated], [OWNED_ID])
        self.assertEqual(updated[0].data["name"], "2.new")

    def test_an_item_the_user_no_longer_has_is_skipped(self):
        created, updated = self._sync([login_item(MISSING_ID)], owned_ids=[])
        self.assertEqual(created, [])
        self.assertEqual(updated, [])

    def test_the_other_items_are_still_synced(self):
        created, updated = self._sync(
            [login_item(MISSING_ID), login_item(OWNED_ID), login_item(None)], owned_ids=[OWNED_ID]
        )
        self.assertEqual(len(created), 1)
        self.assertEqual([c.id for c in updated], [OWNED_ID])
