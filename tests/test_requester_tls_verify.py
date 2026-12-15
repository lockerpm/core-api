"""
TLS certificate verification of the outbound requester (WhiteHub #5113).

Before the fix, ``requester()`` sent every request with ``verify=False`` and hid
``InsecureRequestWarning``. A machine in the middle could then read the micro-service
credential, OAuth client secrets and forge the responses.

The requester now takes a ``verify`` parameter that defaults to ``True`` and passes it
to ``requests`` for every method and body type.

Run with:
    python manage.py test tests.test_requester_tls_verify
"""
import inspect
from unittest import mock

from django.test import SimpleTestCase

from locker_server.shared.external_services.requester import retry_requester

URL = "https://example.com"
CALLS = [
    ("GET", "get", {}),
    ("POST", "post", {"is_json": True}),
    ("POST", "post", {"is_json": False}),
    ("PUT", "put", {"is_json": True}),
    ("PUT", "put", {"is_json": False}),
    ("DELETE", "delete", {"is_json": True}),
    ("DELETE", "delete", {"is_json": False}),
]


class RequesterTLSVerifyTestCase(SimpleTestCase):
    def assert_verify_passed(self, expected, **requester_kwargs):
        for method, func_name, kwargs in CALLS:
            with self.subTest(method=method, **kwargs), \
                    mock.patch.object(retry_requester.requests, func_name) as func:
                retry_requester.requester(method=method, url=URL, data_send={}, **kwargs, **requester_kwargs)
                self.assertEqual(func.call_args.kwargs["verify"], expected)

    def test_certificates_are_verified_by_default(self):
        self.assert_verify_passed(True)

    def test_verify_false_is_passed_through(self):
        self.assert_verify_passed(False, verify=False)

    def test_ca_bundle_path_is_passed_through(self):
        self.assert_verify_passed("/etc/ssl/private-ca.pem", verify="/etc/ssl/private-ca.pem")

    def test_insecure_request_warning_is_not_disabled(self):
        source = inspect.getsource(retry_requester)
        self.assertNotIn("disable_warnings", source)
