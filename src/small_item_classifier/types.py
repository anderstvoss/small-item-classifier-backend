"""Versioned, backend-independent classification result."""
from dataclasses import dataclass, field
from typing import Protocol
import numpy as np


@dataclass(frozen=True)
class Result:
    class_id: int
    label: str
    score: float  # backend-specific quality, NOT calibrated probability
    latency_ms: float = 0.0
    details: dict = field(default_factory=dict)

    @property
    def accepted(self) -> bool:
        return self.class_id > 0


class Classifier(Protocol):
    def classify(self, rgb: np.ndarray) -> Result: ...
