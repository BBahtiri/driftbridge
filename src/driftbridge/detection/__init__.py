"""R3: Live-vs-historical stream monitoring and cross-signal drift vs. physical-fault discrimination."""

from driftbridge.detection.discriminator import CrossSignalDriftDetector, DetectionResult
from driftbridge.detection.stream_monitor import MappingStreamBuffer, check_deterministic_metadata

__all__ = [
    "CrossSignalDriftDetector",
    "DetectionResult",
    "MappingStreamBuffer",
    "check_deterministic_metadata",
]
