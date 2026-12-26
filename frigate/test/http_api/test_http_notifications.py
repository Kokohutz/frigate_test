"""Tests for notification registration and the admin row it relies on."""

from types import SimpleNamespace

from frigate.app import FrigateApp
from frigate.config import FrigateConfig
from frigate.models import User
from frigate.test.http_api.base_http_test import AuthTestClient, BaseTestHttp

SUBSCRIPTION = {
    "endpoint": "https://fcm.googleapis.com/fcm/send/dGhpcy1pcy1hLXRva2Vu",
    "keys": {"p256dh": "cHVibGljLWtleQ", "auth": "YXV0aC1zZWNyZXQ"},
}


class TestNotificationRegistration(BaseTestHttp):
    def setUp(self):
        super().setUp([User])

    def _init_auth(self, enabled: bool) -> FrigateConfig:
        config = FrigateConfig(**{**self.minimal_config, "auth": {"enabled": enabled}})
        FrigateApp.init_auth(SimpleNamespace(config=config))
        return config

    def _register(self):
        self.minimal_config["auth"] = {"enabled": False}
        with AuthTestClient(self.create_app()) as client:
            return client.post("/notifications/register", json={"sub": SUBSCRIPTION})

    def test_auth_disabled_fresh_install_persists_token(self):
        self._init_auth(enabled=False)

        assert self._register().status_code == 200
        admin = User.get(User.username == "admin")
        assert admin.password_hash == ""
        assert admin.notification_tokens == [SUBSCRIPTION]

    def test_auth_disabled_does_not_recreate_deleted_admin(self):
        User.insert(
            username="viewer1",
            role="viewer",
            password_hash="x$1$y$z",
            notification_tokens=[],
        ).execute()
        self._init_auth(enabled=False)

        assert User.get_or_none(User.username == "admin") is None
        assert self._register().status_code == 404

    def test_enabling_auth_sets_password_and_keeps_tokens(self):
        self._init_auth(enabled=False)
        assert self._register().status_code == 200

        config = self._init_auth(enabled=True)

        admin = User.get(User.username == "admin")
        assert admin.password_hash.count("$") == 3
        assert admin.notification_tokens == [SUBSCRIPTION]
        assert config.auth.admin_first_time_login is True

    def test_a_device_is_only_registered_once(self):
        self._init_auth(enabled=False)

        assert self._register().status_code == 200
        assert self._register().status_code == 200
        admin = User.get(User.username == "admin")
        assert admin.notification_tokens == [SUBSCRIPTION]


class TestDevices(BaseTestHttp):
    """Each user has devices of their own."""

    def setUp(self):
        super().setUp([User])

        for name in ("anna", "ben"):
            User.insert(
                username=name,
                role="viewer",
                password_hash="x$1$y$z",
                notification_tokens=[],
            ).execute()

        app = self.create_app(enforce_default_admin=True)
        self.client = self.enterContext(AuthTestClient(app))
        self.register("anna")

    def ask(self, what: str, user: str, body: dict):
        headers = {"remote-user": user, "remote-role": "viewer"}
        response = self.client.post(
            f"/notifications/{what}", json=body, headers=headers
        )
        assert response.status_code == 200, response.text
        return response.json()

    def register(self, user: str, endpoint: str = SUBSCRIPTION["endpoint"]):
        self.ask("register", user, {"sub": {**SUBSCRIPTION, "endpoint": endpoint}})

    def has(self, user: str, endpoint: str = SUBSCRIPTION["endpoint"]) -> bool:
        return self.ask("registered", user, {"endpoint": endpoint})["registered"]

    def test_tells_whose_device_it_is(self):
        assert self.has("anna")
        assert not self.has("ben")
        assert not self.has("anna", "https://fcm.googleapis.com/fcm/send/other")

    def test_removes_only_that_device_of_that_user(self):
        other = "https://fcm.googleapis.com/fcm/send/other"
        self.register("anna", other)
        self.register("ben")

        self.ask("unregister", "anna", {"endpoint": SUBSCRIPTION["endpoint"]})

        assert not self.has("anna")
        assert self.has("anna", other)
        assert self.has("ben")

    def test_removes_nothing_that_is_unknown(self):
        self.ask("unregister", "ben", {"endpoint": SUBSCRIPTION["endpoint"]})
        self.ask("unregister", "somebody", {"endpoint": SUBSCRIPTION["endpoint"]})

        assert self.has("anna")
