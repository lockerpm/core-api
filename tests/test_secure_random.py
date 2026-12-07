import random
import re
import string
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory, force_authenticate

from locker_server.api.v1_0.passwordless.views import PasswordlessPwdViewSet
from locker_server.api_orm.abstracts.quick_shares.quick_share_emails import AbstractQuickShareEmailORM
from locker_server.core.entities.user.user import User
from locker_server.shared.utils.app import random_n_digit, secure_random_string


class SecureRandomUtilsTestCase(SimpleTestCase):
    """Security tokens must not come from the predictable `random` module (WhiteHub #5103)"""

    def test_random_n_digit_ignores_random_seed(self):
        random.seed(5103)
        first = random_n_digit(n=32)
        random.seed(5103)
        second = random_n_digit(n=32)
        self.assertNotEqual(first, second)

    def test_random_n_digit_keeps_length_and_charset(self):
        code = random_n_digit(n=6)
        self.assertEqual(len(code), 6)
        self.assertTrue(set(code) <= set(string.digits + string.ascii_lowercase))
        code_upper = random_n_digit(n=64, allow_uppercase=True)
        self.assertTrue(set(code_upper) <= set(string.digits + string.ascii_letters))

    def test_secure_random_string_ignores_random_seed(self):
        random.seed(5103)
        first = secure_random_string(length=64, lower=False)
        random.seed(5103)
        second = secure_random_string(length=64, lower=False)
        self.assertNotEqual(first, second)
        self.assertEqual(len(first), 64)
        self.assertFalse(any(c in string.ascii_lowercase for c in first))

    @staticmethod
    def _quick_share_codes(count: int):
        codes = []
        for _ in range(count):
            obj = MagicMock()
            AbstractQuickShareEmailORM.set_random_code(obj)
            codes.append(obj.code)
        return codes

    def test_quick_share_email_code_ignores_random_seed(self):
        # A single 6-digit code may collide by chance, so compare a stream of codes
        random.seed(5103)
        stream_a = self._quick_share_codes(5)
        random.seed(5103)
        stream_b = self._quick_share_codes(5)
        self.assertNotEqual(stream_a, stream_b)
        self.assertTrue(all(len(c) == 6 and c.isdigit() for c in stream_a))


class PasswordlessCredentialRandomTestCase(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.user = User(user_id=1, email="user@example.com", activated=True)

    def _post(self, data):
        user_service = MagicMock()

        def _update(user, fd_credential_id, fd_random, fd_transports, fd_name, fd_type):
            return MagicMock(fd_credential_id=fd_credential_id, fd_random=fd_random, fd_type=fd_type)

        user_service.update_passwordless_cred.side_effect = _update
        view = PasswordlessPwdViewSet.as_view({"post": "credential"})
        request = self.factory.post("/v3/cystack_platform/pm/passwordless/credential", data, format="json")
        force_authenticate(request, user=self.user)
        with patch.object(PasswordlessPwdViewSet, "user_service", user_service), \
                patch.object(PasswordlessPwdViewSet, "permission_classes", ()), \
                patch.object(PasswordlessPwdViewSet, "get_throttles", lambda self: []):
            return view(request)

    def test_server_generated_random_does_not_expose_random_module(self):
        with patch("random.randbytes", side_effect=AssertionError("random.randbytes must not be used")):
            response = self._post({"credential_id": "cred-1", "name": "device"})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertRegex(response.data["random"], re.compile(r"^[0-9a-f]{32}$"))

    def test_server_generated_random_ignores_random_seed(self):
        random.seed(5103)
        first = self._post({"credential_id": "cred-1", "name": "device"}).data["random"]
        random.seed(5103)
        second = self._post({"credential_id": "cred-1", "name": "device"}).data["random"]
        self.assertNotEqual(first, second)

    def test_client_supplied_random_is_kept(self):
        response = self._post({"credential_id": "cred-1", "name": "device", "random": "abc123"})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["random"], "abc123")
