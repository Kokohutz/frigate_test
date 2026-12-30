"""The sites that have models."""

from frigate.model_library.hubs.base import Hub, HubError, HubName, Problem
from frigate.model_library.hubs.huggingface import HuggingFace
from frigate.model_library.hubs.kaggle import KaggleModels
from frigate.model_library.hubs.roboflow import Roboflow

__all__ = ["Hub", "HubError", "HubName", "Problem", "open_hub"]


def open_hub(name: HubName, login: str | None) -> Hub:
    """Get ready to talk to a site.

    Args:
        name: Which one
        login: The token or key for it, if there is one
    """
    kinds: dict[HubName, type[Hub]] = {
        HubName.HUGGING_FACE: HuggingFace,
        HubName.KAGGLE: KaggleModels,
        HubName.ROBOFLOW: Roboflow,
    }
    return kinds[name](login)
