"""Publishes the program at Modal, removes it again, or asks what an account has cost.

It can also let Modal convert a model.

This runs as a process of its own, since Modal's package takes a lot of memory that's only
needed for a minute. It reads what to do as JSON from its input, and writes one JSON
object per line: which step it's at, and in the end what came out of it. That contains
secrets, so it goes to a pipe and nowhere else.
"""

import json
import os
import platform
import sys
import tempfile
from contextlib import redirect_stdout
from pathlib import Path
from typing import Any

from frigate.modal_gpu.budget import (
    CORES,
    IDLE_TIME,
    LISTENER_CORES,
    LISTENER_IDLE_TIME,
    LISTENER_MEMORY,
    MEMORY,
)

# The classes can't be imported over there, so they are sent along, which needs the same
# version at both ends
PYTHON = ".".join(platform.python_version_tuple()[:2])
# where the files of the programs are
ENVIRONMENT = {"PYTHONPATH": "/program"}
# if any of this changes, it has to be published again
SIZES = (
    (CORES, MEMORY, IDLE_TIME),
    (LISTENER_CORES, LISTENER_MEMORY, LISTENER_IDLE_TIME),
)

APP = "frigate-detection"
SERVER = "Detector"
LISTENER = "Listener"
KEY_NAME = "frigate"

HERE = Path(__file__).parent
FILES = (
    HERE / "program.py",
    HERE / "answering.py",
    HERE / "smooth.py",
    HERE / "library.py",
    HERE / "people.py",
    HERE / "plates.py",
    HERE / "parcels.py",
    HERE / "pictures.py",
    HERE / "sessions.py",
    HERE.parent / "second_look" / "on_kaggle.py",
    HERE.parent / "model_library" / "decode.py",
)
LISTENER_FILES = (
    HERE / "sounds.py",
    HERE / "answering.py",
    HERE.parent / "sounds" / "aac.py",
)

PACKAGES = (
    "onnxruntime-gpu[cuda,cudnn]==1.32.0",
    "numpy==2.2.6",
    "opencv-python-headless==4.11.0.86",
    # decodes and encodes videos
    "av==18.1.1",
)
LISTENER_PACKAGES = ("onnxruntime==1.32.0", "numpy==2.2.6", "av==18.1.1")
MODEL = "https://huggingface.co/onnx-community/dfine_x_obj2coco-ONNX/resolve/main/onnx"
MODEL_FILES = ("model_fp16.onnx", "model.onnx")
START_TIMEOUT = 180

CONVERTER_APP = "frigate-converter"
CONVERTER = HERE / "to_onnx.py"
CONVERTER_PYTHON = "3.12"
# these two belong together, and without support for GPUs they are much smaller
CONVERTER_TORCH = ("torch==2.8.0", "torchvision==0.23.0")
CONVERTER_TORCH_INDEX = "https://download.pytorch.org/whl/cpu"
CONVERTER_PACKAGES = (
    "ultralytics==8.4.265",
    "transformers[torch]==5.27.1",
    "onnx==1.20.0",
    "onnxslim==0.1.101",
    "onnxruntime==1.32.0",
)
# never more than what is counted, see CONVERT_COSTS
CONVERTER_CORES = 2
CONVERTER_MEMORY = 8192
CONVERTER_TIMEOUT = 10 * 60


def make_app(
    modal: Any,
    gpu: str,
    region: str,
    models: list[str],
    library: list[dict[str, str]],
    sounds: list[str],
) -> Any:
    """Describe the machines and what runs on them.

    Args:
        modal: Modal's package
        gpu: Which GPU the large one has
        region: Where requests arrive
        models: The files that are only here, for smooth videos, people, plates and packages
        library: The files of models from the library, and their names over there
        sounds: The files of the model that recognizes sounds. Without them, there's no
            machine that listens
    """
    app = modal.App(APP, include_source=False)
    _add_detector(modal, app, gpu, region, models, library)

    if sounds:
        _add_listener(modal, app, region, sounds)

    return app


