"""Frame data model and FrameSource protocol."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

import numpy as np


@dataclass
class CapturedFrame:
    """In-RAM sensor frame carrying I-01 header metadata and optional bench preview."""

    frame_id: int
    raw_u16: np.ndarray  # 2D uint16 sensor pixels (right-aligned 12-bit ADU 0..4095 or 16-bit)
    utc_mjd: float
    date_obs: str
    node_id: str
    exptime_s: float
    instrume: str
    gain_e_adu: float
    temp_c: float
    time_source: str = "ntp"
    analogue_gain: float = 1.0
    focus_fom: int = 0
    preview_bgr: np.ndarray | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


class FrameSource(Protocol):
    """Single-camera frame producer interface."""

    @property
    def instrume(self) -> str: ...

    def start(self) -> None: ...

    def capture(self, include_preview: bool = False) -> CapturedFrame: ...

    def update_controls(self, *, ae_enable: bool, exposure_us: int, analogue_gain: float, fps: float) -> None: ...

    def stop(self) -> None: ...


def bin2x2_u16(frame: np.ndarray) -> np.ndarray:
    """Fast 2x2 average binning preserving uint16 precision (cuts Bayer/pixel area by 4x)."""
    h, w = frame.shape
    h2, w2 = (h // 2) * 2, (w // 2) * 2
    cropped = frame[:h2, :w2].astype(np.uint32)
    binned = (
        cropped[0::2, 0::2]
        + cropped[0::2, 1::2]
        + cropped[1::2, 0::2]
        + cropped[1::2, 1::2]
    ) >> 2
    return binned.astype(np.uint16)
