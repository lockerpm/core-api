from unittest.mock import MagicMock, patch

from django.conf import settings
from django.test import SimpleTestCase, override_settings
from rest_framework import status
from rest_framework.test import APIRequestFactory

from locker_server.api.v1_0.quick_shares.views import QuickSharePwdViewSet
from locker_server.core.exceptions.quick_share_exception import QuickShareNotValidAccessException
from locker_server.shared.throttling.app import AppBaseThrottle
from locker_server.shared.utils.network import get_ip_by_request


LOCMEM_CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "test-client-ip",
    }
}
# quick_shares.public is 20/min in the settings
IP_LIMIT = 20
ACCESS_ID = "ABC123"
PROXY_IP = "10.0.0.4"
CLIENT_IP = "203.0.113.7"
SPOOFED_IP = "198.51.100.1"


def client_ip_settings(trusted_header=None, num_proxies=None):
    return override_settings(
        LOCKER_SERVER_SETTINGS={**settings.LOCKER_SERVER_SETTINGS, "TRUSTED_CLIENT_IP_HEADER": trusted_header},
        REST_FRAMEWORK={**settings.REST_FRAMEWORK, "NUM_PROXIES": num_proxies},
    )


def resolve_ip(**meta) -> str:
    return get_ip_by_request(MagicMock(META=meta))


class GetIPByRequestTestCase(SimpleTestCase):
    @client_ip_settings()
    def test_headers_are_not_trusted_by_default(self):
        self.assertEqual(resolve_ip(
            HTTP_X_ORIGINAL_FORWARDED_FOR=SPOOFED_IP, HTTP_X_FORWARDED_FOR=SPOOFED_IP, HTTP_X_REAL_IP=SPOOFED_IP,
            REMOTE_ADDR=CLIENT_IP
        ), CLIENT_IP)

    @client_ip_settings()
    def test_missing_remote_addr(self):
        # REMOTE_ADDR is empty when the server listens on a unix socket
        self.assertEqual(resolve_ip(HTTP_X_FORWARDED_FOR=SPOOFED_IP, REMOTE_ADDR=""), "127.0.0.1")

    def test_only_the_trusted_header_is_read(self):
        for header in ["X-Real-IP", "x-real-ip", "HTTP_X_REAL_IP"]:
            with self.subTest(header=header), client_ip_settings(trusted_header=header, num_proxies=1):
                self.assertEqual(resolve_ip(
                    HTTP_X_REAL_IP=f" {CLIENT_IP} ", HTTP_X_FORWARDED_FOR=SPOOFED_IP, REMOTE_ADDR=PROXY_IP
                ), CLIENT_IP)

    @client_ip_settings(trusted_header="X-Real-IP")
    def test_trusted_header_ipv6(self):
        self.assertEqual(resolve_ip(HTTP_X_REAL_IP="2001:db8::10", REMOTE_ADDR=PROXY_IP), "2001:db8::10")

    @client_ip_settings(trusted_header="X-Real-IP", num_proxies=1)
    def test_invalid_trusted_header_falls_back_to_remote_addr(self):
        for value in ["", "not-an-ip", f"{SPOOFED_IP}, {CLIENT_IP}"]:
            with self.subTest(value=value):
                self.assertEqual(resolve_ip(
                    HTTP_X_REAL_IP=value, HTTP_X_FORWARDED_FOR=SPOOFED_IP, REMOTE_ADDR=PROXY_IP
                ), PROXY_IP)
        self.assertEqual(resolve_ip(HTTP_X_FORWARDED_FOR=SPOOFED_IP, REMOTE_ADDR=PROXY_IP), PROXY_IP)

    @client_ip_settings(num_proxies=1)
    def test_num_proxies_counts_from_the_right(self):
        for value in [CLIENT_IP, f"{SPOOFED_IP}, {CLIENT_IP}", f"1.1.1.1,{SPOOFED_IP},{CLIENT_IP}"]:
            with self.subTest(value=value):
                self.assertEqual(resolve_ip(HTTP_X_FORWARDED_FOR=value, REMOTE_ADDR=PROXY_IP), CLIENT_IP)
        self.assertEqual(resolve_ip(HTTP_X_FORWARDED_FOR="unknown", REMOTE_ADDR=PROXY_IP), PROXY_IP)

    @client_ip_settings(num_proxies=2)
    def test_two_proxies(self):
        self.assertEqual(resolve_ip(
            HTTP_X_FORWARDED_FOR=f"{SPOOFED_IP}, {CLIENT_IP}, 10.0.0.3", REMOTE_ADDR=PROXY_IP
        ), CLIENT_IP)

    @client_ip_settings(num_proxies=0)
    def test_zero_proxies_uses_remote_addr(self):
        self.assertEqual(resolve_ip(HTTP_X_FORWARDED_FOR=SPOOFED_IP, REMOTE_ADDR=CLIENT_IP), CLIENT_IP)


