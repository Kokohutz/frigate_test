"""Tests for the sites that have models, with something that answers like they do."""

import base64
import hashlib
import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from unittest.mock import patch
from urllib.parse import parse_qsl, urlsplit

from frigate.model_library.hubs import (
    HubError,
    HubName,
    Problem,
    base,
    huggingface,
    kaggle,
    open_hub,
    roboflow,
)
from frigate.model_library.hubs.base import Format, Hub
from frigate.model_library.hubs.huggingface import read_names

CONTENT = b"a model" * 1000
FIRE = {
    "id": "somebody/fire-smoke",
    "author": "somebody",
    "downloads": 1200,
    "likes": 7,
    "tags": ["object-detection", "license:mit"],
    "cardData": {"license": "mit"},
    "siblings": [
        {"rfilename": "README.md", "size": 10},
        {"rfilename": "weights/best.pt", "size": 5},
        {
            "rfilename": "onnx/best.onnx",
            "size": 130,
            "lfs": {
                "size": len(CONTENT),
                "sha256": hashlib.sha256(CONTENT).hexdigest(),
            },
        },
        {"rfilename": "onnx/best_int8.onnx", "size": 3},
    ],
    "sha": "abc123",
}
DETR = {
    "id": "somebody/detr",
    "tags": ["detr", "license:other"],
    "cardData": {"license": "other", "license_name": "my-own"},
    "config": {"model_type": "detr"},
    "siblings": [
        {"rfilename": "config.json", "size": 9},
        {"rfilename": "model.safetensors", "lfs": {"size": 99, "sha256": "x"}},
    ],
}


class FakeSite:
    """Answers with whatever was put at an address."""

    def __init__(self) -> None:
        # a status, and the content as bytes or as something that fits into JSON
        self.answers: dict[str, tuple[int, Any]] = {}
        # the address, the parameters and the login of each request
        self.requests: list[tuple[str, dict[str, str], str | None]] = []
        site = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                address = urlsplit(self.path)
                site.requests.append(
                    (
                        address.path,
                        dict(parse_qsl(address.query)),
                        self.headers["Authorization"],
                    )
                )
                status, content = site.answers.get(address.path, (404, {}))

                if callable(content):
                    content = content(dict(parse_qsl(address.query)))

                if not isinstance(content, bytes):
                    content = json.dumps(content).encode()

                self.send_response(status)
                self.send_header("Content-Length", str(len(content)))
                self.end_headers()
                self.wfile.write(content)

            def log_message(self, *_: Any) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.address = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, args=(0.01,)).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


