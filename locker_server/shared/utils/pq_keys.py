from typing import Dict, Optional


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
