import logging
from typing import ClassVar, Literal

import numpy as np
from pydantic import ConfigDict, Field

from frigate.detectors.detection_api import DetectionApi
from frigate.detectors.detector_config import BaseDetectorConfig
from frigate.detectors.elastic import ELASTIC_CPU_MODEL_PATH, ElasticSSD
from frigate.log import suppress_stderr_during

from ..detector_utils import TFLiteDetectionModel

try:
    from tflite_runtime.interpreter import Interpreter
except ModuleNotFoundError:
    from ai_edge_litert.interpreter import Interpreter


logger = logging.getLogger(__name__)

DETECTOR_KEY = "cpu"


class CpuDetectorConfig(BaseDetectorConfig):
    """CPU TFLite detector that runs TensorFlow Lite models on the host CPU without hardware acceleration. Best used with the default model, which the CPU saver makes light enough for small systems."""

    model_config = ConfigDict(
        title="CPU",
    )

    device_spec_field: ClassVar[str] = "num_threads"
    device_spec_type: ClassVar[type] = int

    type: Literal[DETECTOR_KEY]
    num_threads: int = Field(
        default=3,
        title="Number of detection threads",
        description="The number of threads used for CPU-based inference.",
    )


class CpuTfl(DetectionApi):
    type_key = DETECTOR_KEY
    supported_models = TFLiteDetectionModel.supported_models

    def __init__(self, detector_config: CpuDetectorConfig):
        self.detector_config = detector_config
        self.elastic_model: ElasticSSD | None = None

        # Suppress TFLite delegate creation messages that bypass Python logging
        with suppress_stderr_during("tflite_interpreter_init"):
            interpreter = Interpreter(
                model_path=detector_config.model.path,
                num_threads=detector_config.num_threads or 3,
            )

        self.tflite_model = TFLiteDetectionModel(
            interpreter, detector_config.model, DETECTOR_KEY
        )

    def detect_raw(self, tensor_input):
        return self.tflite_model.detect_raw(tensor_input)

    def detect_elastic(self, tensor_input: np.ndarray) -> np.ndarray:
        # loaded on first use, since the CPU saver can be turned on at any time
        if self.elastic_model is None:
            config = self.detector_config
            # small images are done before more threads would have helped
            threads = (
                config.num_threads if "num_threads" in config.model_fields_set else 1
            )

            with suppress_stderr_during("tflite_interpreter_init"):
                self.elastic_model = ElasticSSD(
                    Interpreter(
                        model_path=ELASTIC_CPU_MODEL_PATH, num_threads=threads or 1
                    )
                )

        return self.elastic_model.detect_raw(tensor_input)