class HubTest(unittest.TestCase):
    def setUp(self) -> None:
        self.site = FakeSite()
        self.addCleanup(self.site.close)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.target = Path(directory.name, "model")

        for module, name, value in (
            (huggingface, "SITE_URL", self.site.address),
            (kaggle, "API_URL", f"{self.site.address}/api/v1/models"),
            (roboflow, "API_URL", self.site.address),
        ):
            patcher = patch.object(module, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def answer(self, path: str, content: Any, status: int = 200) -> None:
        self.site.answers[path] = (status, content)

    def assert_problem(self, problem: Problem, function: Any, *args: Any) -> HubError:
        with self.assertRaises(HubError) as raised:
            function(*args)

        self.assertEqual(raised.exception.problem, problem, raised.exception)
        return raised.exception

    def download(self, hub: Hub, id: str, number: int = 0) -> list[tuple[int, Any]]:
        details = hub.describe(id)
        heard: list[tuple[int, Any]] = []
        hub.get_file(
            details,
            details.files[number],
            self.target,
            lambda done, total: heard.append((done, total)),
        )
        return heard


class TestHuggingFace(HubTest):
    def setUp(self) -> None:
        super().setUp()
        self.hub = open_hub(HubName.HUGGING_FACE, None)

    def test_searches(self) -> None:
        self.answer("/api/models", [FIRE, DETR, *[{"id": f"a/{i}"} for i in range(30)]])
        models, has_more = self.hub.search("fire", 0)
        self.assertEqual((len(models), has_more), (24, True))
        fire, detr = models[:2]
        self.assertEqual((fire.title, fire.author), ("fire-smoke", "somebody"))
        self.assertEqual((fire.license, fire.downloads, fire.likes), ("mit", 1200, 7))
        self.assertEqual(fire.formats, [Format.ONNX, Format.PYTORCH])
        self.assertEqual(detr.formats, [Format.TRANSFORMERS])
        self.assertEqual(detr.license, "my-own")
        # many don't say what they are, so it asks in several ways
        self.assertCountEqual(
            [
                (asked["search"], asked.get("pipeline_tag"), asked.get("filter"), login)
                for _, asked, login in self.site.requests
            ],
            [
                ("fire", "object-detection", None, None),
                ("fire", None, "ultralytics", None),
                ("fire", None, "onnx", None),
            ],
        )
        # the second page is what comes after those
        models, has_more = self.hub.search("fire", 1)
        self.assertEqual((len(models), has_more), (8, False))
        # it still knows them
        self.assertEqual(len(self.site.requests), 3)

    def test_last_of_the_training_is_better_than_nothing(self) -> None:
        for names, first in (
            (("last.pt",), "last.pt"),
            (("last.pt", "weights/best.pt"), "weights/best.pt"),
        ):
            files = [{"rfilename": name, "size": len(name)} for name in names]
            self.answer("/api/models/a/b", {"id": "a/b", "siblings": files})
            self.assertEqual(self.hub.describe("a/b").files[0].name, first)

    def test_puts_first_what_can_be_used(self) -> None:
        self.answer(
            "/api/models",
            [
                {"id": "a/popular", "downloads": 9000},
                {"id": "a/draws", "pipeline_tag": "image-segmentation"},
                {**FIRE, "pipeline_tag": None},
            ],
        )
        models, _ = self.hub.search("fire", 0)
        self.assertEqual(
            [model.id for model in models], ["somebody/fire-smoke", "a/popular"]
        )

    def test_describes(self) -> None:
        self.answer("/api/models/somebody/fire-smoke", FIRE)
        details = self.hub.describe("somebody/fire-smoke")
        # the best one first
        self.assertEqual(details.files[0].name, "onnx/best.onnx")
        self.assertEqual(details.files[0].size, len(CONTENT))
        self.assertIn("weights/best.pt", [file.name for file in details.files])

        for id in ("fire", "a/b/c", "../x", "a/..", "a/b?c"):
            self.assert_problem(Problem.MISSING, self.hub.describe, id)

        self.assertEqual(len(self.site.requests), 1)

    def test_downloads(self) -> None:
        self.answer("/api/models/somebody/fire-smoke", FIRE)
        path = "/somebody/fire-smoke/resolve/abc123/onnx/best.onnx"
        self.answer(path, CONTENT)
        heard = self.download(self.hub, "somebody/fire-smoke")
        self.assertEqual(heard[-1], (len(CONTENT), len(CONTENT)))
        self.assertEqual(self.target.read_bytes(), CONTENT)

        for content in (CONTENT[:-1], CONTENT[:-1] + b"x"):
            self.answer(path, content)
            self.assert_problem(
                Problem.DAMAGED, self.download, self.hub, "somebody/fire-smoke"
            )

    def test_finds_what_explains_a_model(self) -> None:
        names = ("config.json", "onnx/classes.txt", "onnx/preprocessor_config.json")
        siblings = [*FIRE["siblings"], *({"rfilename": name} for name in names)]
        self.answer("/api/models/somebody/fire-smoke", {**FIRE, "siblings": siblings})
        place = "/somebody/fire-smoke/resolve/abc123"
        self.answer(f"{place}/config.json", {"model_type": "x"})
        self.answer(f"{place}/onnx/classes.txt", b"fire\nsmoke\n")
        self.answer(f"{place}/onnx/preprocessor_config.json", b"nonsense")
        details = self.hub.describe("somebody/fire-smoke")
        companions = self.hub.get_companions(details, details.files[0])
        self.assertEqual(companions.config, {"model_type": "x"})
        self.assertIsNone(companions.preprocessor)
        self.assertEqual(companions.names, ["fire", "smoke"])
        # it only asks for what's there
        self.assertEqual(len(self.site.requests), 1 + len(names))

    def test_reads_lists_of_labels(self) -> None:
        for text, names in (
            ('["a", "b"]', ["a", "b"]),
            ('{"0": "a", "1": "b"}', ["a", "b"]),
            ('{"b": 1, "a": 0}', ["a", "b"]),
            ('{"b": 5, "a": 0}', None),
            ('{"x": "y"}', None),
            ("[1, 2]", None),
            ("oops", None),
        ):
            with self.subTest(text):
                self.assertEqual(read_names(text, "labels.json"), names)

    def test_logs_in(self) -> None:
        self.answer("/api/models", [])
        open_hub(HubName.HUGGING_FACE, " hf_x\n").search("", 0)
        self.assertEqual(self.site.requests[0][2], "Bearer hf_x")
        self.assert_problem(Problem.LOGIN, open_hub, HubName.HUGGING_FACE, "a\nb")

    def test_problems(self) -> None:
        for status, problem in (
            (401, Problem.LOGIN),
            (403, Problem.REFUSED),
            (404, Problem.MISSING),
            (429, Problem.BUSY),
            (500, Problem.OFFLINE),
        ):
            with self.subTest(status):
                self.answer("/api/models", {"error": "Not today"}, status)
                error = self.assert_problem(problem, self.hub.search, "", 0)
                message = "Not today" if status < 500 else "Error 500"
                self.assertEqual(error.message, message)

        for content in (b"<html>", {"no": "list"}):
            self.answer("/api/models", content)
            self.assert_problem(Problem.DAMAGED, self.hub.search, "", 0)

        with patch.object(base, "MAX_TEXT_SIZE", 10):
            self.answer("/api/models", [FIRE])
            self.assert_problem(Problem.TOO_LARGE, self.hub.search, "", 0)

        self.site.close()
        self.assert_problem(Problem.OFFLINE, self.hub.search, "", 0)


class TestKaggle(HubTest):
    PLACE = "/api/v1/models/someone/fire/onnx/default/2"
    MODEL = {
        "ref": "someone/fire",
        "title": "Fire",
        "author": "Someone",
        "voteCount": 3,
        "instances": [
            {
                "framework": "tensorFlow2",
                "downloadUrl": "https://x/api/v1/models/a/b/c/d/1/download",
            },
            {
                "framework": "onnx",
                "licenseName": "Apache 2.0",
                "downloadUrl": f"https://www.kaggle.com{PLACE}/download",
            },
        ],
    }

    def test_searches(self) -> None:
        unfit = {"ref": "a/b", "instances": [{"framework": "keras"}]}
        self.answer(
            "/api/v1/models/list",
            {"models": [self.MODEL, unfit], "nextPageToken": "next"},
        )
        hub = open_hub(HubName.KAGGLE, None)
        ((fire,), has_more) = hub.search("fire", 0)
        self.assertEqual((fire.id, fire.title), ("someone/fire", "Fire"))
        self.assertEqual((fire.formats, fire.license), ([Format.ONNX], "Apache 2.0"))
        self.assertTrue(has_more)
        self.assertEqual(self.site.requests[0][1]["search"], "fire detection")
        hub.search("fire", 1)
        self.assertEqual(self.site.requests[-1][1]["pageToken"], "next")

    def test_downloads(self) -> None:
        # the details have the address in parts, and nothing where it should be
        parts = {"framework": "onnx", "slug": "default", "versionNumber": 2}
        model = {**self.MODEL, "instances": [{**parts, "downloadUrl": ""}]}
        self.answer("/api/v1/models/someone/fire/get", model)
        first = {"files": [{"name": "notes.txt", "size": 1}], "nextPageToken": "next"}
        second = {"files": [{"name": "fire.onnx", "size": len(CONTENT)}]}
        self.answer(
            f"{self.PLACE}/files",
            lambda params: second if params.get("pageToken") else first,
        )
        self.answer(f"{self.PLACE}/download/fire.onnx", CONTENT)
        heard = self.download(open_hub(HubName.KAGGLE, None), "someone/fire")
        self.assertEqual(heard[-1], (len(CONTENT), len(CONTENT)))
        self.assertEqual(self.target.read_bytes(), CONTENT)

    def test_all_kinds_of_logins(self) -> None:
        self.answer("/api/v1/models/list", {"models": []})
        basic = f"Basic {base64.b64encode(b'me:key').decode()}"

        for login, sent in (
            ("me:key", basic),
            ('{"username": "me", "key": "key"}', basic),
            ("KGAT_x", "Bearer KGAT_x"),
        ):
            open_hub(HubName.KAGGLE, login).search("", 0)
            self.assertEqual(self.site.requests[-1][2], sent)

        self.assert_problem(Problem.LOGIN, open_hub(HubName.KAGGLE, "{}").search, "", 0)


class TestRoboflow(HubTest):
    def setUp(self) -> None:
        super().setUp()
        self.hub = open_hub(HubName.ROBOFLOW, "key")

    def test_needs_a_key(self) -> None:
        hub = open_hub(HubName.ROBOFLOW, None)
        self.assert_problem(Problem.LOGIN, hub.search, "fire", 0)
        self.assertEqual(self.site.requests, [])

    def test_searches(self) -> None:
        self.answer(
            "/universe/search",
            {
                "results": [
                    {
                        "name": "Fire",
                        "type": "object-detection",
                        "url": "https://universe.roboflow.com/lab/fire-x",
                        "images": 500,
                    },
                    {"type": "classification", "url": "https://x/lab/other"},
                    {"type": "object-detection", "url": "https://x/"},
                ]
            },
        )
        ((fire,), has_more) = self.hub.search("fire", 0)
        self.assertEqual((fire.id, fire.pictures, has_more), ("lab/fire-x", 500, False))
        self.assertEqual(self.site.requests[0][1]["api_key"], "key")

    def test_downloads(self) -> None:
        self.answer(
            "/lab/fire",
            {
                "project": {"name": "Fire", "classes": {"fire": 10, "smoke": 5}},
                "versions": [
                    {"id": "lab/fire/1", "model": {"id": "lab/fire/1"}},
                    {"id": "lab/fire/2", "model": {"id": "lab/fire/2"}},
                    {"id": "lab/fire/3"},
                ],
            },
        )
        details = self.hub.describe("lab/fire")
        self.assertEqual([file.name for file in details.files], ["2", "1"])
        self.assertEqual(details.labels, ["fire", "smoke"])
        address = f"{self.site.address}/signed"
        self.answer("/lab/fire/2/ptFile", {"weightsUrl": address})
        self.answer("/signed", CONTENT)
        # only safe addresses
        self.assert_problem(Problem.REFUSED, self.download, self.hub, "lab/fire")

        with patch.object(roboflow, "urlsplit") as split:
            split.return_value.scheme = "https"
            self.download(self.hub, "lab/fire")

        self.assertEqual(self.target.read_bytes(), CONTENT)
        # nobody else gets the key
        self.assertEqual(self.site.requests[-1], ("/signed", {}, None))

    def test_plan_without_downloads(self) -> None:
        self.answer(
            "/lab/fire",
            {"project": {}, "versions": [{"id": "lab/fire/1", "model": {"id": "x"}}]},
        )
        self.answer("/lab/fire/1/ptFile", {"error": {"message": "Upgrade"}}, 403)
        error = self.assert_problem(
            Problem.REFUSED, self.download, self.hub, "lab/fire"
        )
        self.assertEqual(error.message, "Upgrade")


if __name__ == "__main__":
    unittest.main()
