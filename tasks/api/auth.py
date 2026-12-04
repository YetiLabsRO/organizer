"""Hardened dj-rest-auth pieces: per-IP throttles on the login and reset endpoints.

The throttle classes key on the client IP only. ``NUM_PROXIES`` (settings) tells DRF how many
trusted proxies append to ``X-Forwarded-For``; with 1, the rightmost entry (the one our edge nginx
writes) is used, so a client cannot dodge a limit by sending its own ``X-Forwarded-For``.
"""

import logging
from functools import wraps

from dj_rest_auth.views import LoginView, PasswordResetConfirmView, PasswordResetView
from django.conf import settings
from django.core.cache import cache
from django.http import HttpResponse
from redis.exceptions import RedisError
from rest_framework.throttling import BaseThrottle, SimpleRateThrottle

logger = logging.getLogger(__name__)

class _FailOpenIPThrottle(SimpleRateThrottle):
    """Per-IP throttle that lets the request through if the cache backend is unreachable."""

    def get_cache_key(self, request, view):
        return self.cache_format % {"scope": self.scope, "ident": self.get_ident(request)}

    def allow_request(self, request, view):
        try:
            return super().allow_request(request, view)
        except RedisError:
            logger.warning("Throttle cache unreachable; allowing request (scope=%s)", self.scope)
            return True


class LoginBurstThrottle(_FailOpenIPThrottle):
    scope = "login_burst"


class LoginSustainedThrottle(_FailOpenIPThrottle):
    scope = "login_sustained"


class PasswordResetThrottle(_FailOpenIPThrottle):
    scope = "password_reset"


class PasswordResetConfirmThrottle(_FailOpenIPThrottle):
    scope = "password_reset_confirm"


class ThrottledLoginView(LoginView):
    throttle_classes = [LoginBurstThrottle, LoginSustainedThrottle]


class ThrottledPasswordResetView(PasswordResetView):
    throttle_classes = [PasswordResetThrottle]


class ThrottledPasswordResetConfirmView(PasswordResetConfirmView):
    throttle_classes = [PasswordResetConfirmThrottle]


def throttle_admin_login(view, limit=None, window=None):
    """Wrap the admin login so POSTs beyond ``limit`` per ``window`` seconds per IP get a 429."""
    limit = limit or settings.ADMIN_LOGIN_ATTEMPTS
    window = window or settings.ADMIN_LOGIN_WINDOW_SECONDS

    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if request.method == "POST":
            key = f"admin_login_attempts:{BaseThrottle().get_ident(request)}"
            try:
                cache.add(key, 0, window)
                attempts = cache.incr(key)
            except RedisError:
                logger.warning("Throttle cache unreachable; allowing admin login")
                attempts = 0
            if attempts > limit:
                return HttpResponse("Too many login attempts. Try again later.", status=429, content_type="text/plain")
        return view(request, *args, **kwargs)

    return wrapper
