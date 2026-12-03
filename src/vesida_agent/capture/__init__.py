"""Pluggable single-camera frame sources (Picamera2 on Pi 5, synthetic for tests)."""

from __future__ import annotations

from vesida_agent.capture.base import CapturedFrame, FrameSource, bin2x2_u16
from vesida_agent.capture.synthetic import SyntheticFrameSource
from vesida_agent.config import AgentConfig
from vesida_agent.timing import TimeSource


def build_frame_source(cfg: AgentConfig, time_source: TimeSource) -> FrameSource:
    if cfg.camera.backend == "picamera2":
        from vesida_agent.capture.picamera2 import Picamera2FrameSource

        return Picamera2FrameSource(cfg=cfg, time_source=time_source)
    return SyntheticFrameSource(cfg=cfg, time_source=time_source)


__all__ = ["CapturedFrame", "FrameSource", "SyntheticFrameSource", "bin2x2_u16", "build_frame_source"]
