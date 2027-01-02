"""Export the model that finds license plates, for pictures of a single vehicle.

It's license-plate-detector-small (https://huggingface.co/tinylens/license-plate-detector-small,
Apache License 2.0), a D-FINE nano. Its author publishes it for pictures of 640 x 640. A
vehicle that somebody has already found takes up much less, and smaller pictures take a
third of the time.

Usage: export_plate_finder.py <folder with config.json and model.safetensors> <output.onnx>
"""

import sys
import warnings

import numpy as np
import onnxruntime
import torch
from transformers import DFineForObjectDetection

SIDE = 384
MAX_DIFFERENCE = 0.001


class Finder(torch.nn.Module):
    """Gives 300 places, and how likely each of them is a plate."""

    def __init__(self, model: torch.nn.Module) -> None:
        super().__init__()
        self.model = model

    def forward(self, pixel_values: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
        found = self.model(pixel_values=pixel_values)
        return found.logits.sigmoid(), found.pred_boxes


def main(source: str, output: str) -> None:
    finder = Finder(
        DFineForObjectDetection.from_pretrained(source, use_safetensors=True)
    ).eval()
    picture = torch.rand(1, 3, SIDE, SIDE, generator=torch.Generator().manual_seed(1))

    with torch.no_grad(), warnings.catch_warnings():
        # that nothing can change afterwards is the point
        warnings.simplefilter("ignore")
        expected = finder(picture)
        torch.onnx.export(
            finder,
            (picture,),
            output,
            input_names=["pixel_values"],
            output_names=["scores", "boxes"],
            opset_version=17,
            dynamo=False,
        )

    session = onnxruntime.InferenceSession(output, providers=["CPUExecutionProvider"])
    answers = session.run(None, {"pixel_values": picture.numpy()})

    for name, answer, original in zip(("scores", "boxes"), answers, expected):
        difference = float(np.abs(answer - original.numpy()).max())
        print(f"{name}: off by {difference:.6f}")

        if difference > MAX_DIFFERENCE:
            raise ValueError(f"The exported model gives other {name}")


if __name__ == "__main__":
    main(*sys.argv[1:3])
