import socket
from types import SimpleNamespace
from unittest import mock

from django.test import SimpleTestCase, override_settings

from locker_server.api.v1_admin.sso_configurations.serializers import OAuth2OptionSerializer
from locker_server.core.services.sso_configuration_service import SSOConfigurationService
from locker_server.shared.constants.sso_provider import SSO_PROVIDER_OAUTH2
from locker_server.shared.external_services.requester import retry_requester
from locker_server.shared.utils.network import validate_outbound_https_url

PUBLIC_IP = "93.184.216.34"


def addrinfo(*ips):
    """ Build a socket.getaddrinfo result for these IPs """
    result = []
    for ip in ips:
        family = socket.AF_INET6 if ":" in ip else socket.AF_INET
        sockaddr = (ip, 443, 0, 0) if family == socket.AF_INET6 else (ip, 443)
        result.append((family, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", sockaddr))
    return result


def resolve_to(*ips):
    return mock.patch("locker_server.shared.utils.network.socket.getaddrinfo", return_value=addrinfo(*ips))


def json_response(status_code, data):
    return SimpleNamespace(status_code=status_code, json=lambda: data, text="")


class ValidateOutboundHttpsUrlTestCase(SimpleTestCase):
    """
    The backend must only call https urls that resolve to public IPs
    """

    def test_rejects_non_https(self):
        with resolve_to(PUBLIC_IP), self.assertRaises(ValueError):
            validate_outbound_https_url("http://idp.example.com/token")

    def test_rejects_credentials_in_url(self):
        with resolve_to(PUBLIC_IP), self.assertRaises(ValueError):
            validate_outbound_https_url("https://user:pass@idp.example.com/token")

    def test_rejects_non_public_addresses(self):
        for ip in ["127.0.0.1", "10.0.0.1", "192.168.1.1", "172.16.0.1", "169.254.169.254", "100.64.0.1",
                   "0.0.0.0", "::1", "fd00::1", "fe80::1", "::ffff:127.0.0.1", "::ffff:169.254.169.254"]:
            with self.subTest(ip=ip), resolve_to(ip), self.assertRaises(ValueError):
                validate_outbound_https_url("https://idp.example.com/token")

    def test_rejects_when_any_address_is_not_public(self):
        with resolve_to(PUBLIC_IP, "10.0.0.1"), self.assertRaises(ValueError):
            validate_outbound_https_url("https://idp.example.com/token")

    def test_rejects_unresolvable_host(self):
        with mock.patch("locker_server.shared.utils.network.socket.getaddrinfo", side_effect=socket.gaierror):
            with self.assertRaises(ValueError):
                validate_outbound_https_url("https://idp.example.com/token")

    def test_accepts_public_address(self):
        with resolve_to(PUBLIC_IP):
            url = "https://idp.example.com/token"
            self.assertEqual(validate_outbound_https_url(url), url)

    def test_allowed_host_skips_the_ip_check(self):
        with resolve_to("10.0.0.5") as getaddrinfo:
            url = "https://IdP.Corp.example/token"
            self.assertEqual(validate_outbound_https_url(url, allowed_hosts=["idp.corp.example"]), url)
            getaddrinfo.assert_not_called()

    def test_allowed_host_still_requires_https(self):
        with self.assertRaises(ValueError):
            validate_outbound_https_url("http://idp.corp.example/token", allowed_hosts=["idp.corp.example"])


@override_settings(SSO_ALLOWED_HOSTS=[])
class OAuth2OptionSerializerTestCase(SimpleTestCase):
    def options(self, **overrides):
        data = {
            "client_id": "client",
            "client_secret": "secret",
            "authorization_endpoint": "https://idp.example.com/authorize",
            "token_endpoint": "https://idp.example.com/token",
            "userinfo_endpoint": "https://idp.example.com/userinfo",
        }
        data.update(overrides)
        return data

    def test_accepts_public_https_endpoints(self):
        with resolve_to(PUBLIC_IP):
            serializer = OAuth2OptionSerializer(data=self.options())
            self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_rejects_token_endpoint_on_metadata_ip(self):
        with resolve_to("169.254.169.254"):
            serializer = OAuth2OptionSerializer(data=self.options(token_endpoint="https://169.254.169.254/latest"))
            self.assertFalse(serializer.is_valid())
            self.assertIn("token_endpoint", serializer.errors)

    def test_rejects_userinfo_endpoint_on_internal_host(self):
        with resolve_to("10.0.0.1"):
            serializer = OAuth2OptionSerializer(data=self.options(userinfo_endpoint="https://internal.example.com/"))
            self.assertFalse(serializer.is_valid())
            self.assertIn("userinfo_endpoint", serializer.errors)

    def test_rejects_http_authorization_endpoint(self):
        with resolve_to(PUBLIC_IP):
            serializer = OAuth2OptionSerializer(
                data=self.options(authorization_endpoint="http://idp.example.com/authorize")
            )
            self.assertFalse(serializer.is_valid())
            self.assertIn("authorization_endpoint", serializer.errors)

    @override_settings(SSO_ALLOWED_HOSTS=["idp.corp.example"])
    def test_accepts_allowed_internal_host(self):
        with resolve_to("10.0.0.5"):
            serializer = OAuth2OptionSerializer(data=self.options(
                token_endpoint="https://idp.corp.example/token",
                userinfo_endpoint="https://idp.corp.example/userinfo",
            ))
            self.assertTrue(serializer.is_valid(), serializer.errors)


class GetUserByCodeTestCase(SimpleTestCase):
    def service(self, **option_overrides):
        options = {
            "client_id": "client",
            "client_secret": "secret",
            "token_endpoint": "https://idp.example.com/token",
            "userinfo_endpoint": "https://idp.example.com/userinfo",
        }
        options.update(option_overrides)
        sso_configuration = SimpleNamespace(
            identifier="test",
            sso_provider=SimpleNamespace(sso_provider_id=SSO_PROVIDER_OAUTH2),
            sso_provider_options=options,
        )
        repository = mock.Mock()
        repository.get_sso_configuration_by_identifier.return_value = sso_configuration
        return SSOConfigurationService(sso_configuration_repository=repository, user_repository=mock.Mock())

    def get_user(self, service, allowed_hosts=None, **kwargs):
        return service.get_user_by_code(
            sso_identifier="test", code="code", redirect_uri="https://web/sign-in", allowed_hosts=allowed_hosts,
            **kwargs
        )

    def assert_requester_verify(self, expected, **kwargs):
        responses = [
            json_response(200, {"access_token": "at", "token_type": "Bearer"}),
            json_response(200, {"email": "user@example.com", "name": "User"}),
        ]
        with resolve_to(PUBLIC_IP), mock.patch(
                "locker_server.core.services.sso_configuration_service.requester", side_effect=responses
        ) as requester:
            self.get_user(self.service(), **kwargs)
        self.assertEqual(requester.call_count, 2)
        for call in requester.call_args_list:
            self.assertIs(call.kwargs.get("verify"), expected)

    def test_tls_is_verified_by_default(self):
        self.assert_requester_verify(True)

    def test_verify_tls_false_is_passed_to_both_requests(self):
        # Self-hosted keeps skipping TLS verification for internal IdPs for now
        self.assert_requester_verify(False, verify_tls=False)

    def test_service_does_not_read_django_settings(self):
        from locker_server.core.services import sso_configuration_service
        self.assertFalse(hasattr(sso_configuration_service, "settings"))

    def test_allowed_internal_host_is_called(self):
        responses = [
            json_response(200, {"access_token": "at", "token_type": "Bearer"}),
            json_response(200, {"email": "user@corp.example", "name": "User"}),
        ]
        service = self.service(
            token_endpoint="https://idp.corp.example/token", userinfo_endpoint="https://idp.corp.example/userinfo"
        )
        with resolve_to("10.0.0.5"), mock.patch(
                "locker_server.core.services.sso_configuration_service.requester", side_effect=responses
        ) as requester:
            user = self.get_user(service, allowed_hosts=["idp.corp.example"])
        self.assertEqual(user["email"], "user@corp.example")
        self.assertEqual(requester.call_count, 2)

    def test_internal_endpoint_saved_before_the_fix_is_not_called(self):
        service = self.service(token_endpoint="https://169.254.169.254/latest/meta-data/")
        with resolve_to("169.254.169.254"), \
                mock.patch("locker_server.core.services.sso_configuration_service.requester") as requester:
            self.assertEqual(self.get_user(service), {})
            requester.assert_not_called()

    def test_http_endpoint_saved_before_the_fix_is_not_called(self):
        service = self.service(userinfo_endpoint="http://idp.example.com/userinfo")
        with resolve_to(PUBLIC_IP), \
                mock.patch("locker_server.core.services.sso_configuration_service.requester") as requester:
            self.assertEqual(self.get_user(service), {})
            requester.assert_not_called()

    def test_redirects_are_not_followed_and_only_mapped_claims_are_returned(self):
        responses = [
            json_response(200, {"access_token": "at", "token_type": "Bearer"}),
            json_response(200, {
                "email": "user@example.com", "name": "User", "sub": "123", "groups": ["admins"],
                "phone_number": "+84123", "Code": "ami-id\nhostname",
            }),
        ]
        service = self.service()
        with resolve_to(PUBLIC_IP), mock.patch(
                "locker_server.core.services.sso_configuration_service.requester", side_effect=responses
        ) as requester:
            user = self.get_user(service)
        self.assertEqual(user, {"email": "user@example.com", "name": "User", "mail": "user@example.com"})
        self.assertEqual(requester.call_count, 2)
        for call in requester.call_args_list:
            self.assertIs(call.kwargs.get("allow_redirects"), False)

    def test_redirect_response_returns_nothing(self):
        service = self.service()
        with resolve_to(PUBLIC_IP), mock.patch(
                "locker_server.core.services.sso_configuration_service.requester",
                return_value=json_response(302, {}),
        ):
            self.assertEqual(self.get_user(service), {})

    def test_mail_claim_is_used_when_email_claim_is_missing(self):
        responses = [
            json_response(200, {"access_token": "at", "token_type": "Bearer"}),
            json_response(200, {"mail": "user@corp.example", "displayName": "User", "jobTitle": "Dev"}),
        ]
        service = self.service(name_claim_types="displayName")
        with resolve_to(PUBLIC_IP), mock.patch(
                "locker_server.core.services.sso_configuration_service.requester", side_effect=responses
        ):
            user = self.get_user(service)
        self.assertEqual(user, {"email": "user@corp.example", "name": "User", "mail": "user@corp.example"})


class RequesterAllowRedirectsTestCase(SimpleTestCase):
    """
    Other callers of the requester keep following redirects
    """

    def test_default_follows_redirects(self):
        with mock.patch.object(retry_requester.requests, "get") as get, \
                mock.patch.object(retry_requester.requests, "post") as post:
            retry_requester.requester(method="GET", url="https://example.com")
            retry_requester.requester(method="POST", url="https://example.com", data_send={}, is_json=False)
        self.assertIs(get.call_args.kwargs["allow_redirects"], True)
        self.assertIs(post.call_args.kwargs["allow_redirects"], True)

    def test_allow_redirects_is_passed_through(self):
        with mock.patch.object(retry_requester.requests, "get") as get, \
                mock.patch.object(retry_requester.requests, "post") as post:
            retry_requester.requester(method="GET", url="https://example.com", allow_redirects=False)
            retry_requester.requester(method="POST", url="https://example.com", data_send={}, allow_redirects=False)
        self.assertIs(get.call_args.kwargs["allow_redirects"], False)
        self.assertIs(post.call_args.kwargs["allow_redirects"], False)
