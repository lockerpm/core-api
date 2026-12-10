import base64
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase, override_settings
from rest_framework import status
from rest_framework.test import APIRequestFactory, force_authenticate

from locker_server.api.v1_0.sync.serializers import SyncProfileSerializer
from locker_server.api.v1_0.users.serializers import UserPQKeysSerializer, UserRegisterSerializer, \
    UserResetPasswordSerializer
from locker_server.api.v1_0.users.views import UserPwdViewSet
from locker_server.core.entities.user.user import User
from locker_server.core.exceptions.user_exception import UserAuthFailedException, UserPQKeyAlreadyExistsException
from locker_server.core.services.user_service import UserService
from locker_server.shared.constants.account import PQ_PUBLIC_KEY_SIZE
from locker_server.shared.utils.app import camel_snake_data


PQ_PUBLIC_KEY = base64.b64encode(b"\x01" * PQ_PUBLIC_KEY_SIZE).decode()
PQ_PRIVATE_KEY = "2.aXZpdml2aXZpdml2aXY=|ZGF0YWRhdGFkYXRhZGF0YQ==|bWFjbWFjbWFjbWFjbWFjbWFjbWFjbWFjbWFjbWE="
PQ_KEYS = {"public_key": PQ_PUBLIC_KEY, "encrypted_private_key": PQ_PRIVATE_KEY}


def user_service(user_repository=None, auth_repository=None, **repositories) -> UserService:
    params = {
        name: MagicMock() for name in [
            "device_repository", "device_access_token_repository", "user_plan_repository", "payment_repository",
            "plan_repository", "team_repository", "team_member_repository", "cipher_repository",
            "enterprise_repository", "enterprise_member_repository", "enterprise_policy_repository",
            "notification_setting_repository", "factor2_method_repository", "device_factor2_repository",
        ]
    }
    params.update(repositories)
    return UserService(
        user_repository=user_repository or MagicMock(), auth_repository=auth_repository or MagicMock(), **params
    )


class PQKeysSerializerTestCase(SimpleTestCase):
    def _upload_serializer(self, **overrides):
        data = {"master_password_hash": "hash", **PQ_KEYS, **overrides}
        return UserPQKeysSerializer(data=data)

    def test_valid_pair(self):
        serializer = self._upload_serializer()
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_public_key_must_be_base64(self):
        serializer = self._upload_serializer(public_key="not base64 !!")
        self.assertFalse(serializer.is_valid())
        self.assertIn("public_key", serializer.errors)

    def test_public_key_must_have_the_fixed_size(self):
        for size in [PQ_PUBLIC_KEY_SIZE - 1, PQ_PUBLIC_KEY_SIZE + 1]:
            serializer = self._upload_serializer(public_key=base64.b64encode(b"\x01" * size).decode())
            self.assertFalse(serializer.is_valid())
            self.assertIn("public_key", serializer.errors)

    def test_encrypted_private_key_must_be_enc_string_type_2(self):
        for value in ["0.abc|def|ghi", "2.abc|def", "2.abc|def|ghi|jkl", "2.a b|def|ghi", "2.abc|d\nef|ghi"]:
            serializer = self._upload_serializer(encrypted_private_key=value)
            self.assertFalse(serializer.is_valid(), value)
            self.assertIn("encrypted_private_key", serializer.errors)

    def test_encrypted_private_key_max_length(self):
        serializer = self._upload_serializer(encrypted_private_key="2." + "A" * 512 + "|B|C")
        self.assertFalse(serializer.is_valid())
        self.assertIn("encrypted_private_key", serializer.errors)

    def test_master_password_hash_is_required(self):
        serializer = UserPQKeysSerializer(data=PQ_KEYS)
        self.assertFalse(serializer.is_valid())
        self.assertIn("master_password_hash", serializer.errors)

    def test_pq_keys_is_optional_on_register_and_reset_password(self):
        register_data = {
            "email": "user@example.com", "key": "2.key", "master_password_hash": "hash", "master_password_hint": "",
            "keys": {"public_key": "rsa", "encrypted_private_key": "2.rsa"},
        }
        reset_data = {
            "token": "token", "new_password": "hash", "login_method": "password",
            "keys": {"public_key": "rsa", "encrypted_private_key": "2.rsa"},
        }
        for serializer_class, data in [(UserRegisterSerializer, register_data),
                                       (UserResetPasswordSerializer, reset_data)]:
            without_pq = serializer_class(data=data)
            self.assertTrue(without_pq.is_valid(), without_pq.errors)
            self.assertIsNone(without_pq.validated_data.get("pq_keys"))

            with_pq = serializer_class(data={**data, "pq_keys": PQ_KEYS})
            self.assertTrue(with_pq.is_valid(), with_pq.errors)
            self.assertEqual(dict(with_pq.validated_data["pq_keys"]), PQ_KEYS)

            invalid_pq = serializer_class(data={**data, "pq_keys": {**PQ_KEYS, "public_key": "AAAA"}})
            self.assertFalse(invalid_pq.is_valid())
            self.assertIn("pq_keys", invalid_pq.errors)


