"""Stands in for Modal: its front door with the programs behind it, and its package."""

import json
import sys
import threading
import time
from collections.abc import Callable
from typing import Any
from unittest.mock import Mock, patch

import numpy as np

from frigate.modal_gpu import answering, sessions, smooth
from frigate.model_library import decode
from frigate.second_look import on_kaggle
from frigate.sounds import aac

with patch.dict(
    sys.modules,
    {
        "aac": aac,
        "answering": answering,
        "decode": decode,
        "on_kaggle": on_kaggle,
        "sessions": sessions,
    },
):
    from frigate.modal_gpu import library, people, sounds

with patch.dict(
    sys.modules, {"on_kaggle": on_kaggle, "people": people, "sessions": sessions}
):
    from frigate.modal_gpu import pictures, plates

with patch.dict(
    sys.modules, {"on_kaggle": on_kaggle, "people": people, "pictures": pictures}
):
    from frigate.modal_gpu import parcels


class Blender(smooth.Smoother):
    """Mixes pictures, which needs no model."""

    def __init__(self) -> None:
        self.shares: list[float] = []

    def draw(
        self, first: smooth.Picture, second: smooth.Picture, share: float
    ) -> smooth.Planes:
        self.shares.append(share)
        y, c = (
            (a * (1 - share) + b * share).astype(np.uint8)
            for a, b in zip(first.planes, second.planes)
        )
        return y, c


# they are uploaded next to the program
with patch.dict(
    sys.modules,
    {
        "answering": answering,
        "on_kaggle": on_kaggle,
        "smooth": smooth,
        "library": library,
        "people": people,
        "plates": plates,
        "parcels": parcels,
        "pictures": pictures,
    },
):
    from frigate.modal_gpu import program

KEY = {"id": "wk-made-up", "secret": "ws-made-up"}

# the package for Python, which notes what it's asked to do in a file
PACKAGE = """
import contextlib, json, os, shutil, sys, time
from decimal import Decimal

def note(*what):
    with open(os.environ["FAKE_MODAL_NOTES"], "a") as file:
        file.write(json.dumps(what) + "\\n")

class exception:
    class NotFoundError(Exception): pass

class AuthError(Exception): pass

class Image:
    def debian_slim(python_version):
        note("python", python_version)
        return Image()
    def __getattr__(self, name):
        def call(*args, **options):
            note(name, args, options)
            return self
        return call

def enter(): return lambda f: f
def exit(): return lambda f: f

class App:
    def __init__(self, name, **options):
        self.name = name
    def server(self, image, **options):
        note("server", options)
        return lambda c: c
    def deploy(self):
        note("deploy", self.name)
        if os.environ.get("FAKE_MODAL_PROBLEM"):
            raise RuntimeError(os.environ["FAKE_MODAL_PROBLEM"])
    @contextlib.contextmanager
    def run(self):
        note("run", self.name)
        yield
        note("end", self.name)
    def lookup(name):
        note("lookup", name)
        if os.environ.get("FAKE_MODAL_EMPTY"):
            raise exception.NotFoundError()
        return App(name)
    def stop(self):
        note("stop", self.name)

class Files:
    def copy_from_local(self, source, target):
        note("upload", target)
    def copy_to_local(self, source, target):
        note("download", source)
        with open(target, "w") as file:
            file.write(os.environ.get("FAKE_MODAL_CONVERSION") or "a model")

class Sandbox:
    filesystem = Files()
    def create(**options):
        assert options["block_network"] and "secrets" not in options
        note("sandbox", options["cpu"], options["memory"], options["timeout"])
        return Sandbox()
    def exec(self, *command):
        note("exec", command)
        time.sleep(float(os.environ.get("FAKE_MODAL_DELAY", 0)))
        return self
    def wait(self):
        return int("FAKE_MODAL_CONVERSION" in os.environ)
    def terminate(self):
        note("terminate")

class Token:
    token_id = "wk-made-up"
    token_secret = "ws-made-up"

class Tokens:
    def create(self, name):
        note("create", name)
        return Token
    def delete(self, id):
        note("delete", id)

class Billing:
    def summary(self):
        note("summary")
        # what each account has cost, before and after the credit
        costs = json.loads(os.environ["FAKE_MODAL_COSTS"])[os.environ["MODAL_TOKEN_ID"]]
        class Summary:
            metered_cost, billed_cost = map(Decimal, costs)
        return Summary

class Workspace:
    # others have other names
    name = {"ak-made-up": "somebody"}.get(
        os.environ.get("MODAL_TOKEN_ID"), os.environ.get("MODAL_TOKEN_ID")
    )
    proxy_tokens = Tokens()
    billing = Billing()
    def from_context():
        print("this must not get in the way")
        return Workspace()
    def hydrate(self):
        if os.environ["MODAL_TOKEN_SECRET"] == "wrong":
            raise AuthError("Token validation failed")
        assert not os.path.exists(os.environ["MODAL_CONFIG_PATH"])

class Server:
    def __init__(self, name):
        self.name = name
    def from_name(app, name):
        note("from_name", app, name)
        return Server(name)
    def get_url(self):
        kind = {"Detector": "", "Listener": "_SOUNDS"}[self.name]
        return os.environ[f"FAKE_MODAL{kind}_URL"] + "/"
"""


