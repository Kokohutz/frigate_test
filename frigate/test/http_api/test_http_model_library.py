"""Tests for the API of the model library."""

from typing import Any
from unittest.mock import patch

from frigate.model_library.hubs import HubName
from frigate.model_library.hubs.base import Format, FoundModel
from frigate.model_library.library import Trouble
from frigate.models import Event, Recordings, ReviewSegment
from frigate.test.http_api.base_http_test import AuthTestClient, BaseTestHttp
from frigate.test.test_model_library import FakeHub, LibraryTest, make_config

FOUND = FoundModel(HubName.KAGGLE, "a/b", "B", "a", "https://x", formats=[Format.ONNX])


class TestHttpModelLibrary(BaseTestHttp, LibraryTest):
    def setUp(self) -> None:
        BaseTestHttp.setUp(self, [Event, Recordings, ReviewSegment])
        LibraryTest.setUp(self)
        self.app = self.create_app()
        self.use(self.config)
        self.app.model_library = self.library
        self.client = AuthTestClient(self.app)

    def use(self, config: Any) -> None:
        self.config = self.app.frigate_config = config

    def get(self, path: str = "", **params: Any) -> Any:
        response = self.client.get(f"/model_library{path}", params=params)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_only_for_administrators(self) -> None:
        viewer = {"remote-user": "viewer", "remote-role": "viewer"}

        for method, path in (
            ("GET", ""),
            ("GET", "/search?hub=kaggle"),
            ("POST", "/upload"),
            ("DELETE", "/fire"),
        ):
            response = self.client.request(
                method, f"/model_library{path}", headers=viewer
            )
            self.assertEqual(response.status_code, 403, path)

    def test_from_search_to_removal(self) -> None:
        with patch.object(FakeHub, "search", lambda *_: ([FOUND], True)):
            answer = self.get("/search", hub="kaggle", words="fire")

        self.assertEqual(answer["models"][0]["id"], "a/b")
        self.assertTrue(answer["has_more"])

        answer = self.get("/describe", hub="huggingface", id="me/fire")
        self.assertEqual(answer["files"][0]["format"], "onnx")

        body = {"hub": "huggingface", "id": "me/fire", "file": "best.onnx"}
        answer = self.client.post("/model_library/download", json=body).json()
        self.assertTrue(answer["success"])
        self.finish(self.library.jobs[0])

        answer = self.get()
        self.assertEqual(answer["jobs"][0]["step"], "done")
        (model,) = answer["models"]
        self.assertEqual(
            model["finds"],
            [
                {"number": 0, "name": "Fire", "label": "fire"},
                {"number": 1, "name": "Smoke", "label": "smoke"},
            ],
        )
        self.assertNotIn("spec", model)

        path = f"/model_library/{model['id']}"
        self.use(
            make_config(
                models={model["id"]: {"things": [{"number": 0, "label": "fire"}]}}
            )
        )
        self.assertEqual(self.client.delete(path).status_code, 409)
        self.use(make_config())
        self.assertEqual(self.client.delete(path).status_code, 200)
        self.assertEqual(self.client.delete(path).status_code, 404)
        self.assertEqual(self.client.delete("/model_library/..%2Fx").status_code, 404)

        job = answer["jobs"][0]["id"]
        path = f"/model_library/jobs/{job}"
        self.assertEqual(self.client.delete(path).status_code, 200)
        self.assertEqual(self.get()["jobs"], [])

    def upload(self, name: str, content: bytes = FakeHub.content) -> Any:
        return self.client.post(
            "/model_library/upload", files={"file": (name, content)}
        ).json()

    def test_uploads(self) -> None:
        self.assertTrue(self.upload("../../Fire.onnx")["success"])
        self.finish(self.library.jobs[0])
        self.assertEqual(self.files(), ["fire"])
        self.assertEqual(self.upload("fire.txt")["problem"], "format")
        self.converter.trouble = Trouble.NO_CONVERTER
        self.assertEqual(self.upload("fire.pt")["problem"], "no_converter")

        with patch("frigate.api.model_library.MAX_FILE_SIZE", 10):
            self.assertEqual(self.upload("fire.onnx")["problem"], "too_large")

        self.assertEqual(self.files(), ["fire"])

    def test_local_mode(self) -> None:
        config = make_config()
        config.local_mode = True
        self.use(config)
        self.assertTrue(self.get()["is_blocked"])

        for path in ("/search", "/describe"):
            answer = self.get(path, hub="kaggle", id="a/b")
            self.assertEqual(answer["problem"], "local_mode")

        body = {"hub": "kaggle", "id": "a/b", "file": "x"}
        answer = self.client.post("/model_library/download", json=body).json()
        self.assertEqual(answer["problem"], "local_mode")

    def test_tells_which_sites_know_the_user(self) -> None:
        self.use(make_config(roboflow_key="secret"))
        answer = self.get()
        self.assertTrue(answer["sites"]["roboflow"]["has_login"])
        self.assertFalse(answer["sites"]["kaggle"]["has_login"])
        self.assertNotIn("secret", str(answer))
