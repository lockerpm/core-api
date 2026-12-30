from typing import Optional, Tuple

from django.contrib.auth.models import AnonymousUser
from django.utils.crypto import salted_hmac
from rest_framework import throttling

from locker_server.shared.utils.network import get_ip_by_request


class AppBaseThrottle(throttling.ScopedRateThrottle):
    """
    General throttle class
    """

    def get_ident(self, request):
        """
        Get the ident of an anonymous request by IP.
        The ident must not come from the request body, the clients could change it to bypass the throttle
        :param request:
        :return:
        """
        return get_ip_by_request(request)

    def get_cache_key(self, request, view):
        """
        If `view.throttle_scope` is not set, don't apply this throttle.

        Otherwise generate the unique cache key by concatenating the user id
        with the '.throttle_scope` property of the view.
        """
        if request.user and not isinstance(request.user, AnonymousUser):
            try:
                ident = request.auth.user.user_id
            except AttributeError:
                # The auth user is AccessKey
                try:
                    ident = request.auth.user.client_id
                except AttributeError:
                    ident = self.get_ident(request)
        else:
            ident = self.get_ident(request)

        return self.cache_format % {
            'scope': self.scope,
            'ident': ident
        }


class QuickShareRecipientThrottle(AppBaseThrottle):
    """
    Limit the requests per (quick share, recipient email), so using many IPs does not bypass it.
    It is used next to the IP throttle. The requests without a recipient are only limited by IP
    """
    scope_attr = "recipient_throttle_scope"

    def get_recipient(self, request, view) -> Optional[Tuple[str, str]]:
        data = request.data
        email = data.get("email") if hasattr(data, "get") else None
        access_id = view.kwargs.get("pk")
        email = email.strip().lower() if isinstance(email, str) else ""
        if not email or not access_id:
            return None
        # MySQL matches look-alike letters (U+017F is "s", U+0131 is "i"...) with the recipient email.
        # All non-ASCII spellings share one bucket, so they do not multiply the limit
        return str(access_id), email if email.isascii() else "non-ascii"

    def get_cache_key(self, request, view):
        recipient = self.get_recipient(request, view)
        if recipient is None:
            return None
        return self.cache_format % {
            'scope': self.scope,
            'ident': salted_hmac(
                "locker_server.quick_share.recipient.throttle", "\x1f".join(recipient), algorithm="sha256"
            ).hexdigest()
        }


class QuickShareCodeThrottle(QuickShareRecipientThrottle):
    """
    Limit the one time code checks per recipient.
    The requests that do not check a code (e.g. opening the quick share by a token) are not counted
    """

    def get_recipient(self, request, view) -> Optional[Tuple[str, str]]:
        data = request.data
        if not hasattr(data, "get") or not data.get("code"):
            return None
        return super().get_recipient(request, view)