class Door:
    """A machine that has to wake up first, and falls asleep again."""

    def __init__(self, handler: type[answering.Handler]) -> None:
        """Open the door.

        Args:
            handler: What answers the requests that get through
        """
        # how often it isn't ready yet before it's awake
        self.start_after = 2
        self.is_awake = False
        self.starting = 0
        # what it answers next instead of the usual, as status codes
        self.failures: list[int] = []
        # whether it closes connections without telling
        self.is_rude = False
        # the paths of all requests
        self.requests: list[str] = []
        door = self

        class Handler(handler):  # type: ignore[misc, valid-type]
            def do_GET(self) -> None:
                if door.may_pass(self):
                    super().do_GET()

            def do_POST(self) -> None:
                if door.may_pass(self):
                    super().do_POST()

                if door.is_rude:
                    self.close_connection = True

        self.server = answering.Server(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, args=(0.01,)).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def may_pass(self, request: Any) -> bool:
        """Do what Modal does before the program gets a request."""
        self.requests.append(request.path)
        status = 0

        if (request.headers["modal-key"], request.headers["modal-secret"]) != (
            KEY["id"],
            KEY["secret"],
        ):
            status = 401
        elif self.failures:
            status = self.failures.pop(0)
        elif not self.is_awake:
            self.starting += 1
            self.is_awake = self.starting > self.start_after
            status = 0 if self.is_awake else 503

        if status:
            # what's left of it would be taken for the next request
            request.rfile.read(int(request.headers["content-length"] or 0))
            request.answer(status, {})

        return not status

    def fall_asleep(self) -> None:
        self.is_awake = False
        self.starting = 0


