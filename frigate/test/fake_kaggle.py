"""Kaggle's side of the protocol, as far as a second look at recordings needs it."""

import json
import re
import threading
from base64 import b64encode
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

USER = "somebody"
TOKEN = "KGAT_0123456789abcdef"
KEY = "0123456789abcdef"

LOGINS = {
    f"Bearer {TOKEN}",
    f"Basic {b64encode(f'{USER}:{KEY}'.encode()).decode()}",
}

HOUR = 3600

# what a script does: it gets all files and its own code, and returns what it has written
Script = Callable[[dict[str, bytes], str], bytes | None]


class Refusal(Exception):
    """Kaggle doesn't want to."""

    def __init__(self, status: int, message: str = "") -> None:
        super().__init__(message)
        self.status = status
        self.message = message


class FakeKaggle:
    """A server with one account."""

    def __init__(self, script: Script | None = None) -> None:
        self.script = script or (lambda files, code: b"{}")
        self.hours_used = 2.0
        self.renewed_at = datetime.now(UTC) + timedelta(days=6.5)
        self.blobs: dict[str, tuple[str, bytes]] = {}
        self.datasets: dict[str, dict[str, bytes]] = {}
        self.scripts: dict[str, dict[str, Any]] = {}
        # What Kaggle says the next times, before it works
        self.dataset_states: list[str | None] = [None, "BLOBS_RECEIVED", "READY"]
        self.script_states: list[str | None] = [None, "QUEUED", "RUNNING", "COMPLETE"]
        self.failure_message = ""
        self.printed = "2 looks at 1 packages in 3 seconds\n"
        # answers that come instead of the usual ones, for each method
        self.answers: dict[str, list[tuple[int, dict[str, Any], dict[str, str]]]] = {}
        # all calls in their order, with what was sent
        self.calls: list[tuple[str, dict[str, Any]]] = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(handler) -> None:
                self._answer(handler)

            def do_PUT(handler) -> None:
                self._keep_file(handler)

            def do_GET(handler) -> None:
                self._send_file(handler)

            def log_message(handler, *_: object) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.address = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def methods(self) -> list[str]:
        """Tell which methods were called, without those that ask again and again."""
        return [
            method
            for method, _ in self.calls
            if method not in ("GetDatasetStatus", "GetKernelSessionStatus")
        ]

    def _answer(self, handler: BaseHTTPRequestHandler) -> None:
        body = json.loads(handler.rfile.read(int(handler.headers["Content-Length"])))
        method = handler.path.rpartition("/")[2]
        self.calls.append((method, body))
        headers: dict[str, str] = {}

        if self.answers.get(method):
            status, answer, headers = self.answers[method].pop(0)
        else:
            try:
                if handler.headers.get("Authorization") not in LOGINS:
                    raise Refusal(401, "Unauthenticated")

                status, answer = 200, getattr(self, f"_{_to_snake(method)}")(body)
            except Refusal as e:
                status, answer = e.status, {"code": e.status, "message": e.message}

        _send(handler, status, json.dumps(answer).encode(), headers)

    def _keep_file(self, handler: BaseHTTPRequestHandler) -> None:
        # whoever keeps the files mustn't see the login
        assert "Authorization" not in handler.headers
        token = re.fullmatch(r"/storage/(.+)\?signature=secret", handler.path)
        assert token is not None
        name, _ = self.blobs[token[1]]
        content = handler.rfile.read(int(handler.headers["Content-Length"]))
        self.blobs[token[1]] = (name, content)
        _send(handler, 200, b"")

    def _send_file(self, handler: BaseHTTPRequestHandler) -> None:
        assert "Authorization" not in handler.headers
        script = handler.path.removeprefix("/output/").partition("?")[0]
        _send(handler, 200, self.scripts[script]["output"])

    # --- the methods

    def _introspect_token(self, body: dict[str, Any]) -> dict[str, Any]:
        return {"active": body["token"] == TOKEN, "username": USER}

    def _get_accelerator_quota_statistics(self, _: dict[str, Any]) -> dict[str, Any]:
        return {
            "gpuQuota": {
                "totalTimeAllowed": f"{30 * HOUR}s",
                "timeUsed": f"{self.hours_used * HOUR}s",
            },
            "quotaRefreshTime": self.renewed_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
        }

    def _start_blob_upload(self, body: dict[str, Any]) -> dict[str, Any]:
        assert body["type"] == "DATASET"
        token = f"blob-{len(self.blobs)}"
        self.blobs[token] = (body["name"], b"")
        return {
            "token": token,
            "createUrl": f"{self.address}/storage/{token}?signature=secret",
        }

    def _create_dataset(self, body: dict[str, Any]) -> dict[str, Any]:
        _check_names(body["slug"], body["title"])
        assert body["isPrivate"] is True
        name = f"{body['ownerSlug']}/{body['slug']}"
        self.datasets[name] = dict(self.blobs[file["token"]] for file in body["files"])
        return {"ref": f"/{name}", "status": "ok"}

    def _get_dataset_status(self, body: dict[str, Any]) -> dict[str, Any]:
        name = f"{body['ownerSlug']}/{body['datasetSlug']}"
        state = _next(self.dataset_states)

        if name not in self.datasets or state is None:
            raise Refusal(403, "Permission 'datasets.get' was denied")

        return {"status": state}

    def _delete_dataset(self, body: dict[str, Any]) -> dict[str, Any]:
        name = f"{body['ownerSlug']}/{body['datasetSlug']}"

        if self.datasets.pop(name, None) is None:
            raise Refusal(403, "Permission 'datasets.delete' was denied")

        return {}

    def _save_kernel(self, body: dict[str, Any]) -> dict[str, Any]:
        user, _, slug = body["slug"].partition("/")
        assert user == USER
        _check_names(slug, body["newTitle"])
        assert body["isPrivate"] is True
        assert body["enableGpu"] is True
        assert body["enableInternet"] is True
        assert (body["language"], body["kernelType"]) == ("python", "script")
        (dataset,) = body["datasetDataSources"]
        self.scripts[body["slug"]] = {
            "output": self.script(self.datasets[dataset], body["text"]),
            "seconds": body["sessionTimeoutSeconds"],
        }
        return {"ref": f"/code/{body['slug']}", "versionNumber": 1}

    def _get_kernel_session_status(self, body: dict[str, Any]) -> dict[str, Any]:
        state = _next(self.script_states)

        if f"{body['userName']}/{body['kernelSlug']}" not in self.scripts or not state:
            raise Refusal(403, "Permission 'kernels.get' was denied")

        return {"status": state, "failureMessage": self.failure_message}

    def _list_kernel_session_output(self, body: dict[str, Any]) -> dict[str, Any]:
        name = f"{body['userName']}/{body['kernelSlug']}"
        log = [
            {"stream_name": "stdout", "time": i, "data": line}
            for i, line in enumerate(self.printed.splitlines(keepends=True))
        ]

        if "pageToken" not in body:
            # the interesting file isn't on the first page
            return {
                "files": [{"fileName": "other", "url": "https://storage.invalid"}],
                "log": json.dumps(log),
                "nextPageToken": "page-2",
            }

        if self.scripts[name]["output"] is None:
            return {}

        url = f"{self.address}/output/{name}?signature=secret"
        return {"files": [{"fileName": "results.json", "url": url}]}

    def _delete_kernel(self, body: dict[str, Any]) -> dict[str, Any]:
        name = f"{body['userName']}/{body['kernelSlug']}"

        if self.scripts.pop(name, None) is None:
            raise Refusal(403, "Permission 'kernels.delete' was denied")

        return {}


def _next(states: list[str | None]) -> str | None:
    """Get what comes next, where the last one stays."""
    return states.pop(0) if len(states) > 1 else states[0]


def _to_snake(name: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()


def _check_names(slug: str, title: str) -> None:
    """Kaggle refuses a script with a name that doesn't come from its title."""
    assert 6 <= len(title) <= 50, title
    assert slug == re.sub(r"[^a-z0-9]+", "-", title.lower()), (slug, title)


def _send(
    handler: BaseHTTPRequestHandler,
    status: int,
    content: bytes,
    headers: dict[str, str] | None = None,
) -> None:
    handler.send_response(status)

    for name, value in (headers or {}).items():
        handler.send_header(name, value)

    handler.send_header("Content-Length", str(len(content)))
    handler.end_headers()
    handler.wfile.write(content)
