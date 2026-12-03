"""Typed configuration model, validation, and atomic YAML persistence."""

from __future__ import annotations

import os
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import yaml


@dataclass
class SiteConfig:
    name: str = "bench"
    latitude_deg: float = 47.3769
    longitude_deg: float = 8.5417
    elevation_m: float = 408.0


@dataclass
class CameraConfig:
    backend: str = "picamera2"  # "picamera2" | "synthetic"
    camera_num: int = 0
    width: int = 1920
    height: int = 1080
    bit_depth: int = 12
    fps: float = 25.0
    ae_enable: bool = True
    exposure_us: int = 20000
    analogue_gain: float = 1.0
    frame_mode: str = "bin2x2"  # "raw" | "bin2x2"
    gain_e_adu: float = 1.0
    instrume: str = ""


@dataclass
class TimingConfig:
    source: str = "ntp"  # "ntp" | "gnss_pps"
    max_offset_ms: float = 50.0
    poll_interval_s: float = 10.0


@dataclass
class ScheduleConfig:
    mode: str = "manual"  # "manual" | "always" | "twilight"
    sun_altitude_limit_deg: float = -12.0


@dataclass
class PointingConfig:
    enabled: bool = False
    ra_deg: float = 180.0
    dec_deg: float = 45.0
    pixel_scale_arcsec: float = 20.0
    radius_deg: float = 2.0
    mag_limit: float = 12.0


@dataclass
class StackConfig:
    window_seconds: float = 5.0
    mode: str = "pipeline"  # "pipeline" | "track_and_stack" | "windowed"
    stacking_enabled: bool = False
    shared_window_wcs: bool = True
    seed_binning: int = 4
    velocity_max_px_s: float = 160.0
    velocity_step_px_s: float = 40.0
    max_queued_windows: int = 2
    pointing: PointingConfig = field(default_factory=PointingConfig)
    pipeline_config_path: str | None = None

    def window_frame_count(self, fps: float) -> int:
        return max(3, int(round(self.window_seconds * fps)))


@dataclass
class BufferConfig:
    retention_seconds: float = 60.0
    max_ram_mb: float = 512.0
    save_fits_on_detection: bool = False


@dataclass
class SpoolConfig:
    directory: str = "/home/admin/vesida-agent/spool"
    originator: str = "VESIDA"
    max_disk_mb: float = 256.0
    upload_url: str = ""


@dataclass
class WebConfig:
    host: str = "0.0.0.0"
    port: int = 8080
    jpeg_quality: int = 80