class FakeModal(Door):
    """The one with the GPU."""

    def __init__(self) -> None:
        self.delay = 0.0
        # what it finds in a picture, and in each look at the pictures of a recording
        self.objects: list[list[float]] = []
        self.find: Callable[[int], list[list[float]]] | None = lambda i: []
        # the headers of the packages
        self.headers: list[dict[str, Any]] = []
        # what people look like in all pictures, for the header of their package
        self.describe: Callable[[dict[str, Any]], dict[str, Any]] = lambda header: {}
        self.people: list[dict[str, Any]] = []
        # the same for the license plate of a vehicle
        self.read: Callable[[dict[str, Any]], dict[str, Any] | None] = lambda header: {
            "looks": [],
            "picture": None,
        }
        self.plates: list[dict[str, Any]] = []
        # which places have changed since somebody was there
        self.compare: Callable[[dict[str, Any]], list[Any] | None] = lambda header: []
        self.visits: list[dict[str, Any]] = []
        # called with the header of each package of saved pictures
        self.describe_pictures: Callable[[dict[str, Any]], list[str | None]] = (
            lambda header: [None] * len(header["pictures"])
        )
        self.albums: list[dict[str, Any]] = []

        # what models from the library find, or None if they are still being loaded
        self.shelf = Mock()
        self.shelf.look.return_value = []

        self.workshop = smooth.Workshop("", "CPUExecutionProvider")
        self.workshop.smoother = Blender()

        self.patchers = [
            patch.object(program, "look_at_picture", self.look_at_picture),
            patch.object(program, "look_at_package", self.look_at_package),
            patch.object(people, "look_at_somebody", self.look_at_somebody),
            patch.object(plates, "look_at_vehicle", self.look_at_vehicle),
            patch.object(parcels, "look_at_visit", self.look_at_visit),
            patch.object(pictures, "look_at_pictures", self.look_at_pictures),
        ]

        for patcher in self.patchers:
            patcher.start()

        super().__init__(
            program.make_handler(
                self, "NVIDIA T4", self.workshop, self.shelf, self, self, self
            )
        )

    def close(self) -> None:
        super().close()

        for patcher in self.patchers:
            patcher.stop()

    def look_at_picture(self, _: Any, body: bytes, min_score: float) -> list[Any]:
        assert body[:2] == b"\xff\xd8"
        time.sleep(self.delay)
        return [found for found in self.objects if found[1] >= min_score]

    def look_at_package(self, _: Any, body: bytes) -> list[Any]:
        header = on_kaggle.read_header(body)[0]
        self.headers.append(header)
        time.sleep(self.delay)
        return [
            self.find and [self.find(i) for _ in picture["looks"]]
            for i, picture in enumerate(header["pictures"])
        ]

    def look_at_somebody(self, _: Any, __: Any, body: bytes, label: int) -> list[Any]:
        assert label == 0
        header = on_kaggle.read_header(body)[0]
        self.people.append(header)
        time.sleep(self.delay)
        return [self.describe(header) for _ in header["pictures"]]

    def look_at_vehicle(self, _: Any, __: Any, body: bytes, labels: list[int]) -> Any:
        assert labels == [1]
        header = on_kaggle.read_header(body)[0]
        self.plates.append(header)
        time.sleep(self.delay)
        return self.read(header)

    def look_at_visit(self, _: Any, body: bytes) -> Any:
        header = on_kaggle.read_header(body)[0]
        self.visits.append(header)
        time.sleep(self.delay)
        return self.compare(header)

    def look_at_pictures(self, _: Any, body: bytes) -> Any:
        header = on_kaggle.read_header(body)[0]
        self.albums.append(header)
        time.sleep(self.delay)
        return self.describe_pictures(header)


class FakeListener(Door):
    """The small one. It really decodes what it gets."""

    def __init__(self) -> None:
        # How likely it hears each class, by its number, in everything that isn't quiet
        self.likelihoods: dict[int, float] = {}
        # called with each package
        self.look: Callable[[bytes], None] = lambda package: None
        handler = sounds.make_handler(lambda pieces: self.listen(pieces), 16000)
        door = self

        class Handler(handler):  # type: ignore[misc, valid-type]
            def respond(
                self, path: str, query: dict[str, list[str]], body: bytes
            ) -> answering.Answer:
                door.look(body)
                answer: answering.Answer = super().respond(path, query, body)
                return answer

        super().__init__(Handler)

    def listen(self, pieces: np.ndarray) -> np.ndarray:
        answers = np.zeros((len(pieces), 527), np.float32)
        is_loud = np.abs(pieces).max(axis=1) > 0.05

        for number, likelihood in self.likelihoods.items():
            answers[is_loud, number] = likelihood

        return answers


def read_notes(path: str) -> list[list[Any]]:
    """Read what the package was asked to do."""
    with open(path) as file:
        return [json.loads(line) for line in file]
