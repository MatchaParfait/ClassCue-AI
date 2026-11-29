"""Report ASR setup and preparation failures.

定义转写准备和执行入口使用的错误。
"""


class ASRSetupError(RuntimeError):
    """Setup/inference errors must not be retried as media decoding errors."""


class ASRPreparationRequired(ASRSetupError):
    """The selected model or its runtime still needs local preparation."""


class ASRCudaUnavailable(ASRSetupError):
    """The isolated runtime failed a real CUDA operation."""