def _add_detector(
    modal: Any,
    app: Any,
    gpu: str,
    region: str,
    models: list[str],
    library: list[dict[str, str]],
) -> None:
    image = (
        modal.Image.debian_slim(python_version=PYTHON)
        .apt_install("curl")
        .pip_install(*PACKAGES)
        .run_commands(
            *(
                f"curl -fsSL --retry 5 --create-dirs -o /models/{name} {MODEL}/{name}"
                for name in MODEL_FILES
            )
        )
        .env(ENVIRONMENT)
    )

    for path in FILES:
        image = image.add_local_file(str(path), f"/program/{path.name}")

    for model in models:
        image = image.add_local_file(model, f"/models/{os.path.basename(model)}")

    for file in library:
        image = image.add_local_file(file["path"], f"/models/library/{file['name']}")

    class Detector:
        @modal.enter()  # type: ignore[untyped-decorator]
        def start(self) -> None:
            import program

            self.server = program.start()

        @modal.exit()  # type: ignore[untyped-decorator]
        def stop(self) -> None:
            self.server.shutdown()

    app.server(
        image=image,
        gpu=gpu,
        # never more than what is counted
        cpu=(CORES, CORES),
        memory=(int(MEMORY * 1024), int(MEMORY * 1024)),
        min_containers=0,
        max_containers=1,
        scaledown_window=IDLE_TIME,
        startup_timeout=START_TIMEOUT,
        port=8000,
        routing_region=region,
        restrict_modal_access=True,
        serialized=True,
        name=SERVER,
    )(Detector)


def _add_listener(modal: Any, app: Any, region: str, models: list[str]) -> None:
    image = (
        modal.Image.debian_slim(python_version=PYTHON)
        .pip_install(*LISTENER_PACKAGES)
        .env(ENVIRONMENT)
    )

    for path in LISTENER_FILES:
        image = image.add_local_file(str(path), f"/program/{path.name}")

    for model in models:
        image = image.add_local_file(model, f"/models/{os.path.basename(model)}")

    class Listener:
        @modal.enter()  # type: ignore[untyped-decorator]
        def start(self) -> None:
            import sounds

            self.server = sounds.start()

        @modal.exit()  # type: ignore[untyped-decorator]
        def stop(self) -> None:
            self.server.shutdown()

    app.server(
        image=image,
        # never more than what is counted
        cpu=(LISTENER_CORES, LISTENER_CORES),
        memory=(int(LISTENER_MEMORY * 1024), int(LISTENER_MEMORY * 1024)),
        min_containers=0,
        max_containers=1,
        scaledown_window=LISTENER_IDLE_TIME,
        startup_timeout=START_TIMEOUT,
        port=8000,
        routing_region=region,
        restrict_modal_access=True,
        serialized=True,
        name=LISTENER,
    )(Listener)


def tell(**content: Any) -> None:
    """Let Frigate know what's going on."""
    print(json.dumps(content), file=sys.__stdout__, flush=True)


def publish(modal: Any, job: dict[str, Any]) -> dict[str, Any]:
    """Publish the program and make a key for it.

    Args:
        modal: Modal's package
        job: What Frigate wants, with the former key if there is one

    Returns:
        Where both machines are, and the key for them
    """
    tell(step="sign_in")
    workspace = modal.Workspace.from_context()
    workspace.hydrate()
    # tells which account it is, whatever it's called here
    tell(workspace=workspace.name)

    try:
        tell(balance=ask_balance(modal, job))
    except Exception:
        # it works without, since Frigate counts as well
        pass

    if job.get("is_moved"):
        # it can't get another region later on
        _stop(modal)

    tell(step="publish")
    make_app(
        modal,
        job["gpu"],
        job["region"],
        job["models"],
        job["library"],
        job["sounds"],
    ).deploy()
    tell(step="key")
    key = job.get("key")

    if key is None:
        token = workspace.proxy_tokens.create(name=KEY_NAME)
        key = {"id": token.token_id, "secret": token.token_secret}

    # should the next step fail, the key is still known and can be deleted
    tell(key=key)
    return {
        "url": modal.Server.from_name(APP, SERVER).get_url(),
        "sounds_url": (
            modal.Server.from_name(APP, LISTENER).get_url() if job["sounds"] else ""
        ),
    }


