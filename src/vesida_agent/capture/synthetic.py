"""Synthetic in-RAM sky FrameSource backed by opta-pipeline's ProceduralCatalog.

Projects real ProceduralCatalog stars via a gnomonic (TAN) WCS and injects a
moving satellite streak so opta-pipeline can genuinely plate-solve, link
tracklets, and emit I-02 JSON + CCSDS TDM without camera hardware.
"""

from __future__ import annotations

import math
import time

import numpy as np
from opta_pipeline.catalog import ProceduralCatalog

from vesida_agent.capture.base import CapturedFrame
from vesida_agent.config import AgentConfig
from vesida_agent.timing import TimeSource


class SyntheticFrameSource:
    """Generates catalog-matched 12-bit sky frames with a crossing satellite target."""

    def __init__(
        self,
        cfg: AgentConfig,
        time_source: TimeSource,
        *,
        realtime_pace: bool = True,
        seed: int = 42,
    ) -> None:
        self._cfg = cfg
        self._time = time_source
        self._realtime_pace = realtime_pace
        self._rng = np.random.default_rng(seed)
        self._frame_id = 0
        self._started = False
        self._start_utc_s: float | None = None
        self._next_t = 0.0
        self._fps = cfg.camera.fps
        self._exposure_us = cfg.camera.exposure_us
        self._gain = cfg.camera.analogue_gain

        w = cfg.camera.width // 2 if cfg.camera.frame_mode == "bin2x2" else cfg.camera.width
        h = cfg.camera.height // 2 if cfg.camera.frame_mode == "bin2x2" else cfg.camera.height
        self._w = max(128, w)
        self._h = max(128, h)

        # Project ProceduralCatalog stars at the configured pointing (or 180, 45)
        ptr = cfg.stack.pointing
        self._ra0 = float(ptr.ra_deg)
        self._dec0 = float(ptr.dec_deg)
        self._scale_arcsec = float(ptr.pixel_scale_arcsec)

        self._dy_g, self._dx_g = np.mgrid[-3:4, -3:4]
        self._stars_img = self._render_catalog_stars()

    def _render_catalog_stars(self) -> np.ndarray:
        layer = np.zeros((self._h, self._w), dtype=np.float32)
        scale_deg = self._scale_arcsec / 3600.0
        fov_radius = max(
            float(self._cfg.stack.pointing.radius_deg),
            0.6 * math.hypot(self._w, self._h) * scale_deg,
        )
        cat = ProceduralCatalog()
        stars = cat.cone_search(
            self._ra0,
            self._dec0,
            radius_deg=min(fov_radius, 6.0),
            mag_limit=float(self._cfg.stack.pointing.mag_limit),
        )
        stars.sort(key=lambda s: s.magnitude)

        cx, cy = self._w / 2.0, self._h / 2.0
        ra0_r, dec0_r = math.radians(self._ra0), math.radians(self._dec0)
        placed = 0
        for s in stars:
            ra_r, dec_r = math.radians(s.ra_deg), math.radians(s.dec_deg)
            dra = ra_r - ra0_r
            cos_c = math.sin(dec0_r) * math.sin(dec_r) + math.cos(dec0_r) * math.cos(
                dec_r
            ) * math.cos(dra)
            if cos_c <= 0:
                continue
            xi_deg = math.degrees((math.cos(dec_r) * math.sin(dra)) / cos_c)
            eta_deg = math.degrees(
                (
                    math.cos(dec0_r) * math.sin(dec_r)
                    - math.sin(dec0_r) * math.cos(dec_r) * math.cos(dra)
                )
                / cos_c
            )
            x = cx - xi_deg / scale_deg
            y = cy + eta_deg / scale_deg
            if 10 <= x < self._w - 10 and 10 <= y < self._h - 10:
                flux = max(200.0, min(3000.0 * (10.0 ** (-0.4 * (s.magnitude - 7.5))), 3200.0))
                ix, iy = int(round(x)), int(round(y))
                sub_psf = np.exp(
                    -((self._dx_g - (x - ix)) ** 2 + (self._dy_g - (y - iy)) ** 2)
                    / (2.0 * 1.1 * 1.1)
                ).astype(np.float32)
                layer[iy - 3 : iy + 4, ix - 3 : ix + 4] += flux * sub_psf
                placed += 1
                if placed >= 50:
                    break
        return layer

    @property
    def instrume(self) -> str:
        return self._cfg.camera.instrume or "synthetic-12bit"

    def start(self) -> None:
        self._started = True
        self._start_utc_s = None
        self._next_t = time.monotonic()

    def update_controls(
        self, *, ae_enable: bool, exposure_us: int, analogue_gain: float, fps: float
    ) -> None:
        self._exposure_us = exposure_us
        self._gain = analogue_gain
        self._fps = max(0.5, fps)

    def capture(self, include_preview: bool = False) -> CapturedFrame:
        if not self._started:
            raise RuntimeError("SyntheticFrameSource is not started")

        if self._realtime_pace:
            now = time.monotonic()
            sleep_s = self._next_t - now
            if sleep_s > 0:
                time.sleep(sleep_s)
            self._next_t = max(time.monotonic(), self._next_t + (1.0 / self._fps))

        capture_end = self._time.now_utc()
        self._frame_id += 1

        # Sky pedestal + noise + catalog starfield
        noise = self._rng.normal(200.0, 10.0, size=(self._h, self._w)).astype(np.float32)
        img = noise + self._stars_img

        # Crossing satellite moving smoothly as a function of true mid-exposure UTC
        exptime_s = max(self._exposure_us * 1e-6, 0.02)
        mid_utc = self._time.mid_exposure_utc(capture_end, exptime_s)
        now_s = mid_utc.timestamp()
        if self._start_utc_s is None:
            self._start_utc_s = now_s
        elapsed_s = max(0.0, now_s - self._start_utc_s)

        vx, vy = 140.0, 70.0
        pass_period_s = max(1.0, min(self._w * 0.65 / vx, self._h * 0.65 / vy))
        t_in_pass = elapsed_s % pass_period_s
        x0 = self._w * 0.15
        y0 = self._h * 0.20

        # Ensure streak is elongated enough for per-frame detection even at 20 ms exposure
        streak_dur = max(exptime_s, 0.035)
        for frac in np.linspace(-0.5, 0.5, 9):
            t_s = t_in_pass + float(frac) * streak_dur
            sx = x0 + vx * t_s
            sy = y0 + vy * t_s
            ix, iy = int(round(sx)), int(round(sy))
            if 4 <= ix < self._w - 4 and 4 <= iy < self._h - 4:
                sub_psf = np.exp(
                    -((self._dx_g - (sx - ix)) ** 2 + (self._dy_g - (sy - iy)) ** 2)
                    / (2.0 * 1.0 * 1.0)
                ).astype(np.float32)
                img[iy - 3 : iy + 4, ix - 3 : ix + 4] += 550.0 * sub_psf

        raw_u16 = np.clip(img, 0, 4095).astype(np.uint16)
        preview = None
        if include_preview:
            scaled = np.clip((raw_u16.astype(np.float32) / 4095.0) * 255.0, 0, 255).astype(np.uint8)
            preview = np.repeat(scaled[:, :, None], 3, axis=2)

        return CapturedFrame(
            frame_id=self._frame_id,
            raw_u16=raw_u16,
            utc_mjd=self._time.to_mjd(mid_utc),
            date_obs=self._time.format_date_obs(mid_utc),
            node_id=self._cfg.node_id,
            exptime_s=exptime_s,
            instrume=self.instrume,
            gain_e_adu=self._cfg.camera.gain_e_adu,
            temp_c=22.0,
            time_source=self._time.status().source,
            analogue_gain=self._gain,
            focus_fom=100,
            preview_bgr=preview,
        )

    def stop(self) -> None:
        self._started = False
