"""Tests for the MCP endpoint (/api/mcp) and MCP agent tokens."""

import json
import os
import time
from unittest.mock import AsyncMock, MagicMock, Mock, patch

from joserfc import jwt

from frigate.api.auth import create_encoded_jwt, hash_password, is_mcp_url
from frigate.api.fastapi_app import create_fastapi_app
from frigate.api.mcp import create_agent_token
from frigate.config import FrigateConfig
from frigate.config.camera.updater import CameraConfigUpdatePublisher
from frigate.const import JWT_SECRET_ENV_VAR
from frigate.models import AuditLog, Event, Recordings, ReviewSegment, User
from frigate.test.http_api.base_http_test import AuthTestClient, BaseTestHttp

PASSWORD = "correct-horse-battery"


def _rpc(method, params=None, request_id=1):
    message = {"jsonrpc": "2.0", "method": method, "id": request_id}
    if params is not None:
        message["params"] = params
    return message


@patch.dict(os.environ, {JWT_SECRET_ENV_VAR: "test-secret"})
class TestHttpMcp(BaseTestHttp):
    def setUp(self):
        super().setUp(models=[Event, Recordings, ReviewSegment, User, AuditLog])
        self.config_dict = {
            "mqtt": {"host": "mqtt"},
            "mcp": {"enabled": True},
            "auth": {"enabled": True, "roles": {"garage": ["front_door"]}},
            "networking": {"listen": {"internal": 5000, "external": 8971}},
            "cameras": {
                name: {
                    "ffmpeg": {
                        "inputs": [
                            {"path": "rtsp://10.0.0.1:554/video", "roles": ["detect"]}
                        ]
                    },
                    "detect": {"height": 1080, "width": 1920, "fps": 5},
                }
                for name in ("front_door", "back_yard")
            },
        }
        User.delete().execute()
        for username, role in (("admin", "admin"), ("bob", "garage")):
            User.insert(
                {
                    User.username: username,
                    User.role: role,
                    User.password_hash: hash_password(PASSWORD, iterations=1),
                    User.notification_tokens: [],
                }
            ).execute()

    def _app(self, **overrides):
        config = dict(self.config_dict)
        config.update(overrides)
        publisher = Mock(spec=CameraConfigUpdatePublisher)
        publisher.publisher = MagicMock()
        return create_fastapi_app(
            FrigateConfig(**config),
            self.db,
            None,
            None,
            None,
            None,
            None,
            None,
            publisher,
            None,
            enforce_default_admin=True,
        )

    def _post(self, client, payload, user="admin", role="admin"):
        return client.post(
            "/mcp",
            content=json.dumps(payload),
            headers={
                "remote-user": user,
                "remote-role": role,
                "content-type": "application/json",
                "accept": "application/json, text/event-stream",
            },
        )

    # protocol

    def test_initialize_negotiates_version(self):
        with AuthTestClient(self._app()) as client:
            resp = self._post(
                client,
                _rpc(
                    "initialize",
                    {
                        "protocolVersion": "2025-06-18",
                        "capabilities": {},
                        "clientInfo": {"name": "test", "version": "1"},
                    },
                ),
            )
            unknown = self._post(
                client, _rpc("initialize", {"protocolVersion": "1999-01-01"})
            )

        self.assertEqual(resp.status_code, 200)
        result = resp.json()["result"]
        self.assertEqual(result["protocolVersion"], "2025-06-18")
        self.assertIn("tools", result["capabilities"])
        self.assertEqual(result["serverInfo"]["name"], "frigate")
        self.assertIn("get_frigate_context", result["instructions"])
        self.assertEqual(unknown.json()["result"]["protocolVersion"], "2025-11-25")

    def test_notification_gets_202_without_body(self):
        with AuthTestClient(self._app()) as client:
            resp = self._post(
                client, {"jsonrpc": "2.0", "method": "notifications/initialized"}
            )
        self.assertEqual(resp.status_code, 202)
        self.assertEqual(resp.content, b"")

    def test_unknown_method_and_discover_are_method_not_found(self):
        with AuthTestClient(self._app()) as client:
            for method in ("server/discover", "resources/list", "nope"):
                resp = self._post(client, _rpc(method))
                self.assertEqual(resp.json()["error"]["code"], -32601, method)

    def test_bad_json_and_bad_messages(self):
        with AuthTestClient(self._app()) as client:
            bad = client.post(
                "/mcp", content=b"{not json", headers={"remote-role": "admin"}
            )
            not_rpc = self._post(client, {"method": "ping", "id": 1})
            empty_batch = self._post(client, [])

        self.assertEqual(bad.status_code, 400)
        self.assertEqual(bad.json()["error"]["code"], -32700)
        self.assertEqual(not_rpc.json()["error"]["code"], -32600)
        self.assertEqual(empty_batch.status_code, 400)

    def test_batch(self):
        with AuthTestClient(self._app()) as client:
            resp = self._post(
                client,
                [
                    _rpc("ping", request_id=1),
                    {"jsonrpc": "2.0", "method": "notifications/initialized"},
                    _rpc("ping", request_id=2),
                ],
            )
        self.assertEqual([r["id"] for r in resp.json()], [1, 2])

    def test_get_and_delete_are_not_offered(self):
        with AuthTestClient(self._app()) as client:
            self.assertEqual(client.get("/mcp").status_code, 405)
            self.assertEqual(client.delete("/mcp").status_code, 405)

    def test_disabled_server_refuses(self):
        with AuthTestClient(self._app(mcp={"enabled": False})) as client:
            resp = self._post(client, _rpc("ping"))
        self.assertEqual(resp.status_code, 403)
        self.assertIn("turned off", resp.json()["error"]["message"])

    # tools

    def _tool_names(self, client, role):
        resp = self._post(client, _rpc("tools/list"), user="u", role=role)
        return {t["name"]: t for t in resp.json()["result"]["tools"]}

    def test_admin_gets_write_tools_viewer_does_not(self):
        with AuthTestClient(self._app()) as client:
            admin_tools = self._tool_names(client, "admin")
            viewer_tools = self._tool_names(client, "viewer")

        for name in ("set_camera_state", "create_export", "start_camera_watch"):
            self.assertIn(name, admin_tools)
            self.assertNotIn(name, viewer_tools)
        for name in ("get_frigate_context", "search_objects", "get_recap"):
            self.assertIn(name, viewer_tools)

        set_state = admin_tools["set_camera_state"]
        self.assertFalse(set_state["annotations"]["readOnlyHint"])
        self.assertEqual(set_state["inputSchema"]["type"], "object")
        self.assertEqual(
            set_state["inputSchema"]["required"], ["camera", "feature", "value"]
        )
        self.assertTrue(viewer_tools["search_objects"]["annotations"]["readOnlyHint"])
        self.assertNotIn("required", viewer_tools["get_frigate_context"]["inputSchema"])

    def test_viewer_cannot_call_write_tool(self):
        with AuthTestClient(self._app()) as client:
            resp = self._post(
                client,
                _rpc(
                    "tools/call",
                    {
                        "name": "set_camera_state",
                        "arguments": {
                            "camera": "front_door",
                            "feature": "detect",
                            "value": "OFF",
                        },
                    },
                ),
                user="v",
                role="viewer",
            )
        self.assertEqual(resp.json()["error"]["code"], -32602)

    def test_context_tool_respects_camera_access(self):
        with AuthTestClient(self._app()) as client:
            resp = self._post(
                client,
                _rpc("tools/call", {"name": "get_frigate_context", "arguments": {}}),
                user="bob",
                role="garage",
            )
        result = resp.json()["result"]
        self.assertFalse(result["isError"])
        context = json.loads(result["content"][0]["text"])
        self.assertEqual([c["id"] for c in context["cameras"]], ["front_door"])
        self.assertFalse(context["can_change_settings"])
        self.assertIn("server_time_local", context)
        self.assertNotIn("back_yard", context["guidance"])

    def test_objects_can_be_searched(self):
        self.insert_mock_event("mine", camera="front_door")
        self.insert_mock_event("hidden", camera="back_yard")

        with AuthTestClient(self._app()) as client:
            resp = self._post(
                client,
                _rpc("tools/call", {"name": "search_objects", "arguments": {}}),
                user="bob",
                role="garage",
            )
        result = resp.json()["result"]
        self.assertFalse(result["isError"])
        found = json.loads(result["content"][0]["text"])
        self.assertEqual([event["id"] for event in found], ["mine"])

    def test_image_results_become_image_blocks(self):
        tool_result = {
            "camera": "front_door",
            "_image_url": "data:image/jpeg;base64,QUJD",
            "_image_text": "Here is the live frame",
        }
        with patch(
            "frigate.api.mcp._execute_tool_internal",
            AsyncMock(return_value=tool_result),
        ):
            with AuthTestClient(self._app()) as client:
                resp = self._post(
                    client,
                    _rpc(
                        "tools/call",
                        {
                            "name": "get_live_context",
                            "arguments": {"camera": "front_door"},
                        },
                    ),
                )
        content = resp.json()["result"]["content"]
        self.assertEqual(
            content[1], {"type": "image", "data": "QUJD", "mimeType": "image/jpeg"}
        )
        text = json.loads(content[0]["text"])
        self.assertNotIn("_image_url", text)
        self.assertEqual(text["image"], "Here is the live frame")

    def test_tool_errors_are_reported_in_result(self):
        with patch(
            "frigate.api.mcp._execute_tool_internal",
            AsyncMock(side_effect=RuntimeError("boom")),
        ):
            with AuthTestClient(self._app()) as client:
                failed = self._post(
                    client,
                    _rpc("tools/call", {"name": "get_recap", "arguments": {}}),
                )
        result = failed.json()["result"]
        self.assertTrue(result["isError"])
        self.assertNotIn("boom", result["content"][0]["text"])

    def test_unknown_tool_is_invalid_params(self):
        with AuthTestClient(self._app()) as client:
            resp = self._post(
                client, _rpc("tools/call", {"name": "rm_rf", "arguments": {}})
            )
        self.assertEqual(resp.json()["error"]["code"], -32602)

    # agent tokens

    def _auth(self, client, token, url="/api/mcp", source="bearer"):
        headers = {"x-server-port": "8971", "x-original-url": url}
        if source == "bearer":
            headers["authorization"] = f"Bearer {token}"
        else:
            client.cookies.set("frigate_token", token)
        resp = client.get("/auth", headers=headers)
        client.cookies.clear()
        return resp

    def test_is_mcp_url(self):
        for url in ("/api/mcp", "/api/mcp/", "/api/mcp?x=1", "/base/api/mcp"):
            self.assertTrue(is_mcp_url(url), url)
        for url in (None, "", "/api/mcp/token", "/api/mcpx", "/api/config", "/"):
            self.assertFalse(is_mcp_url(url), url)

    def test_agent_token_only_opens_mcp(self):
        app = self._app()
        token, _ = create_agent_token("bob", "garage", 30, app.jwt_token)
        with AuthTestClient(app) as client:
            ok = self._auth(client, token)
            for url in ("/api/config", "/api/mcp/token", "/", "/api/events"):
                self.assertEqual(self._auth(client, token, url).status_code, 403, url)
            cookie = self._auth(client, token, source="cookie")

        self.assertEqual(ok.status_code, 202)
        self.assertEqual(ok.headers["remote-user"], "bob")
        self.assertEqual(ok.headers["remote-role"], "garage")
        self.assertEqual(cookie.status_code, 403)

    def test_agent_token_refused_when_mcp_disabled(self):
        app = self._app(mcp={"enabled": False})
        token, _ = create_agent_token("bob", "garage", 30, app.jwt_token)
        with AuthTestClient(app) as client:
            self.assertEqual(self._auth(client, token).status_code, 403)

    def test_unknown_scope_refused(self):
        app = self._app()
        token = jwt.encode(
            {"alg": "HS256"},
            {
                "sub": "bob",
                "exp": int(time.time()) + 600,
                "iat": int(time.time()),
                "scope": "other",
            },
            app.jwt_token,
        )
        with AuthTestClient(app) as client:
            self.assertEqual(self._auth(client, token).status_code, 403)

    def test_normal_session_still_opens_mcp(self):
        app = self._app()
        token = create_encoded_jwt(
            "bob", "garage", int(time.time()) + 600, app.jwt_token
        )
        with AuthTestClient(app) as client:
            self.assertEqual(self._auth(client, token).status_code, 202)
            self.assertEqual(self._auth(client, token, "/api/config").status_code, 202)

    def test_agent_token_revoked_by_password_change_and_delete(self):
        app = self._app()
        token, _ = create_agent_token("bob", "garage", 30, app.jwt_token)
        app.user_sessions["bob"] = ("garage", int(time.time()) + 5)
        with AuthTestClient(app) as client:
            self.assertEqual(self._auth(client, token).status_code, 401)
            del app.user_sessions["bob"]
            self.assertEqual(self._auth(client, token).status_code, 401)

    def test_create_token(self):
        app = self._app()
        with AuthTestClient(app) as client:
            resp = client.post("/mcp/token", json={"username": "bob", "days": 30})
            too_long = client.post("/mcp/token", json={"username": "bob", "days": 91})
            missing = client.post("/mcp/token", json={"username": "nobody", "days": 1})
            viewer = client.post(
                "/mcp/token",
                json={"username": "bob", "days": 1},
                headers={"remote-user": "bob", "remote-role": "viewer"},
            )

        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        claims = jwt.decode(body["token"], app.jwt_token).claims
        self.assertEqual(claims["sub"], "bob")
        self.assertEqual(claims["scope"], "mcp")
        self.assertAlmostEqual(claims["exp"] - claims["iat"], 30 * 86400, delta=2)
        self.assertEqual(body["role"], "garage")
        self.assertEqual(too_long.status_code, 400)
        self.assertEqual(missing.status_code, 404)
        self.assertEqual(viewer.status_code, 403)

        entry = AuditLog.get(AuditLog.action == "mcp_token_created")
        self.assertEqual(entry.user, "admin")
        self.assertNotIn(body["token"], entry.details)

    def test_create_token_needs_mcp_enabled(self):
        with AuthTestClient(self._app(mcp={"enabled": False})) as client:
            resp = client.post("/mcp/token", json={"username": "bob", "days": 1})
        self.assertEqual(resp.status_code, 400)
