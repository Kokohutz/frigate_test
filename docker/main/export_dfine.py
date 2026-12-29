"""Turn the official weights of D-FINE into ONNX, one file per size of the model.

Only the parts of its source code that make up the model are loaded, so that nothing has
to be installed besides PyTorch and ONNX. The settings are those in configs/dfine of
the source code.

Usage: export_dfine.py <source code directory> <weights directory> <output directory>
"""

import os
import sys
import types
import warnings
from typing import Any

import torch
from torch import nn

# The models with the width and height of their inputs, see build_browser_models.py
EXPORTS = (
    ("m", (640, 384)),
    ("s", (640, 384)),
    ("n", (640, 384)),
    ("n", (512, 288)),
    # what it was trained with, to compare with
    ("m", (640, 640)),
)

WEIGHTS = {
    "n": "dfine_n_coco.pth",
    "s": "dfine_s_obj2coco.pth",
    "m": "dfine_m_obj2coco.pth",
}

SETTINGS: dict[str, dict[str, dict[str, Any]]] = {
    "n": {
        "backbone": {"name": "B0", "return_idx": [2, 3]},
        "encoder": {
            "in_channels": [512, 1024],
            "feat_strides": [16, 32],
            "hidden_dim": 128,
            "use_encoder_idx": [1],
            "dim_feedforward": 512,
            "expansion": 0.34,
            "depth_mult": 0.5,
        },
        "decoder": {
            "feat_channels": [128, 128],
            "feat_strides": [16, 32],
            "hidden_dim": 128,
            "dim_feedforward": 512,
            "num_levels": 2,
            "num_layers": 3,
            "num_points": [6, 6],
        },
    },
    "s": {
        "backbone": {"name": "B0", "return_idx": [1, 2, 3]},
        "encoder": {
            "in_channels": [256, 512, 1024],
            "depth_mult": 0.34,
            "expansion": 0.5,
        },
        "decoder": {"num_layers": 3},
    },
    "m": {
        "backbone": {"name": "B2", "return_idx": [1, 2, 3]},
        "encoder": {"in_channels": [384, 768, 1536], "depth_mult": 0.67},
        "decoder": {"num_layers": 4},
    },
}

# what the larger ones have in common
ENCODER = {
    "feat_strides": [8, 16, 32],
    "hidden_dim": 256,
    "use_encoder_idx": [2],
    "num_encoder_layers": 1,
    "nhead": 8,
    "dim_feedforward": 1024,
    "dropout": 0.0,
    "enc_act": "gelu",
    "act": "silu",
}
DECODER = {
    "feat_channels": [256, 256, 256],
    "feat_strides": [8, 16, 32],
    "hidden_dim": 256,
    "num_levels": 3,
    "num_queries": 300,
    "num_denoising": 100,
    "reg_max": 32,
    "reg_scale": 4,
    "layer_scale": 1,
    "num_points": [3, 6, 3],
    "eval_idx": -1,
}


def load_parts(source: str) -> tuple[Any, Any, Any, Any]:
    """Import the classes of the model without everything that's there for training."""

    def package(name: str) -> types.ModuleType:
        module = types.ModuleType(name)
        module.__path__ = [os.path.join(source, *name.split("."))]
        sys.modules[name] = module
        return module

    for name in ("src", "src.nn", "src.nn.backbone", "src.zoo", "src.zoo.dfine"):
        package(name)

    # only its configuration files need to find classes by their names
    package("src.core").register = lambda *_, **__: lambda part: part  # type: ignore[attr-defined]
    package("torchvision")
    package("torchvision.ops")
    # only for training, too
    package("torchvision.ops.boxes").box_area = None  # type: ignore[attr-defined]

    from src.nn.backbone.hgnetv2 import HGNetv2
    from src.zoo.dfine.dfine import DFINE
    from src.zoo.dfine.dfine_decoder import DFINETransformer
    from src.zoo.dfine.hybrid_encoder import HybridEncoder

    return DFINE, HGNetv2, HybridEncoder, DFINETransformer


class Exported(nn.Module):
    """Has the same input and outputs as other models of this kind."""

    def __init__(self, model: nn.Module) -> None:
        super().__init__()
        self.model = model

    def forward(self, pixel_values: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
        answer = self.model(pixel_values)
        return answer["pred_logits"], answer["pred_boxes"]


def main(source: str, weights: str, directory: str) -> None:
    make_model, make_backbone, make_encoder, make_decoder = load_parts(source)
    os.makedirs(directory, exist_ok=True)

    for name, (width, height) in EXPORTS:
        settings = SETTINGS[name]
        shape = [height, width]
        model = make_model(
            backbone=make_backbone(
                **settings["backbone"],
                use_lab=True,
                freeze_at=-1,
                freeze_norm=False,
                pretrained=False,
            ),
            encoder=make_encoder(
                **{**ENCODER, **settings["encoder"]}, eval_spatial_size=shape
            ),
            decoder=make_decoder(
                **{**DECODER, **settings["decoder"]}, eval_spatial_size=shape
            ),
        )
        checkpoint = torch.load(
            os.path.join(weights, WEIGHTS[name]), map_location="cpu", weights_only=True
        )
        state = (
            checkpoint["ema"]["module"] if "ema" in checkpoint else checkpoint["model"]
        )
        # these follow from the size of the input, and were saved for another one
        state = {
            key: value
            for key, value in state.items()
            if key not in ("decoder.anchors", "decoder.valid_mask")
        }
        missing, unexpected = model.load_state_dict(state, strict=False)
        assert set(missing) <= {"decoder.anchors", "decoder.valid_mask"}, missing
        assert not unexpected, unexpected

        path = os.path.join(directory, f"{name}_{width}x{height}.onnx")

        with torch.no_grad(), warnings.catch_warnings():
            # that nothing can change afterwards is the point
            warnings.simplefilter("ignore")
            torch.onnx.export(
                Exported(model.deploy()).eval(),
                (torch.rand(1, 3, height, width),),
                path,
                input_names=["pixel_values"],
                output_names=["logits", "pred_boxes"],
                opset_version=17,
                dynamo=False,
            )

        print(f"{path}: {os.path.getsize(path) / 1e6:.0f} MB")


if __name__ == "__main__":
    main(*sys.argv[1:4])