class PQKeysServiceTestCase(SimpleTestCase):
    def setUp(self):
        self.user = User(user_id=1, email="user@example.com", activated=True)
        self.user_repository = MagicMock()
        self.auth_repository = MagicMock()
        self.service = user_service(user_repository=self.user_repository, auth_repository=self.auth_repository)

    def _upload(self):
        self.service.upload_pq_keys(
            user=self.user, master_password_hash="hash",
            public_key=PQ_PUBLIC_KEY, encrypted_private_key=PQ_PRIVATE_KEY
        )

    def test_upload_wrong_master_password(self):
        self.auth_repository.check_master_password.return_value = False
        with self.assertRaises(UserAuthFailedException):
            self._upload()
        self.user_repository.set_pq_keys_if_absent.assert_not_called()

    def test_upload_never_overwrites_an_existing_pair(self):
        self.auth_repository.check_master_password.return_value = True
        self.user_repository.set_pq_keys_if_absent.return_value = False
        with self.assertRaises(UserPQKeyAlreadyExistsException):
            self._upload()
        self.user_repository.delete_sync_cache_data.assert_not_called()

    def test_upload_stores_the_pair_and_clears_sync_cache(self):
        self.auth_repository.check_master_password.return_value = True
        self.user_repository.set_pq_keys_if_absent.return_value = True
        self._upload()
        self.user_repository.set_pq_keys_if_absent.assert_called_once_with(
            user_id=1, pq_public_key=PQ_PUBLIC_KEY, pq_encrypted_private_key=PQ_PRIVATE_KEY
        )
        self.user_repository.delete_sync_cache_data.assert_called_once_with(user_id=1)

    def _reset_password(self, **kwargs):
        member = MagicMock(user=self.user)
        with patch.object(UserService, "check_reset_password_token", return_value=member):
            self.service.reset_password_by_token(
                secret="secret", token_value="token", new_password="hash", new_key="2.key",
                keys={"public_key": "rsa", "encrypted_private_key": "2.rsa"}, **kwargs
            )
        return self.user_repository.update_user.call_args.kwargs["user_update_data"]

    def test_reset_password_replaces_the_pair(self):
        update_data = self._reset_password(pq_keys=PQ_KEYS)
        self.assertEqual(update_data["pq_public_key"], PQ_PUBLIC_KEY)
        self.assertEqual(update_data["pq_encrypted_private_key"], PQ_PRIVATE_KEY)
        self.user_repository.delete_sync_cache_data.assert_called_once_with(user_id=1)

    def test_reset_password_without_pq_keys_clears_the_old_pair(self):
        update_data = self._reset_password()
        self.assertIn("pq_public_key", update_data)
        self.assertIsNone(update_data["pq_public_key"])
        self.assertIsNone(update_data["pq_encrypted_private_key"])

    def _register(self, **kwargs):
        self.user_repository.retrieve_or_create_by_email.return_value = (User(user_id=1, activated=False), False)
        self.user_repository.update_user.return_value = self.user
        with patch.object(UserService, "get_current_plan") as get_current_plan:
            get_current_plan.return_value.pm_plan.alias = "pm_free"
            self.service.register_user(
                user_id="user@example.com", master_password_hash="hash", key="2.key",
                keys={"public_key": "rsa", "encrypted_private_key": "2.rsa"}, default_plan=None, **kwargs
            )
        return self.user_repository.update_user.call_args.kwargs["user_update_data"]

    def test_access_token_result_has_pq_private_key(self):
        user = User(user_id=1, key="2.key", private_key="2.rsa", pq_encrypted_private_key=PQ_PRIVATE_KEY)
        with patch.object(UserService, "check_reset_password_token", return_value=MagicMock(user=user)):
            result = self.service.gen_access_token_by_reset_password_token(token_value="token", secret="secret")
        self.assertEqual(result["private_key"], "2.rsa")
        self.assertEqual(result["pq_private_key"], PQ_PRIVATE_KEY)

    def test_register_stores_the_pair(self):
        update_data = self._register(pq_keys=PQ_KEYS)
        self.assertEqual(update_data["pq_public_key"], PQ_PUBLIC_KEY)
        self.assertEqual(update_data["pq_encrypted_private_key"], PQ_PRIVATE_KEY)

    def test_register_without_pq_keys_clears_a_stale_pair(self):
        update_data = self._register()
        self.assertIsNone(update_data["pq_public_key"])
        self.assertIsNone(update_data["pq_encrypted_private_key"])


