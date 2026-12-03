"""In-RAM bounded ring buffer for recent captured frames.

Supports fast quasi-realtime access and future multi-minute retention for
triggered FITS dumps or remote upload without hitting SD-card storage on every frame.
"""

from __future__ import annotations

import threading
from collections import deque
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from vesida_agent.capture.base import CapturedFrame


@dataclass(frozen=True)
class BufferStats:
    frames: int
    used_mb: float
    max_ram_mb: float
    retention_seconds: float
    span_seconds: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class FrameRingBuffer:
    """Thread-safe in-RAM frame ring buffer bounded by both duration and memory."""

    def __init__(self, retention_seconds: float = 60.0, max_ram_mb: float = 512.0) -> None:
        self.retention_seconds = max(0.0, retention_seconds)
        self.max_bytes = int(max(0.0, max_ram_mb) * 1024 * 1024)
        self._lock = threading.Lock()
        self._frames: deque[CapturedFrame] = deque()
        self._used_bytes = 0

    def reconfigure(self, retention_seconds: float, max_ram_mb: float) -> None:
        with self._lock:
            self.retention_seconds = max(0.0, retention_seconds)
            self.max_bytes = int(max(0.0, max_ram_mb) * 1024 * 1024)
            self._evict_locked()

    def append(self, frame: CapturedFrame) -> None:
        if self.retention_seconds <= 0 or self.max_bytes <= 0:
            return
        nbytes = int(frame.raw_u16.nbytes)
        with self._lock:
            if nbytes > self.max_bytes:
                return
            self._frames.append(frame)
            self._used_bytes += nbytes
            self._evict_locked()

    def _evict_locked(self) -> None:
        if not self._frames:
            return
        newest_mjd = self._frames[-1].utc_mjd
        max_age_days = self.retention_seconds / 86400.0
        while self._frames and (
            self._used_bytes > self.max_bytes
            or (newest_mjd - self._frames[0].utc_mjd) > max_age_days
        ):
            old = self._frames.popleft()
            self._used_bytes -= int(old.raw_u16.nbytes)

    def snapshot(self, last_seconds: float | None = None) -> list[CapturedFrame]:
        with self._lock:
            if not self._frames:
                return []
            if last_seconds is None:
                return list(self._frames)
            cutoff_mjd = self._frames[-1].utc_mjd - (last_seconds / 86400.0)
            return [f for f in self._frames if f.utc_mjd >= cutoff_mjd]

    def clear(self) -> None:
        with self._lock:
            self._frames.clear()
            self._used_bytes = 0

    def stats(self) -> BufferStats:
        with self._lock:
            count = len(self._frames)
            span_s = (
                max(0.0, (self._frames[-1].utc_mjd - self._frames[0].utc_mjd) * 86400.0)
                if count >= 2
                else 0.0
            )
            return BufferStats(
                frames=count,
                used_mb=round(self._used_bytes / (1024 * 1024), 2),
                max_ram_mb=round(self.max_bytes / (1024 * 1024), 2),
                retention_seconds=self.retention_seconds,
                span_seconds=round(span_s, 2),
            )
