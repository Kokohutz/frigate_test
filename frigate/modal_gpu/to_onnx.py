"""Turns a model that was made with PyTorch into one that browsers can run.

This runs in a sandbox at Modal, without a connection to anything. Loading such a file
means to run whatever is in it, which nobody should do at home.

It gets a directory with the file, and one for the results: model.onnx, or problem.txt
with the reason why there's none.
"""

import json
import os
import sys
from pathlib import Path
from typing import Any

OPSET = 17
# a program that wasn't made for the usual ones
UNKNOWN = "unknown"


def convert_checkpoint(path: Path, target: Path) -> None:
    """Convert a file that was made with Ultralytics.

    Args:
        path: The file
        target: Where to put the result
    """
    # it must not try to download anything
    os.environ.update(YOLO_OFFLINE="true", YOLO_AUTOINSTALL="false")

    from ultralytics import RTDETR, YOLO

    model = YOLO(str(path))

    if model.task == "detect" and "RTDETR" in type(model.model).__name__:
        model = RTDETR(str(path))

    # what it has learned with, which has to be a multiple of 32
    size = (getattr(model.model, "args", None) or {}).get("imgsz", 640)
    side = size if isinstance(size, int) else max(size)
    side = min(1280, max(320, round(side / 32) * 32))
    result = model.export(
        format="onnx",
        imgsz=side,
        opset=OPSET,
        simplify=True,
        dynamic=False,
        half=False,
        nms=False,
        device="cpu",
    )
    Path(result).rename(target)


def convert_repository(directory: Path, target: Path, side: int) -> None:
    """Convert a model that Transformers knows.

    Args:
        directory: Where its files are
        target: Where to put the result
        side: The width and height of the pictures that it should get
    """
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")

    import torch
    from transformers import AutoConfig, AutoModelForObjectDetection

    config = AutoConfig.from_pretrained(directory)

    # some would want to download a part of themselves that's in the file anyway
    if hasattr(config, "use_pretrained_backbone"):
        config.use_pretrained_backbone = False

    model = AutoModelForObjectDetection.from_pretrained(
        directory, config=config, attn_implementation="eager"
    ).eval()

    class Wrapped(torch.nn.Module):  # type: ignore[misc]
        def __init__(self) -> None:
            super().__init__()
            self.model = model

        def forward(self, pixel_values: Any) -> tuple[Any, Any]:
            result = self.model(pixel_values=pixel_values)
            return result.logits, result.pred_boxes

    with torch.no_grad():
        torch.onnx.export(
            Wrapped(),
            (torch.rand(1, 3, side, side),),
            str(target),
            input_names=["pixel_values"],
            output_names=["logits", "pred_boxes"],
            opset_version=OPSET,
            dynamo=False,
        )


def main(source: Path, results: Path) -> int:
    """Convert what's there.

    Args:
        source: The directory with the files
        results: The directory for the results

    Returns:
        0 if there's a model now
    """
    results.mkdir(parents=True, exist_ok=True)
    job = json.loads((source / "job.json").read_text())
    target = results / "model.onnx"

    try:
        if job["format"] == "transformers":
            convert_repository(source, target, job["side"])
        else:
            convert_checkpoint(source / "model.pt", target)
    except Exception as e:
        target.unlink(missing_ok=True)
        (results / "problem.txt").write_text(f"{type(e).__name__}: {e}"[:500])
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]), Path(sys.argv[2])))