@override_settings(CACHES=LOCMEM_CACHES, SELF_HOSTED=True, SECRET_KEY="test-secret")
class QuickShareCodeGuessThrottleTestCase(SimpleTestCase):
    """
    The 6-digit code of a quick share must not be guessed by changing a request header (WhiteHub #5326)
    """

    def setUp(self):
        AppBaseThrottle.cache.clear()
        self.factory = APIRequestFactory()
        self.quick_share_service = MagicMock()
        self.quick_share_service.public_quick_share.side_effect = QuickShareNotValidAccessException

    def _guess(self, i=0, **headers) -> int:
        # Use a new recipient each time to check the IP limit only (the recipients have their own limit)
        request = self.factory.post(
            f"/v3/cystack_platform/pm/quick_shares/{ACCESS_ID}/public",
            {"email": f"user{i}@example.com", "code": "000000"}, format="json", **headers
        )
        with patch.object(QuickSharePwdViewSet, "quick_share_service", self.quick_share_service):
            return QuickSharePwdViewSet.as_view({"post": "public"})(request, pk=ACCESS_ID).status_code

    def _assert_limited(self, headers_of):
        statuses = [self._guess(i, **headers_of(i)) for i in range(IP_LIMIT + 5)]
        self.assertEqual(statuses[:IP_LIMIT], [status.HTTP_400_BAD_REQUEST] * IP_LIMIT)
        self.assertEqual(statuses[IP_LIMIT:], [status.HTTP_429_TOO_MANY_REQUESTS] * 5)
        self.assertEqual(self.quick_share_service.public_quick_share.call_count, IP_LIMIT)

    @client_ip_settings()
    def test_changing_the_headers_does_not_reset_the_limit(self):
        self._assert_limited(lambda i: {
            "HTTP_X_FORWARDED_FOR": f"198.51.100.{i}", "HTTP_X_REAL_IP": f"198.51.100.{i}",
            "HTTP_X_ORIGINAL_FORWARDED_FOR": f"198.51.100.{i}", "REMOTE_ADDR": CLIENT_IP
        })

    @client_ip_settings(num_proxies=1)
    def test_proxy_appends_the_client_ip(self):
        self._assert_limited(lambda i: {
            "HTTP_X_FORWARDED_FOR": f"198.51.100.{i}, {CLIENT_IP}", "REMOTE_ADDR": PROXY_IP
        })

    @client_ip_settings(trusted_header="X-Real-IP")
    def test_proxy_overwrites_the_trusted_header(self):
        self._assert_limited(lambda i: {
            "HTTP_X_REAL_IP": CLIENT_IP, "HTTP_X_FORWARDED_FOR": f"198.51.100.{i}", "REMOTE_ADDR": PROXY_IP
        })

    @client_ip_settings(trusted_header="X-Real-IP")
    def test_clients_behind_the_proxy_have_their_own_limit(self):
        self._assert_limited(lambda i: {"HTTP_X_REAL_IP": CLIENT_IP, "REMOTE_ADDR": PROXY_IP})
        self.assertEqual(
            self._guess(HTTP_X_REAL_IP="203.0.113.8", REMOTE_ADDR=PROXY_IP), status.HTTP_400_BAD_REQUEST
        )
