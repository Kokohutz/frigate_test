"""Publishes the program at Modal, removes it again, or asks what an account has cost.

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

from frigate.modal_gpu.budget import CORES, IDLE_TIME, MEMORY

FROM_THIS_VERSION = platform.python_version_tuple()[:2]

APP = "frigate-detection"
SERVER = "Detector"
KEY_NAME = "frigate"

HERE = Path(__file__).parent
FILES = (
    HERE / "program.py",
    HERE / "smooth.py",
    HERE.parent / "second_look" / "on_kaggle.py",
)

PACKAGES = (
    "onnxruntime-gpu[cuda,cudnn]==1.32.0",
    "numpy==2.2.6",
    "opencv-python-headless==4.11.0.86",
    # decodes and encodes videos
    "av==18.1.1",
)
MODEL = "https://huggingface.co/onnx-community/dfine_x_obj2coco-ONNX/resolve/main/onnx"
MODEL_FILES = ("model_fp16.onnx", "model.onnx")
START_TIMEOUT = 180


def make_app(modal: Any, gpu: str, region: str, models: list[str]) -> Any:
    """Describe the machine and what runs on it.

    Args:
        modal: Modal's package
        gpu: Which GPU it has
        region: Where requests arrive
        models: The files that are only here, for smooth videos
    """
    image = (
        modal.Image.debian_slim(python_version=".".join(FROM_THIS_VERSION))
        .apt_install("curl")
        .pip_install(*PACKAGES)
        .run_commands(
            *(
                f"curl -fsSL --retry 5 --create-dirs -o /models/{name} {MODEL}/{name}"
                for name in MODEL_FILES
            )
        )
        .env({"PYTHONPATH": "/program"})
    )

    for file in FILES:
        image = image.add_local_file(str(file), f"/program/{file.name}")

    for path in models:
        image = image.add_local_file(path, f"/models/{os.path.basename(path)}")

    app = modal.App(APP, include_source=False)

    class Detector:
        @modal.enter()  # type: ignore[untyped-decorator]
        def start(self) -> None:
            import program

            self.server = program.start()

        @modal.exit()  # type: ignore[untyped-decorator]
        def stop(self) -> None:
            self.server.shutdown()

    # The class can't be imported over there, so it's sent along, which needs the same
    # version of Python at both ends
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
    return app


def tell(**content: Any) -> None:
    """Let Frigate know what's going on."""
    print(json.dumps(content), file=sys.__stdout__, flush=True)


def publish(modal: Any, job: dict[str, Any]) -> dict[str, Any]:
    """Publish the program and make a key for it.

    Args:
        modal: Modal's package
        job: What Frigate wants, with the former key if there is one

    Returns:
        Where it is, and the key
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
    make_app(modal, job["gpu"], job["region"], job["models"]).deploy()
    tell(step="key")
    key = job.get("key")

    if key is None:
        token = workspace.proxy_tokens.create(name=KEY_NAME)
        key = {"id": token.token_id, "secret": token.token_secret}

    # should the next step fail, the key is still known and can be deleted
    tell(key=key)
    url = modal.Server.from_name(APP, SERVER).get_url()
    return {"url": url}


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
