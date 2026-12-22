"""Tests for the assistants API (/api/assistants/*)."""

from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

from frigate.api.fastapi_app import create_fastapi_app
from frigate.assistants import service as service_module
from frigate.config import FrigateConfig
from frigate.config.camera.updater import CameraConfigUpdatePublisher
from frigate.models import Event, Recordings, ReviewSegment
from frigate.test.http_api.base_http_test import AuthTestClient, BaseTestHttp

ADMIN = {"remote-user": "admin", "remote-role": "admin"}
VIEWER = {"remote-user": "v", "remote-role": "viewer"}


class TestHttpAssistants(BaseTestHttp):
    def setUp(self):
        super().setUp(models=[Event, Recordings, ReviewSegment])
        self.config = FrigateConfig(
            **{
                "mqtt": {"host": "mqtt"},
                "assistants": {"enabled": True},
                "event_router": {
                    "sinks": {"webhook": {"url": "http://127.0.0.1:9/hook"}}
                },
                "cameras": {
                    "front_door": {
                        "ffmpeg": {
                            "inputs": [
                                {"path": "rtsp://10.0.0.1:554/v", "roles": ["detect"]}
                            ]
                        },
                        "detect": {"height": 1080, "width": 1920, "fps": 5},
                    }
                },
            }
        )
        self.service = SimpleNamespace(
            config=self.config,
            status=Mock(return_value={"enabled": True, "calls_today": 3}),
            request=Mock(return_value=True),
            set_away=Mock(),
            notifier=MagicMock(),
        )
        service_module.set_service(self.service)  # type: ignore[arg-type]
        self.addCleanup(service_module.set_service, None)

    def _client(self):
        publisher = Mock(spec=CameraConfigUpdatePublisher)
        publisher.publisher = MagicMock()
        app = create_fastapi_app(
            self.config, self.db, None, None, None, None, None, None, publisher, None
        )
        return AuthTestClient(app)

    def test_admin_only(self):
        with self._client() as client:
            for method, path, body in (
                ("get", "/assistants/status", None),
                ("post", "/assistants/run", {"kind": "recap"}),
                ("post", "/assistants/away", {"away": True}),
                ("post", "/assistants/test", {"channel": "webhook"}),
            ):
                kwargs = {"headers": VIEWER}
                if body is not None:
                    kwargs["json"] = body
                resp = getattr(client, method)(path, **kwargs)
                self.assertEqual(resp.status_code, 403, path)
        self.service.request.assert_not_called()
        self.service.set_away.assert_not_called()

    def test_status_run_and_away(self):
        with self._client() as client:
            resp = client.get("/assistants/status", headers=ADMIN)
            self.assertEqual(resp.json()["calls_today"], 3)

            resp = client.post(
                "/assistants/run",
                json={"kind": "watch", "name": "garage"},
                headers=ADMIN,
            )
            self.assertEqual(resp.status_code, 200)
            self.service.request.assert_called_once_with("watch", "garage")

            resp = client.post("/assistants/run", json={"kind": "nope"}, headers=ADMIN)
            self.assertEqual(resp.status_code, 422)

            self.service.request.return_value = False
            resp = client.post(
                "/assistants/run", json={"kind": "watch", "name": "x"}, headers=ADMIN
            )
            self.assertEqual(resp.status_code, 400)

            resp = client.post("/assistants/away", json={"away": True}, headers=ADMIN)
            self.assertEqual(resp.json(), {"success": True, "away": True})
            self.service.set_away.assert_called_once_with(True)

    def test_channel_test(self):
        with self._client() as client:
            resp = client.post(
                "/assistants/test", json={"channel": "webhook"}, headers=ADMIN
            )
            self.assertEqual(resp.status_code, 200)
            self.service.notifier._send_webhook.assert_called_once()

            # telegram has no credentials configured
            resp = client.post(
                "/assistants/test", json={"channel": "telegram"}, headers=ADMIN
            )
            self.assertEqual(resp.status_code, 400)

            # failures report the error type only, never the URL or token
            self.service.notifier._send_webhook.side_effect = ConnectionError(
                "http://127.0.0.1:9/hook refused"
            )
            resp = client.post(
                "/assistants/test", json={"channel": "webhook"}, headers=ADMIN
            )
            self.assertEqual(resp.status_code, 502)
            self.assertNotIn("127.0.0.1", resp.text)

    def test_unavailable_without_service(self):
        service_module.set_service(None)
        with self._client() as client:
            resp = client.get("/assistants/status", headers=ADMIN)
            self.assertEqual(resp.status_code, 503)
