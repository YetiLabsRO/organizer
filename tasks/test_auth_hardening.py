"""Hardening of the unauthenticated auth surface: enumeration, brute force, WebSocket Origin."""

from unittest import mock

from channels.testing.websocket import WebsocketCommunicator
from django.contrib.auth import get_user_model
from django.contrib.auth.tokens import default_token_generator
from django.core.cache import cache
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from organizer.asgi import application
from tasks.routing import websocket_application

User = get_user_model()

CONFIRM_URL = "/rest-auth/password/reset/confirm/"
IN_MEMORY_LAYER = {"default": {"BACKEND": "channels.layers.InMemoryChannelLayer"}}


class PasswordResetConfirmTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user(username="reset", email="r@example.com", password="old-pw-12345")

    def setUp(self):
        cache.clear()

    def _post(self, uid, token, password="Brand-new-pw-98765"):
        return self.client.post(
            CONFIRM_URL, {"uid": uid, "token": token, "new_password1": password, "new_password2": password}
        )

    def test_existing_user_bad_token_and_missing_user_are_identical(self):
        existing_uid = urlsafe_base64_encode(force_bytes(self.user.pk))
        missing_uid = urlsafe_base64_encode(force_bytes(self.user.pk + 1000))
        bad_token = self._post(existing_uid, "bad-token")
        missing = self._post(missing_uid, "bad-token")
        garbage = self._post("!!!", "bad-token")
        self.assertEqual(bad_token.status_code, 400)
        self.assertEqual(bad_token.content, missing.content)
        self.assertEqual(bad_token.content, garbage.content)
        self.assertNotIn(b"uid", bad_token.content)

    def test_valid_uid_and_token_resets_password(self):
        uid = urlsafe_base64_encode(force_bytes(self.user.pk))
        response = self._post(uid, default_token_generator.make_token(self.user))
        self.assertEqual(response.status_code, 200)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("Brand-new-pw-98765"))

    def test_password_errors_only_after_uid_and_token_valid(self):
        uid = urlsafe_base64_encode(force_bytes(self.user.pk))
        response = self._post(uid, default_token_generator.make_token(self.user), password="123")
        self.assertEqual(response.status_code, 400)
        self.assertIn("new_password2", response.json())


class ThrottleTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_login_is_throttled_after_ten_attempts_a_minute(self):
        payload = {"username": "nobody", "password": "wrong"}
        statuses = [self.client.post("/rest-auth/login/", payload).status_code for _ in range(11)]
        self.assertEqual(statuses[:10], [400] * 10)
        self.assertEqual(statuses[10], 429)

    def test_password_reset_is_throttled_after_five_attempts(self):
        statuses = [
            self.client.post("/rest-auth/password/reset/", {"email": "a@example.com"}).status_code for _ in range(6)
        ]
        self.assertEqual(statuses[5], 429)
        self.assertNotIn(429, statuses[:5])

    def test_password_reset_confirm_is_throttled_after_twenty_attempts(self):
        payload = {"uid": "x", "token": "y", "new_password1": "a", "new_password2": "a"}
        statuses = [self.client.post(CONFIRM_URL, payload).status_code for _ in range(21)]
        self.assertEqual(statuses[20], 429)
        self.assertNotIn(429, statuses[:20])

    def test_throttle_is_per_client_ip(self):
        payload = {"username": "nobody", "password": "wrong"}
        for _ in range(11):
            self.client.post("/rest-auth/login/", payload, REMOTE_ADDR="10.9.9.1")
        other = self.client.post("/rest-auth/login/", payload, REMOTE_ADDR="10.9.9.2")
        self.assertEqual(other.status_code, 400)

    def test_admin_login_is_throttled(self):
        payload = {"username": "nobody", "password": "wrong"}
        statuses = [self.client.post("/admin/login/", payload).status_code for _ in range(11)]
        self.assertNotIn(429, statuses[:10])
        self.assertEqual(statuses[10], 429)


@override_settings(CHANNEL_LAYERS=IN_MEMORY_LAYER)
class WebSocketOriginTests(TransactionTestCase):
    def setUp(self):
        # The validator reads ALLOWED_HOSTS once at import; pin the list it holds.
        patcher = mock.patch.object(websocket_application, "allowed_origins", ["organizer.example"])
        patcher.start()
        self.addCleanup(patcher.stop)

    async def _connect(self, origin):
        headers = [(b"origin", origin.encode())] if origin else []
        communicator = WebsocketCommunicator(application, "/ws/tasks/", headers=headers)
        connected, _ = await communicator.connect()
        if connected:
            await communicator.disconnect()
        return connected

    async def test_foreign_origin_is_refused(self):
        self.assertFalse(await self._connect("https://evil.example"))

    async def test_own_origin_is_accepted(self):
        self.assertTrue(await self._connect("https://organizer.example"))

    async def test_missing_origin_is_refused(self):
        self.assertFalse(await self._connect(None))
