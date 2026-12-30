"""Tests for the fork's 2FA / WebAuthn / audit / config-redaction auth paths."""

import asyncio
import json
import os
import secrets
import time
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi import HTTPException
from joserfc import jwt

from frigate.api import auth as auth_module
from frigate.api.auth import (
    TWO_FA_MAX_FAILURES,
    _exchange_2fa_challenge_for_session,
    hash_password,
    require_admin_by_default,
)
from frigate.auth.totp import current_code, generate_secret, hash_recovery_code
from frigate.models import AuditLog, Event, User, WebAuthnCredential
from frigate.test.http_api.base_http_test import AuthTestClient, BaseTestHttp

PASSWORD = "correct horse battery staple"


class TestHttp2FA(BaseTestHttp):
    def setUp(self):
        env = patch.dict(os.environ, {"FRIGATE_JWT_SECRET": secrets.token_hex(32)})
        env.start()
        self.addCleanup(env.stop)
        super().setUp([Event, User, AuditLog, WebAuthnCredential])
        auth_module._two_fa_failures.clear()
        self.app = super().create_app()
        self.app.config_publisher = Mock()

    def _create_user(self, username="alice", role="admin", **fields):
        User.insert(
            {
                User.username: username,
                User.password_hash: hash_password(PASSWORD, iterations=1000),
                User.role: role,
                User.notification_tokens: [],
                **{getattr(User, k): v for k, v in fields.items()},
            }
        ).execute()

    def _challenge(self, client, username="alice"):
        resp = client.post(
            "/login",
            json={"user": username, "password": PASSWORD},
            headers={"remote-user": "", "remote-role": ""},
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertTrue(body["requires_2fa"])
        return body["challenge"]

    # ------------------------------------------------------------------
    def test_login_2fa_is_exempt_from_global_admin_guard(self):
        """nginx serves /api/login* with auth_request off: no remote-role."""
        checker = require_admin_by_default()
        request = SimpleNamespace(
            url=SimpleNamespace(path="/login/2fa"),
            scope={},
            path_params={},
            headers={},
            app=SimpleNamespace(frigate_config=SimpleNamespace(cameras={})),
        )
        asyncio.run(checker(request))  # must not raise

        request.url.path = "/2fa/setup"
        with self.assertRaises(HTTPException):
            asyncio.run(checker(request))

    def test_setup_and_enable_use_remote_user_header(self):
        self._create_user()
        with AuthTestClient(self.app) as client:
            resp = client.post(
                "/2fa/setup", headers={"remote-user": "alice", "remote-role": "admin"}
            )
            self.assertEqual(resp.status_code, 200, resp.text)
            secret = resp.json()["secret"]

            resp = client.post(
                "/2fa/enable",
                json={"code": current_code(secret)},
                headers={"remote-user": "alice", "remote-role": "admin"},
            )
            self.assertEqual(resp.status_code, 200, resp.text)
            codes = resp.json()["recovery_codes"]
            self.assertEqual(len(codes), 10)

        user = User.get_by_id("alice")
        self.assertTrue(user.totp_enabled)
        self.assertNotIn(codes[0], user.recovery_codes)  # stored hashed

    def test_setup_refuses_to_overwrite_enabled_2fa(self):
        secret = generate_secret()
        self._create_user(totp_secret=secret, totp_enabled=True)
        with AuthTestClient(self.app) as client:
            resp = client.post(
                "/2fa/setup", headers={"remote-user": "alice", "remote-role": "admin"}
            )
        self.assertEqual(resp.status_code, 409)
        user = User.get_by_id("alice")
        self.assertEqual(user.totp_secret, secret)
        self.assertTrue(user.totp_enabled)

    def test_anonymous_internal_user_cannot_setup(self):
        with AuthTestClient(self.app) as client:
            resp = client.post(
                "/2fa/setup",
                headers={"remote-user": "anonymous", "remote-role": "admin"},
            )
        self.assertEqual(resp.status_code, 401)

    def test_login_2fa_success_sets_cookie(self):
        secret = generate_secret()
        self._create_user(totp_secret=secret, totp_enabled=True)
        with AuthTestClient(self.app) as client:
            challenge = self._challenge(client)
            resp = client.post(
                "/login/2fa",
                json={"challenge": challenge, "code": current_code(secret)},
            )
        self.assertEqual(resp.status_code, 200, resp.text)
        self.assertIn("frigate_token", resp.headers.get("set-cookie", ""))

    def test_second_step_remembers_who_wants_to_stay_logged_in(self):
        secret = generate_secret()
        self._create_user(totp_secret=secret, totp_enabled=True)
        for keep, days in ((True, 120), (False, 1)):
            with AuthTestClient(self.app) as client:
                body = {"user": "alice", "password": PASSWORD, "keep_logged_in": keep}
                challenge = client.post("/login", json=body).json()["challenge"]
                resp = client.post(
                    "/login/2fa",
                    json={"challenge": challenge, "code": current_code(secret)},
                )
            self.assertEqual(resp.status_code, 200, resp.text)
            self.assertIn(f"Max-Age={days * 86400};", resp.headers["set-cookie"])

    def test_login_2fa_locks_out_after_repeated_failures(self):
        secret = generate_secret()
        self._create_user(totp_secret=secret, totp_enabled=True)
        good = current_code(secret)
        bad = "000000" if good != "000000" else "111111"
        with AuthTestClient(self.app) as client:
            challenge = self._challenge(client)
            for _ in range(TWO_FA_MAX_FAILURES):
                resp = client.post(
                    "/login/2fa", json={"challenge": challenge, "code": bad}
                )
                self.assertEqual(resp.status_code, 401)
            # Even the correct code is now refused until the window expires.
            resp = client.post(
                "/login/2fa", json={"challenge": challenge, "code": good}
            )
        self.assertEqual(resp.status_code, 429)

    def test_recovery_code_is_single_use(self):
        code = "ABCD-EF01-2345"
        self._create_user(
            totp_secret=generate_secret(),
            totp_enabled=True,
            recovery_codes=json.dumps([hash_recovery_code(code)]),
        )
        with AuthTestClient(self.app) as client:
            challenge = self._challenge(client)
            first = client.post(
                "/login/2fa", json={"challenge": challenge, "code": code}
            )
            second = client.post(
                "/login/2fa", json={"challenge": challenge, "code": code}
            )
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 401)
        self.assertEqual(json.loads(User.get_by_id("alice").recovery_codes), [])

    def test_failed_login_is_audited_with_forwarded_ip(self):
        self._create_user()
        with AuthTestClient(self.app) as client:
            client.post(
                "/login",
                json={"user": "alice", "password": "wrong"},
                headers={"x-forwarded-for": "203.0.113.7"},
            )
        entry = AuditLog.get(AuditLog.action == "login_failed")
        self.assertEqual(entry.user, "alice")
        self.assertEqual(entry.ip, "203.0.113.7")

    def test_webauthn_exchange_returns_sendable_response(self):
        """The DI Response has status_code=None; the exchange must not return it."""
        token = jwt.encode(
            {"alg": "HS256"},
            {"u": "alice", "r": "admin", "exp": int(time.time()) + 60, "stage": "2fa"},
            self.app.jwt_token,
        )
        request = Mock()
        request.app = self.app
        request.headers = {}
        request.client = None
        resp = asyncio.run(_exchange_2fa_challenge_for_session("alice", token, request))
        self.assertEqual(resp.status_code, 200)
        self.assertIn("frigate_token", resp.headers.get("set-cookie", ""))

        with self.assertRaises(HTTPException):
            asyncio.run(_exchange_2fa_challenge_for_session("mallory", token, request))

    def test_webauthn_auth_begin_requires_challenge_token(self):
        with AuthTestClient(self.app) as client:
            resp = client.post(
                "/auth/webauthn/auth/begin",
                json={"username": "alice", "challenge_token": "garbage"},
            )
            missing = client.post(
                "/auth/webauthn/auth/begin", json={"username": "alice"}
            )
        # 501 if the optional webauthn package is absent; never a credential
        # lookup (404) for an unauthenticated caller.
        self.assertIn(resp.status_code, (401, 501))
        self.assertEqual(missing.status_code, 422)

    def test_passkey_only_user_must_complete_second_factor(self):
        """A registered passkey is a second factor even without TOTP."""
        self._create_user()
        WebAuthnCredential.create(
            username="alice", credential_id="ab" * 16, public_key="00", created_at=1.0
        )
        with AuthTestClient(self.app) as client:
            resp = client.post(
                "/login",
                json={"user": "alice", "password": PASSWORD},
                headers={"remote-user": "", "remote-role": ""},
            )
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertTrue(body["requires_2fa"])
        self.assertEqual(body["methods"], ["webauthn"])
        self.assertNotIn("frigate_token", resp.headers.get("set-cookie", ""))

    def test_login_lists_both_second_factors(self):
        self._create_user(totp_enabled=True, totp_secret=generate_secret())
        WebAuthnCredential.create(
            username="alice", credential_id="cd" * 16, public_key="00", created_at=1.0
        )
        with AuthTestClient(self.app) as client:
            resp = client.post(
                "/login",
                json={"user": "alice", "password": PASSWORD},
                headers={"remote-user": "", "remote-role": ""},
            )
        self.assertEqual(resp.json()["methods"], ["totp", "webauthn"])

    def test_webauthn_auth_begin_returns_allowed_credentials(self):
        """Regression: allow_credentials must be descriptors, not dicts (500)."""
        try:
            import webauthn  # noqa: F401
        except ImportError:
            self.skipTest("webauthn package not installed")
        self._create_user()
        WebAuthnCredential.create(
            username="alice", credential_id="ef" * 16, public_key="00", created_at=1.0
        )
        with AuthTestClient(self.app) as client:
            challenge = self._challenge(client)
            resp = client.post(
                "/auth/webauthn/auth/begin",
                json={"username": "alice", "challenge_token": challenge},
            )
        self.assertEqual(resp.status_code, 200)
        allowed = resp.json()["allowCredentials"]
        self.assertEqual(len(allowed), 1)
        self.assertEqual(allowed[0]["type"], "public-key")

    def test_passkey_device_label(self):
        from frigate.api.webauthn import _device_label

        mac_chrome = (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
        )
        iphone = (
            "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) "
            "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile Safari/604.1"
        )
        self.assertEqual(_device_label(mac_chrome), "Chrome on macOS")
        self.assertEqual(_device_label(iphone), "Safari on iPhone")
        self.assertEqual(_device_label(""), "Browser")

    def test_legacy_passkey_names_are_relabelled(self):
        from frigate.api.webauthn import _display_name

        self.assertEqual(
            _display_name("Passkey (Mozilla/5.0 (X11; Linux x86_64) AppleWeb)"),
            "Browser on Linux",
        )
        self.assertEqual(_display_name("Chrome on macOS"), "Chrome on macOS")
        self.assertEqual(
            _display_name("Passkey (work laptop)"), "Passkey (work laptop)"
        )

    def test_webauthn_expected_origin_keeps_port(self):
        from frigate.api.webauthn import _expected_origin

        request = SimpleNamespace(
            headers={
                "x-forwarded-proto": "https",
                "x-forwarded-host": "nvr.local:8971",
                "host": "nvr.local",
            },
            url=SimpleNamespace(hostname="nvr.local"),
        )
        self.assertEqual(_expected_origin(request), "https://nvr.local:8971")

    def test_delete_user_removes_passkeys(self):
        self._create_user(username="bob", role="viewer")
        WebAuthnCredential.create(
            username="bob", credential_id="aa", public_key="bb", created_at=1.0
        )
        with AuthTestClient(self.app) as client:
            resp = client.delete("/users/bob")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(
            WebAuthnCredential.select()
            .where(WebAuthnCredential.username == "bob")
            .count(),
            0,
        )

    def test_config_redacts_new_secrets(self):
        self.minimal_config["federation"] = {
            "enabled": True,
            "instances": [{"url": "https://remote", "token": "fed-secret"}],
        }
        self.minimal_config["event_router"] = {
            "sinks": {
                "telegram": {"bot_token": "tg-secret", "chat_id": "1"},
                "discord": {"webhook_url": "https://discord/hook-secret"},
                "s3": {"access_key_id": "AKIA", "secret_access_key": "s3-secret"},
            }
        }
        app = super().create_app()
        with AuthTestClient(app) as client:
            resp = client.get(
                "/config", headers={"remote-user": "viewer", "remote-role": "viewer"}
            )
        self.assertEqual(resp.status_code, 200)
        text = resp.text
        for secret in ("fed-secret", "tg-secret", "hook-secret", "AKIA", "s3-secret"):
            self.assertNotIn(secret, text)
        self.assertNotIn("messages", resp.json())
        self.assertEqual(
            resp.json()["federation"]["instances"][0]["url"], "https://remote"
        )
