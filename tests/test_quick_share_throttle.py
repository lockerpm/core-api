from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase, override_settings
from rest_framework import status
from rest_framework.settings import api_settings
from rest_framework.test import APIRequestFactory

from locker_server.api.v1_0.quick_shares.views import QuickSharePwdViewSet
from locker_server.core.exceptions.quick_share_exception import QuickShareDoesNotExistException, \
    QuickShareNotValidAccessException
from locker_server.shared.throttling.app import AppBaseThrottle


LOCMEM_CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "test-quick-share-throttle",
    }
}
ACCESS_ID = "0123456789ABCDEF0123456789ABCDEF"
OTHER_ACCESS_ID = "FEDCBA9876543210FEDCBA9876543210"
EMAIL = "miss.smith@example.com"
IP = "203.0.113.10"
# The limits in the settings
RATES = {
    "quick_shares.public": "20/min",
    "quick_shares.otp": "3/min",
    "quick_shares.access": "30/min",
    "quick_shares.code_recipient": "10/hour",
    "quick_shares.otp_recipient": "10/hour",
}
RECIPIENT_LIMIT = 10
# The mocked services refuse every request, so a request that is not throttled returns 400
REFUSED = status.HTTP_400_BAD_REQUEST
THROTTLED = status.HTTP_429_TOO_MANY_REQUESTS


