"""The page of the docs that lists the whole API."""

import importlib.util
from unittest import skipUnless

from fastapi import FastAPI

from frigate.models import Event, Recordings, ReviewSegment
from frigate.test.http_api.base_http_test import BaseTestHttp

# it isn't part of the image
GENERATOR = "generate_api_auth_spec"


def _list(app: FastAPI) -> set[tuple[str, str]]:
    return {
        (path, method)
        for path, methods in app.openapi()["paths"].items()
        for method in methods
    }


@skipUnless(importlib.util.find_spec(GENERATOR), "Only in the repository")
class TestApiDocs(BaseTestHttp):
    def setUp(self) -> None:
        super().setUp([Event, Recordings, ReviewSegment])

    def test_has_every_part_of_the_api(self) -> None:
        """What writes the page has its own list of parts, where new ones get missed."""
        documented = _list(importlib.import_module(GENERATOR).build_app())
        self.assertGreater(len(documented), 100)
        self.assertEqual(_list(self.create_app()) - documented, set())
