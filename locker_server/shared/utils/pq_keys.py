import base64
import binascii
import hmac
import re
from datetime import datetime
from typing import Dict, Optional

from locker_server.shared.utils.app import convert_readable_date


def pq_keys_update_data(pq_keys: Optional[Dict]) -> Dict:
    """
    Build the user update data of the post-quantum key pair from the `pq_keys` request object
    ({"public_key": ..., "encrypted_private_key": ...}).
    Both values are None when `pq_keys` is missing, so the old pair is cleared: it is encrypted with the previous
    symmetric key of the account and can not be decrypted anymore.
    """
    pq_keys = pq_keys or {}
    return {
        "pq_public_key": pq_keys.get("public_key"),
        "pq_encrypted_private_key": pq_keys.get("encrypted_private_key"),
    }


# A key wrapped for another user: "<type>.<data>". Keys without a type prefix are the old RSA format (type 3)
KEY_TYPE_PREFIX_REGEX = re.compile(r"^(\d+)\.")
KEY_TYPE_RSA_NO_PREFIX = 3
KEY_TYPE_PQ = 7
PQ_WRAPPED_KEY_REGEX = re.compile(r"^7\.[A-Za-z0-9+/=|]+$")
PQ_WRAPPED_KEY_MAX_LENGTH = 8192


def get_key_type(key: Optional[str]) -> Optional[int]:
    """
    The type of a key wrapped for another user (share member key, emergency access key):
    None when there is no key, the number before the first "." (e.g. 4, 7), or 3 for the old RSA format without prefix
    """
    if not key:
        return None
    matched = KEY_TYPE_PREFIX_REGEX.match(key)
    if matched:
        return int(matched.group(1))
    return KEY_TYPE_RSA_NO_PREFIX


def is_pq_wrapped_key(key: Optional[str]) -> bool:
    return bool(key) and len(key) <= PQ_WRAPPED_KEY_MAX_LENGTH and PQ_WRAPPED_KEY_REGEX.fullmatch(key) is not None


# ------------------------ Revision dates sent by the clients (lastKnownRevisionDate) --------------------- #
REVISION_DATE_SECOND_FORMAT = "%Y-%m-%dT%H:%M:%S"


def normalize_client_revision_date(value: Optional[str]) -> Optional[str]:
    """
    Normalize an ISO date sent by the clients (e.g. "2026-12-12T10:00:00.000000Z" or "2026-12-12T10:00:00Z") to the
    second. Return None if the value is not valid
    """
    if not value or not isinstance(value, str):
        return None
    second_part = value[:19]
    try:
        datetime.strptime(second_part, REVISION_DATE_SECOND_FORMAT)
    except ValueError:
        return None
    return second_part


def format_stored_revision_date(timestamp: Optional[float]) -> Optional[str]:
    """
    Format a stored timestamp exactly as the API returns it (convert_readable_date), to the second, so the comparison
    with the client value does not depend on the time zone
    """
    if timestamp is None:
        return None
    return convert_readable_date(timestamp, REVISION_DATE_SECOND_FORMAT)


def revision_date_matches(stored_timestamp: Optional[float], client_value: Optional[str]) -> bool:
    client_date = normalize_client_revision_date(client_value)
    return client_date is not None and client_date == format_stored_revision_date(stored_timestamp)


def revision_date_is_before(client_value: Optional[str], timestamp: Optional[float]) -> bool:
    """
    True if the client revision date is before the timestamp (same second format: the strings sort as the dates)
    """
    client_date = normalize_client_revision_date(client_value)
    stored_date = format_stored_revision_date(timestamp)
    if client_date is None or stored_date is None:
        return False
    return client_date < stored_date


# ------------------------ The ID of a share key (key_id) --------------------- #
SHARE_KEY_ID_BYTES = 16
SHARE_KEY_ID_LENGTH = 24


def is_valid_share_key_id(value: Optional[str]) -> bool:
    """
    The clients derive a 16-byte ID from the share key (one-way) and send it as base64 (24 chars)
    """
    if not value or not isinstance(value, str) or len(value) != SHARE_KEY_ID_LENGTH:
        return False
    try:
        return len(base64.b64decode(value, validate=True)) == SHARE_KEY_ID_BYTES
    except (binascii.Error, ValueError):
        return False


def share_key_id_matches(stored_key_id: Optional[str], sent_key_id: Optional[str]) -> bool:
    """
    A share without a key ID (never rotated) is not checked. Otherwise the request must send the same ID:
    a missing value is a mismatch
    """
    if not stored_key_id:
        return True
    if not sent_key_id or not isinstance(sent_key_id, str):
        return False
    return hmac.compare_digest(stored_key_id.encode(), sent_key_id.encode())
