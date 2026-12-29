import jwt

from django.conf import settings
from django.db import DatabaseError

from locker_server.api_orm.abstracts.users.device_access_tokens import AbstractDeviceAccessTokenORM
from locker_server.shared.constants.device_type import *
from locker_server.shared.log.cylog import CyLog
from locker_server.shared.utils.app import now


class DeviceAccessTokenORM(AbstractDeviceAccessTokenORM):
    class Meta(AbstractDeviceAccessTokenORM.Meta):
        swappable = 'LS_DEVICE_ACCESS_TOKEN_MODEL'
        db_table = 'cs_device_access_tokens'

    @classmethod
    def create(cls, device, **data):
        access_token = data.get("access_token")
        expired_time = data.get("expired_time")
        sso_token_id = data.get("sso_token_id")
        credential_key = data.get("credential_key")
        if not expired_time:
            expired_time = now() + data.get("expires_in", cls.get_token_duration(device.client_id))
        grant_type = data.get("grant_type", "refresh_token")
        new_token = cls(
            access_token=access_token, expired_time=expired_time, grant_type=grant_type,
            device=device, sso_token_id=sso_token_id
        )
        new_token.save()
        # Generate jwt access token
        new_token.access_token = new_token._gen_access_token_value(
            expired_time=expired_time,
            credential_key=credential_key
        )
        new_token.save()
        # Delete all expired token
        cls.delete_expired(user_id=device.user_id)
        return new_token

    @classmethod
    def delete_expired(cls, user_id: int):
        """
        Delete the expired tokens of the user. This is only a cleanup: a database error is logged, not raised, so it
        never fails the login. The tokens are read first, then deleted by id: a DELETE joined with the devices table
        also locks the devices of the user, and deadlocks with a concurrent device removal.
        """
        try:
            expired_ids = list(cls.objects.filter(
                device__user_id=user_id, expired_time__lt=now()
            ).order_by('id').values_list('id', flat=True))
            if expired_ids:
                cls.objects.filter(id__in=expired_ids).delete()
        except DatabaseError as e:
            CyLog.warning(message="[Locker] Skip deleting the expired tokens of user {}: {}".format(user_id, e))

    @classmethod
    def get_token_duration(cls, client_id):
        if client_id in [CLIENT_ID_MOBILE, CLIENT_ID_BROWSER, CLIENT_ID_DESKTOP]:
            return 60 * 86400
        return 4 * 3600

    def _gen_access_token_value(self, expired_time, credential_key):
        created_time = now()
        payload = {
            "nbf": created_time,
            "exp": expired_time,
            "iss": "https://locker.io",
            "client_id": self.device.client_id,
            "sub": self.device.user.internal_id,
            "auth_time": created_time,
            "idp": "cystack",
            "email_verified": self.device.user.activated,
            "scope": ["api", "offline_access"],
            "jti": str(self.id),
            "device": self.device.device_identifier,
            "orgowner": "",
            "iat": created_time,
            "amr": ["Application"],
            "credential_key": credential_key
        }
        token = jwt.encode(payload, settings.SECRET_KEY, algorithm='HS256')
        return token