def _stop(modal: Any) -> None:
    try:
        modal.App.lookup(APP).stop()
    except modal.exception.NotFoundError:
        pass


def remove(modal: Any, job: dict[str, Any]) -> dict[str, Any]:
    """Remove the program and its key, as far as they still exist."""
    tell(step="remove")
    _stop(modal)

    if key := job.get("key"):
        try:
            modal.Workspace.from_context().proxy_tokens.delete(key["id"])
        except modal.exception.NotFoundError:
            pass

    return {}


def ask_balance(modal: Any, job: dict[str, Any]) -> dict[str, Any]:
    """Ask what everything in the account has cost since the first of the month."""
    summary = modal.Workspace.from_context().billing.summary()
    return {
        "dollars": float(summary.metered_cost),
        "billed": float(summary.billed_cost),
    }


def convert(modal: Any, job: dict[str, Any]) -> dict[str, Any]:
    """Convert a model from the library, see to_onnx.py.

    Loading such a file means to run what's in it. So this happens in a sandbox that is
    made for that, without a connection to anything, and without any secrets.
    """
    image = (
        modal.Image.debian_slim(python_version=CONVERTER_PYTHON)
        .apt_install("libgl1", "libglib2.0-0")
        .pip_install(*CONVERTER_TORCH, index_url=CONVERTER_TORCH_INDEX)
        .pip_install(*CONVERTER_PACKAGES)
        .add_local_file(str(CONVERTER), "/program/to_onnx.py")
    )
    app = modal.App(CONVERTER_APP, include_source=False)

    # it's gone afterwards, whatever happens
    with app.run():
        sandbox = modal.Sandbox.create(
            app=app,
            image=image,
            cpu=(CONVERTER_CORES, CONVERTER_CORES),
            memory=(CONVERTER_MEMORY, CONVERTER_MEMORY),
            timeout=CONVERTER_TIMEOUT,
            block_network=True,
        )

        try:
            for file in Path(job["source"]).iterdir():
                sandbox.filesystem.copy_from_local(str(file), f"/source/{file.name}")

            tell(step="convert")
            process = sandbox.exec(
                "python", "/program/to_onnx.py", "/source", "/results"
            )
            has_failed = process.wait() != 0
            name = "problem.txt" if has_failed else "model.onnx"
            sandbox.filesystem.copy_to_local(
                f"/results/{name}", os.path.join(job["results"], name)
            )
        finally:
            sandbox.terminate()

    return {}


def main() -> None:
    """Do what the input says."""
    job = json.loads(sys.stdin.read())
    os.environ["MODAL_TOKEN_ID"] = job["token_id"]
    os.environ["MODAL_TOKEN_SECRET"] = job["token_secret"]

    with tempfile.TemporaryDirectory() as directory, redirect_stdout(sys.stderr):
        # somebody may have a config for other things
        os.environ["MODAL_CONFIG_PATH"] = os.path.join(directory, "modal.toml")

        try:
            import modal

            action = {
                "publish": publish,
                "remove": remove,
                "balance": ask_balance,
                "convert": convert,
            }[job["action"]]
            result = action(modal, job)
        except Exception as e:
            auth = type(e).__name__ == "AuthError"
            tell(
                problem="login" if auth else "failed",
                message=str(e).strip()[:500] or type(e).__name__,
            )
            sys.exit(1)

        tell(done=result)


if __name__ == "__main__":
    main()