class PQKeysResponseTestCase(SimpleTestCase):
    def test_sync_profile_returns_camel_case_pq_private_key(self):
        user = User(user_id=1, private_key="2.rsa", pq_encrypted_private_key=PQ_PRIVATE_KEY)
        context = {
            "list_member_by_user_func": MagicMock(return_value=[]),
            "list_group_member_roles_func": MagicMock(return_value=[]),
        }
        data = camel_snake_data(SyncProfileSerializer(user, context=context).data, snake_to_camel=True)
        self.assertEqual(data["pqPrivateKey"], PQ_PRIVATE_KEY)
        self.assertEqual(data["privateKey"], "2.rsa")

    def test_sync_profile_pq_private_key_is_null_without_pair(self):
        context = {
            "list_member_by_user_func": MagicMock(return_value=[]),
            "list_group_member_roles_func": MagicMock(return_value=[]),
        }
        data = SyncProfileSerializer(User(user_id=1), context=context).data
        self.assertIn("pq_private_key", data)
        self.assertIsNone(data["pq_private_key"])


@override_settings(SELF_HOSTED=True, SECRET_KEY="test-secret")
class PQKeysViewTestCase(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.user = User(user_id=1, email="user@example.com", activated=True)
        self.request_data = {"master_password_hash": "hash", **PQ_KEYS}

    def _post(self, user_service_mock, data=None):
        view = UserPwdViewSet.as_view({"post": "pq_keys"})
        request = self.factory.post(
            "/v3/cystack_platform/pm/users/me/pq_keys", data or self.request_data, format="json"
        )
        force_authenticate(request, user=self.user, token=MagicMock())
        with patch.object(UserPwdViewSet, "user_service", user_service_mock), \
                patch.object(UserPwdViewSet, "get_throttles", return_value=[]):
            return view(request)

    def test_stored(self):
        service = MagicMock()
        response = self._post(service)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data, {})
        service.upload_pq_keys.assert_called_once_with(
            user=self.user, master_password_hash="hash",
            public_key=PQ_PUBLIC_KEY, encrypted_private_key=PQ_PRIVATE_KEY,
        )

    def test_validation_failed(self):
        service = MagicMock()
        response = self._post(service, data={**self.request_data, "public_key": "AAAA"})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        service.upload_pq_keys.assert_not_called()

    def test_wrong_master_password(self):
        service = MagicMock()
        service.upload_pq_keys.side_effect = UserAuthFailedException
        response = self._post(service)
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertIn("master_password_hash", response.data["details"])

    def test_already_exists(self):
        service = MagicMock()
        service.upload_pq_keys.side_effect = UserPQKeyAlreadyExistsException
        response = self._post(service)
        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)


class PQWrappedKeyLengthTestCase(SimpleTestCase):
    # A key wrapped with the post-quantum public key (EncString type 7) is ~2.5k chars, see the sharing 500 error
    PQ_WRAPPED_KEY = "7." + "A" * 2400 + "|" + "B" * 24 + "|" + "C" * 108 + "|" + "D" * 44

    def test_team_key_column_is_not_length_limited(self):
        from django.apps import apps
        from django.conf import settings
        from django.db import models
        team_model = apps.get_model(*settings.LS_TEAM_MODEL.split("."))
        field = team_model._meta.get_field("key")
        self.assertIsInstance(field, models.TextField)

    def test_emergency_access_invite_accepts_pq_wrapped_key(self):
        from locker_server.api.v1_0.emergency_access.serializers import InviteEmergencyAccessSerializer
        serializer = InviteEmergencyAccessSerializer(data={
            "email": "grantee@example.com", "type": "view", "wait_time_days": 7, "key": self.PQ_WRAPPED_KEY,
        })
        self.assertTrue(serializer.is_valid(), serializer.errors)
