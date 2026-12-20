from unittest.mock import AsyncMock, patch

from frigate.models import Event, Recordings, ReviewSegment
from frigate.test.http_api.base_http_test import AuthTestClient, BaseTestHttp


class TestHttpHealth(BaseTestHttp):
    def setUp(self):
        super().setUp([Event, Recordings, ReviewSegment])

    def test_health_is_not_shadowed_by_camera_feed_route(self):
        """GET /health must reach the health router, not media's /{camera_name}."""
        app = super().create_app()
        with patch("frigate.api.health.StartupChecker") as checker:
            checker.return_value.run_all = AsyncMock(return_value={})
            with AuthTestClient(app) as client:
                response = client.get("/health")

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["checks"] == {}
        assert "overall" in body
