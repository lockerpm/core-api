from django.contrib.auth.models import AnonymousUser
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