@dataclass
class AgentConfig:
    node_id: str = "VESIDA-NODE-0"
    site: SiteConfig = field(default_factory=SiteConfig)
    camera: CameraConfig = field(default_factory=CameraConfig)
    timing: TimingConfig = field(default_factory=TimingConfig)
    schedule: ScheduleConfig = field(default_factory=ScheduleConfig)
    stack: StackConfig = field(default_factory=StackConfig)
    buffer: BufferConfig = field(default_factory=BufferConfig)
    spool: SpoolConfig = field(default_factory=SpoolConfig)
    web: WebConfig = field(default_factory=WebConfig)

    def validate(self) -> None:
        if not self.node_id.strip():
            raise ValueError("node_id must be non-empty")
        if not (-90.0 <= self.site.latitude_deg <= 90.0):
            raise ValueError("site.latitude_deg must be in [-90, 90]")
        if not (-180.0 <= self.site.longitude_deg <= 180.0):
            raise ValueError("site.longitude_deg must be in [-180, 180]")
        if self.camera.backend not in {"picamera2", "synthetic"}:
            raise ValueError("camera.backend must be 'picamera2' or 'synthetic'")
        if self.camera.width <= 0 or self.camera.height <= 0:
            raise ValueError("camera.width and camera.height must be positive")
        if self.camera.bit_depth not in {8, 10, 12, 16}:
            raise ValueError("camera.bit_depth must be one of 8, 10, 12, 16")
        if not (0.5 <= self.camera.fps <= 120.0):
            raise ValueError("camera.fps must be in [0.5, 120]")
        if self.camera.exposure_us <= 0:
            raise ValueError("camera.exposure_us must be positive")
        if self.camera.analogue_gain < 1.0:
            raise ValueError("camera.analogue_gain must be >= 1.0")
        if self.camera.frame_mode not in {"raw", "bin2x2"}:
            raise ValueError("camera.frame_mode must be 'raw' or 'bin2x2'")
        if self.camera.gain_e_adu <= 0:
            raise ValueError("camera.gain_e_adu must be positive")
        if self.timing.source not in {"ntp", "gnss_pps"}:
            raise ValueError("timing.source must be 'ntp' or 'gnss_pps'")
        if self.schedule.mode not in {"manual", "always", "twilight"}:
            raise ValueError("schedule.mode must be 'manual', 'always', or 'twilight'")
        if self.stack.window_seconds <= 0:
            raise ValueError("stack.window_seconds must be positive")
        if self.stack.mode not in {"pipeline", "track_and_stack", "windowed"}:
            raise ValueError("stack.mode must be 'pipeline', 'track_and_stack', or 'windowed'")
        if self.stack.max_queued_windows < 1:
            raise ValueError("stack.max_queued_windows must be >= 1")
        if self.buffer.retention_seconds < 0:
            raise ValueError("buffer.retention_seconds must be >= 0")
        if self.buffer.max_ram_mb < 0:
            raise ValueError("buffer.max_ram_mb must be >= 0")
        if not (1 <= self.web.port <= 65535):
            raise ValueError("web.port must be in [1, 65535]")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def to_yaml(self) -> str:
        return yaml.safe_dump(self.to_dict(), sort_keys=False)

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> AgentConfig:
        raw = data or {}
        if not isinstance(raw, dict):
            raise ValueError("Configuration root must be a YAML mapping")

        def _build(dc_cls: type, section: Any) -> Any:
            if section is None:
                return dc_cls()
            if not isinstance(section, dict):
                raise ValueError(f"Section for {dc_cls.__name__} must be a mapping")
            allowed = set(dc_cls.__dataclass_fields__.keys())
            unknown = set(section.keys()) - allowed
            if unknown:
                raise ValueError(f"Unknown keys in {dc_cls.__name__}: {sorted(unknown)}")
            return dc_cls(**section)

        stack_raw = dict(raw.get("stack") or {})
        pointing_raw = stack_raw.pop("pointing", None)
        stack_cfg = _build(StackConfig, stack_raw)
        stack_cfg.pointing = _build(PointingConfig, pointing_raw)

        cfg = cls(
            node_id=str(raw.get("node_id", cls.node_id)),
            site=_build(SiteConfig, raw.get("site")),
            camera=_build(CameraConfig, raw.get("camera")),
            timing=_build(TimingConfig, raw.get("timing")),
            schedule=_build(ScheduleConfig, raw.get("schedule")),
            stack=stack_cfg,
            buffer=_build(BufferConfig, raw.get("buffer")),
            spool=_build(SpoolConfig, raw.get("spool")),
            web=_build(WebConfig, raw.get("web")),
        )
        cfg.validate()
        return cfg

    @classmethod
    def load(cls, path: str | Path) -> AgentConfig:
        p = Path(path)
        if not p.exists():
            cfg = cls()
            cfg.validate()
            return cfg
        text = p.read_text(encoding="utf-8")
        return cls.from_dict(yaml.safe_load(text))

    def save(self, path: str | Path) -> Path:
        self.validate()
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        content = self.to_yaml()
        fd, tmp_name = tempfile.mkstemp(prefix=".agent_", suffix=".yaml.tmp", dir=str(p.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(content)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_name, p)
        except Exception:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
            raise
        return p