@override_settings(CACHES=LOCMEM_CACHES, SELF_HOSTED=True, SECRET_KEY="test-secret")
class QuickShareThrottleTestCase(SimpleTestCase):
    """
    The 6-digit code of a quick share is only protected by these limits (WhiteHub #5218, #5326)
    """

    def setUp(self):
        AppBaseThrottle.cache.clear()
        self.factory = APIRequestFactory()
        self.quick_share_service = MagicMock()
        self.quick_share_service.public_quick_share.side_effect = QuickShareNotValidAccessException
        self.quick_share_service.get_email_access.side_effect = QuickShareNotValidAccessException
        self.quick_share_service.set_email_otp.side_effect = QuickShareDoesNotExistException
        self.quick_share_service.check_access.return_value = False

    def _call(self, action, data=None, ip=IP, access_id=ACCESS_ID, method="post") -> int:
        view = QuickSharePwdViewSet.as_view({method: action})
        request = getattr(self.factory, method)(
            f"/v3/cystack_platform/pm/quick_shares/{access_id}/{action}", data, format="json", REMOTE_ADDR=ip
        )
        with patch.object(QuickSharePwdViewSet, "quick_share_service", self.quick_share_service):
            return view(request, pk=access_id).status_code

    def _guess(self, i=0, email=EMAIL, **kwargs) -> int:
        return self._call("public", {"email": email, "code": f"{i:06d}"}, **kwargs)

    def _ask_code(self, email=EMAIL, **kwargs) -> int:
        return self._call("otp", {"email": email}, **kwargs)

    @staticmethod
    def _ip(i: int) -> str:
        return f"198.51.100.{i}"

    def test_rates_are_configured(self):
        # A scope without a rate raises ImproperlyConfigured (HTTP 500)
        for scope, rate in RATES.items():
            with self.subTest(scope=scope):
                self.assertEqual(api_settings.DEFAULT_THROTTLE_RATES.get(scope), rate)

    def test_guesses_from_many_ips_share_the_recipient_limit(self):
        statuses = [self._guess(i, ip=self._ip(i)) for i in range(RECIPIENT_LIMIT + 3)]
        self.assertEqual(statuses, [REFUSED] * RECIPIENT_LIMIT + [THROTTLED] * 3)
        self.assertEqual(self.quick_share_service.public_quick_share.call_count, RECIPIENT_LIMIT)

    def test_code_requests_from_many_ips_share_the_recipient_limit(self):
        statuses = [self._ask_code(ip=self._ip(i)) for i in range(RECIPIENT_LIMIT + 3)]
        self.assertEqual(statuses, [REFUSED] * RECIPIENT_LIMIT + [THROTTLED] * 3)

    def test_guesses_and_code_requests_are_counted_apart(self):
        for i in range(RECIPIENT_LIMIT + 1):
            self._guess(i, ip=self._ip(i))
        self.assertEqual(self._guess(ip=self._ip(100)), THROTTLED)
        self.assertEqual(self._ask_code(ip=self._ip(100)), REFUSED)

    def test_letter_case_does_not_reset_the_recipient_limit(self):
        variants = [EMAIL.upper(), EMAIL.title(), f" {EMAIL} ", EMAIL]
        statuses = [self._guess(i, email=variants[i % 4], ip=self._ip(i)) for i in range(RECIPIENT_LIMIT + 1)]
        self.assertEqual(statuses, [REFUSED] * RECIPIENT_LIMIT + [THROTTLED])

    def test_look_alike_emails_share_one_limit(self):
        # MySQL matches these emails with the recipient, so they must not have their own limits
        variants = [
            EMAIL.replace("s", "\u017f"), EMAIL.replace("s", "\u017f", 1), EMAIL.replace("i", "\u0131"),
            EMAIL.replace("i", "\u0130", 1), EMAIL.replace("example", "ex\u00e4mple"),
        ]
        statuses = [self._guess(i, email=variants[i % 5], ip=self._ip(i)) for i in range(RECIPIENT_LIMIT + 1)]
        self.assertEqual(statuses, [REFUSED] * RECIPIENT_LIMIT + [THROTTLED])

    def test_other_recipients_and_quick_shares_have_their_own_limit(self):
        for i in range(RECIPIENT_LIMIT + 1):
            self._guess(i, ip=self._ip(i))
        self.assertEqual(self._guess(email="bob@example.com", ip=self._ip(100)), REFUSED)
        self.assertEqual(self._guess(access_id=OTHER_ACCESS_ID, ip=self._ip(101)), REFUSED)

    def test_opening_with_a_token_is_not_counted_for_the_recipient(self):
        for i in range(RECIPIENT_LIMIT + 1):
            self.assertEqual(self._call("public", {"email": EMAIL, "token": "token"}, ip=self._ip(i)), REFUSED)
        self.assertEqual(self._guess(ip=self._ip(100)), REFUSED)

    def test_ip_limits(self):
        self.assertEqual(
            [self._guess(i, email=f"user{i}@example.com") for i in range(21)], [REFUSED] * 20 + [THROTTLED]
        )
        self.assertEqual(
            [self._ask_code(email=f"user{i}@example.com") for i in range(4)], [REFUSED] * 3 + [THROTTLED]
        )
        self.assertEqual(
            [self._call("access", {"email": f"user{i}@example.com"}) for i in range(31)],
            [REFUSED] * 30 + [THROTTLED]
        )
        self.assertEqual(self._call("access", method="get"), THROTTLED)
        self.assertEqual(self._call("access", method="get", ip=self._ip(1)), REFUSED)

    def test_invalid_bodies_are_only_limited_by_ip(self):
        for i, data in enumerate([{}, {"code": "000000"}, {"email": 1, "code": "0"}, {"email": " ", "code": "0"}]):
            with self.subTest(data=data):
                self.assertEqual(self._call("public", data, ip=self._ip(i)), REFUSED)
                self.assertEqual(self._call("otp", data, ip=self._ip(i)), REFUSED)

    def test_no_throttle_when_the_default_throttles_are_off(self):
        # The cloud api reuses this view without the throttles and without the quick_shares.* rates
        for action in ["public", "otp", "access", "attachment_url"]:
            with self.subTest(action=action), patch.object(QuickSharePwdViewSet, "throttle_classes", []):
                view = QuickSharePwdViewSet()
                view.request = MagicMock()
                view.action = action
                self.assertEqual(view.get_throttles(), [])
