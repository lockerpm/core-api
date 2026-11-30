from unittest.mock import MagicMock

from django.test import SimpleTestCase, override_settings
from rest_framework.settings import api_settings

from locker_server.api.v1_0.user_rewards.views import UserRewardMissionPwdViewSet
from locker_server.shared.throttling.app import AppBaseThrottle


LOCMEM_CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "test-user-reward-throttle",
    }
}


def authenticated_request(user_id: int):
    request = MagicMock()
    request.auth.user.user_id = user_id
    return request


class UserRewardThrottleScopeTestCase(SimpleTestCase):
    def test_claim_rate_is_configured(self):
        # A scope without a rate raises ImproperlyConfigured (HTTP 500)
        self.assertEqual(api_settings.DEFAULT_THROTTLE_RATES.get("user_rewards.claim"), "5/hour")

    def _scope_of(self, action: str) -> str:
        view = UserRewardMissionPwdViewSet()
        view.request = authenticated_request(user_id=1)
        view.action = action
        view.get_throttles()
        return view.throttle_scope

    def test_claim_promo_code_uses_own_scope(self):
        self.assertEqual(self._scope_of("claim_promo_code"), "user_rewards.claim")

    def test_other_actions_keep_default_scope(self):
        for action in ["list", "claim", "list_promo_codes", "completed"]:
            self.assertEqual(self._scope_of(action), "user_authenticated", action)


@override_settings(CACHES=LOCMEM_CACHES)
class UserRewardThrottleRateTestCase(SimpleTestCase):
    def setUp(self):
        AppBaseThrottle.cache.clear()
        self.view = MagicMock(throttle_scope="user_rewards.claim")

    def allow_request(self, user_id: int) -> bool:
        # DRF creates a new throttle instance for each request
        return AppBaseThrottle().allow_request(authenticated_request(user_id=user_id), self.view)

    def test_6th_claim_in_an_hour_is_throttled(self):
        for _ in range(5):
            self.assertTrue(self.allow_request(user_id=1))
        self.assertFalse(self.allow_request(user_id=1))

    def test_each_user_has_own_limit(self):
        for _ in range(5):
            self.allow_request(user_id=1)
        self.assertFalse(self.allow_request(user_id=1))
        self.assertTrue(self.allow_request(user_id=2))
