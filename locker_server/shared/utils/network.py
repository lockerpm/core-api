import ipaddress
import os
import re
import socket
from typing import Optional
from urllib.parse import urlparse

import tldextract
from rest_framework.settings import api_settings
from user_agents import parse


DEFAULT_CLIENT_IP = '127.0.0.1'


def get_ip_by_request(request):
    """
    Resolve the client IP without trusting headers the client can set itself:
    1. If TRUSTED_CLIENT_IP_HEADER is configured, read only that header (our proxy overwrites it).
    2. Else, if DRF NUM_PROXIES is configured, read X-Forwarded-For counted from the right
       (the part appended by our own proxies).
    3. Else, use REMOTE_ADDR.
    """
    trusted_header = _get_trusted_client_ip_header()
    if trusted_header:
        client_ip = _validated_single_ip(request.META.get(_to_meta_key(trusted_header), ''))
        if client_ip:
            return client_ip
        return _get_remote_addr(request)

    num_proxies = api_settings.NUM_PROXIES
    if num_proxies:
        x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR', '')
        if x_forwarded_for:
            addrs = x_forwarded_for.split(',')
            client_ip = _validated_single_ip(addrs[-min(num_proxies, len(addrs))])
            if client_ip:
                return client_ip
    return _get_remote_addr(request)


def _get_trusted_client_ip_header() -> Optional[str]:
    # Import here to avoid a circular import between locker_server.settings and the shared utils
    from locker_server.settings import locker_server_settings
    try:
        return locker_server_settings.TRUSTED_CLIENT_IP_HEADER
    except AttributeError:
        return None


def _to_meta_key(header_name: str) -> str:
    """
    Convert an HTTP header name (e.g. "X-Real-IP") to its request.META key (e.g. "HTTP_X_REAL_IP")
    """
    meta_key = header_name.strip().upper().replace('-', '_')
    if meta_key.startswith('HTTP_') or meta_key == 'REMOTE_ADDR':
        return meta_key
    return 'HTTP_' + meta_key


def _get_remote_addr(request) -> str:
    return _validated_single_ip(request.META.get('REMOTE_ADDR', '')) or DEFAULT_CLIENT_IP


def _validated_single_ip(value) -> str:
    """
    Return exactly one valid IP address, or an empty string
    """
    if not isinstance(value, str):
        return ''
    candidate = value.strip()
    if not candidate or ',' in candidate or not is_valid_ip(candidate):
        return ''
    return candidate


def is_valid_ip(ip_address: str) -> bool:
    """
    Check if a string matches an ipv4 or ipv6 address
    :param ip_address: (str) A string needs check
    :return:
    """
    return is_valid_ipv4_address(ip_address=ip_address) or is_valid_ipv6_address(ip_address=ip_address)


def is_valid_ipv4_address(ip_address: str) -> bool:
    """
    Check if a string matches an IPv4 address
    :param ip_address: (str) a string needs check
    :return True if this string matches an IPv4 address
    """
    try:
        ip = ipaddress.ip_address(ip_address)
        return ip.version == 4
    except ValueError:
        return False
    except:
        return False


def is_valid_ipv6_address(ip_address: str) -> bool:
    """
    Check if a string matches an IPv6 address
    :param ip_address: (str) A string needs check
    :return:
    """
    try:
        ip = ipaddress.ip_address(ip_address)
        return ip.version == 6
    except ValueError:
        return False
    except:
        return False


def is_valid_domain(domain: str):
    """
    Check a string is a domain or not
    :param domain:
    :return:
    """
    pattern = re.compile(
        r'^(([a-zA-Z]{1})|([a-zA-Z]{1}[a-zA-Z]{1})|'
        r'([a-zA-Z]{1}[0-9]{1})|([0-9]{1}[a-zA-Z]{1})|'
        r'([a-zA-Z0-9][-_.a-zA-Z0-9]{0,61}[a-zA-Z0-9]))\.'
        r'([a-zA-Z]{2,13}|[a-zA-Z0-9-]{2,30}.[a-zA-Z]{2,3})$'
    )
    return True if pattern.match(domain) else False


def _is_public_ip(ip_address: str) -> bool:
    ip = ipaddress.ip_address(ip_address.split("%", 1)[0])
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast


def validate_outbound_https_url(url: str, allowed_hosts=None) -> str:
    """
    Check that the backend may send a request to this url: https only, and the host must resolve to public IPs only.
    A host in `allowed_hosts` skips the IP check, so an operator can allow an IdP on the internal network
    :param url: (str) The url the backend will request
    :param allowed_hosts: (list) Lowercase hostnames that are allowed to resolve to non-public IPs
    :return: the url
    :raise ValueError: the url is not allowed
    """
    parsed = urlparse(url or "")
    if parsed.scheme != "https":
        raise ValueError("Only https urls are allowed")
    host = (parsed.hostname or "").lower()
    if not host:
        raise ValueError("The url has no host")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("Credentials in the url are not allowed")
    port = parsed.port or 443
    if host in (allowed_hosts or []):
        return url
    try:
        addresses = {info[4][0] for info in socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)}
    except (socket.gaierror, UnicodeError) as e:
        raise ValueError(f"Cannot resolve the host: {host}") from e
    if not addresses:
        raise ValueError(f"Cannot resolve the host: {host}")
    for address in addresses:
        if not _is_public_ip(address):
            raise ValueError(f"The host resolves to a non-public address: {host}")
    return url


def extract_root_domain(domain: str) -> str:
    """
    Get root domain of domain
    :param domain:
    :return:
    """
    extracted = tldextract.extract(domain)
    return "{}.{}".format(extracted.domain, extracted.suffix)


def extract_full_domain(domain: str) -> str:
    extracted = tldextract.extract(domain)
    full_domain = "{}.{}".format(extracted.domain, extracted.suffix)
    if extracted.subdomain:
        full_domain = "{}.{}".format(extracted.subdomain, full_domain)
    return full_domain


def detect_device(ua_string: str):
    """
    Detect device information from request
    :param ua_string: (str) User Agent string
    :return:
    """
    if not ua_string:
        return {}

    device_information = dict()
    user_agent = parse(ua_string)
    # Accessing user agent to retrieve browser attributes
    device_information["browser"] = {
        "family": user_agent.browser.family,
        "version": user_agent.browser.version_string
    }

    # Accessing user agent to retrieve operating system properties
    device_information["os"] = {
        "family": user_agent.os.family,
        "version": user_agent.os.version_string
    }

    # Accessing user agent to retrieve device properties
    device_information["device"] = {
        "family": user_agent.device.family,
        "brand": user_agent.device.brand,
        "model": user_agent.device.model,
        "is_mobile": user_agent.is_mobile,
        "is_tablet": user_agent.is_tablet,
        "is_pc": user_agent.is_pc,
        "is_bot": user_agent.is_bot
    }
    return device_information
