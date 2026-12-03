"""Thin in-RAM wrapper around opta-pipeline for windowed stacking & detection.

Imports opta-pipeline strictly as an external library (Apache-2.0) and never
copies pipeline internals into vesida-agent (AGPL-3.0).
"""

from __future__ import annotations

import logging
import time
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any

import numpy as np
from astropy import units as u
from astropy.coordinates import EarthLocation
from astropy.time import Time
from opta_pipeline import (
    FrameContext,
    PipelineConfig,
    run_pipeline,
    run_track_and_stack,
    run_windowed_track_and_stack,
)
from opta_pipeline.astrometry import StarMatch, WCSSolution, fit_wcs, fit_wcs_sip
from opta_pipeline.calibrate import calibrate_frame
from opta_pipeline.catalog import CatalogBackend, ProceduralCatalog
from opta_pipeline.detect import detect_sources
from opta_pipeline.match import PointingHint, match_catalog
from opta_pipeline.tracklet import Tracklet, tracklets_to_records

from vesida_agent.capture.base import CapturedFrame
from vesida_agent.config import AgentConfig

log = logging.getLogger(__name__)


@dataclass
class WindowReductionResult:
    window_id: int
    n_frames: int
    start_date_obs: str
    end_date_obs: str
    window_span_s: float
    reduce_duration_s: float
    realtime_ratio: float
    mode: str
    star_matches: int
    tracklet_count: int
    record_count: int
    wcs_summary: dict[str, Any] | None = None
    tracklets: list[Tracklet] = field(default_factory=list, repr=False)
    records: list[dict[str, object]] = field(default_factory=list, repr=False)
    error: str | None = None

    def summary_dict(self) -> dict[str, Any]:
        return {
            "window_id": self.window_id,
            "n_frames": self.n_frames,
            "start_date_obs": self.start_date_obs,
            "end_date_obs": self.end_date_obs,
            "window_span_s": round(self.window_span_s, 3),
            "reduce_duration_s": round(self.reduce_duration_s, 3),
            "realtime_ratio": round(self.realtime_ratio, 3),
            "mode": self.mode,
            "star_matches": self.star_matches,
            "tracklet_count": self.tracklet_count,
            "record_count": self.record_count,
            "wcs": self.wcs_summary,
            "error": self.error,
        }


def _summarize_wcs(wcs: WCSSolution) -> dict[str, Any]:
    import math

    scale_x = math.hypot(wcs.cd1_1, wcs.cd2_1) * 3600.0
    scale_y = math.hypot(wcs.cd1_2, wcs.cd2_2) * 3600.0
    pixel_scale = 0.5 * (scale_x + scale_y)
    roll_deg = math.degrees(math.atan2(wcs.cd1_2, wcs.cd2_2))
    sip_active = (wcs.sip_a1 != 0.0) or (wcs.sip_a2 != 0.0)
    return {
        "solved": True,
        "ra_deg": round(float(wcs.crval1), 4),
        "dec_deg": round(float(wcs.crval2), 4),
        "pixel_scale_arcsec": round(float(pixel_scale), 3),
        "roll_deg": round(float(roll_deg), 2),
        "rms_arcsec": round(float(wcs.rms_arcsec), 3),
        "n_stars": int(wcs.n_stars),
        "accuracy_ok": not bool(wcs.accuracy_flag),
        "lens_model": "TAN+SIP (radial)" if sip_active else "TAN (linear)",
        "sip_a1": round(float(wcs.sip_a1), 6),
        "sip_a2": round(float(wcs.sip_a2), 6),
    }


class PipelineRunner:
    """Executes opta-pipeline directly on in-RAM CapturedFrame batches."""

    def __init__(self, cfg: AgentConfig, catalog_backend: CatalogBackend | None = None) -> None:
        self._cfg = cfg
        self._window_seq = 0
        self._catalog: CatalogBackend = catalog_backend or ProceduralCatalog()
        self._pipeline_cfg = self._load_pipeline_config(cfg)

    def _load_pipeline_config(self, cfg: AgentConfig) -> PipelineConfig:
        path = Path(cfg.stack.pipeline_config_path) if cfg.stack.pipeline_config_path else None
        pcfg = PipelineConfig.from_yaml(path)
        stack_updates: dict[str, Any] = {
            "enabled": bool(cfg.stack.stacking_enabled),
            "fallback_fps": float(cfg.camera.fps),
            "exposure_time_s": float(cfg.camera.exposure_us) * 1e-6,
            "seed_binning": int(max(1, cfg.stack.seed_binning)),
            "velocity_max_px_s": float(cfg.stack.velocity_max_px_s),
            "velocity_step_px_s": float(cfg.stack.velocity_step_px_s),
        }
        if cfg.stack.mode == "windowed":
            stack_updates["window_duration_s"] = float(cfg.stack.window_seconds)
        return replace(pcfg, stacking=replace(pcfg.stacking, **stack_updates))

    def update_config(self, cfg: AgentConfig) -> None:
        self._cfg = cfg
        self._pipeline_cfg = self._load_pipeline_config(cfg)

    def _build_pointing(self, utc_mjd: float) -> PointingHint:
        p = self._cfg.stack.pointing
        # Synthetic backend always renders stars centered at pointing.ra_deg/dec_deg
        if p.enabled or self._cfg.camera.backend == "synthetic":
            return PointingHint(
                ra_deg=float(p.ra_deg),
                dec_deg=float(p.dec_deg),
                pixel_scale_arcsec=float(p.pixel_scale_arcsec),
                radius_deg=float(p.radius_deg),
                mag_limit=float(p.mag_limit),
            )
        # Default to site zenith (RA = local sidereal time, Dec = site latitude)
        site = self._cfg.site
        loc = EarthLocation(
            lat=site.latitude_deg * u.deg,
            lon=site.longitude_deg * u.deg,
            height=site.elevation_m * u.m,
        )
        lst_deg = float(Time(utc_mjd, format="mjd", scale="utc").sidereal_time("apparent", loc).deg)
        return PointingHint(
            ra_deg=lst_deg,
            dec_deg=float(site.latitude_deg),
            pixel_scale_arcsec=float(p.pixel_scale_arcsec),
            radius_deg=float(p.radius_deg),
            mag_limit=float(p.mag_limit),
        )

    def _solve_reference_matches(
        self, frame: CapturedFrame, pointing: PointingHint
    ) -> list[StarMatch]:
        """Run blind triangle matching once on the window's middle frame."""
        pcfg = self._pipeline_cfg
        cal = calibrate_frame(
            frame.raw_u16,
            background_box_size=pcfg.calibration.background_box_size,
            background_filter_size=pcfg.calibration.background_filter_size,
        )
        dets = detect_sources(
            cal.data,
            noise_rms=max(float(cal.background_rms), 1.0),
            snr_threshold=pcfg.detection.snr_threshold,
            min_pixels=pcfg.detection.min_streak_pixels,
            max_pixels=pcfg.detection.max_streak_pixels,
            elongation_threshold=pcfg.detection.elongation_threshold,
        )
        if len(dets) < 5:
            return []
        cat_stars = self._catalog.cone_search(
            pointing.ra_deg,
            pointing.dec_deg,
            radius_deg=pointing.radius_deg,
            mag_limit=pointing.mag_limit,
        )
        if len(cat_stars) < 5:
            return []
        h, w = frame.raw_u16.shape
        return match_catalog(dets, cat_stars, pointing, (h, w))

    def reduce_window(self, frames: list[CapturedFrame]) -> WindowReductionResult:
        self._window_seq += 1
        wid = self._window_seq
        if not frames:
            return WindowReductionResult(
                window_id=wid,
                n_frames=0,
                start_date_obs="",
                end_date_obs="",
                window_span_s=0.0,
                reduce_duration_s=0.0,
                realtime_ratio=0.0,
                mode=self._cfg.stack.mode,
                star_matches=0,
                tracklet_count=0,
                record_count=0,
                error="Empty frame window",
            )

        t0 = time.monotonic()
        span_s = max(0.0, (frames[-1].utc_mjd - frames[0].utc_mjd) * 86400.0)
        mid_mjd = 0.5 * (frames[0].utc_mjd + frames[-1].utc_mjd)
        pointing = self._build_pointing(mid_mjd)

        shared_matches: list[StarMatch] = []
        wcs_summary: dict[str, Any] | None = None
        if self._cfg.stack.shared_window_wcs:
            try:
                mid_frame = frames[len(frames) // 2]
                shared_matches = self._solve_reference_matches(mid_frame, pointing)
                if len(shared_matches) >= 6:
                    wcs_sol = fit_wcs_sip(shared_matches, mid_frame.raw_u16.shape)
                    wcs_summary = _summarize_wcs(wcs_sol)
                elif len(shared_matches) >= 4:
                    wcs_sol = fit_wcs(shared_matches, mid_frame.raw_u16.shape)
                    wcs_summary = _summarize_wcs(wcs_sol)
            except Exception:
                log.exception("Reference-frame plate solve failed on window %d", wid)

        batch: list[tuple[np.ndarray, FrameContext]] = [
            (
                f.raw_u16,
                FrameContext(
                    utc_mjd=f.utc_mjd,
                    frame_id=f.frame_id,
                    node_id=f.node_id,
                    star_matches=list(shared_matches),
                    pointing=pointing,
                ),
            )
            for f in frames
        ]

        mode = self._cfg.stack.mode
        error: str | None = None
        tracklets: list[Tracklet] = []
        try:
            if mode == "track_and_stack":
                res = run_track_and_stack(
                    batch, self._pipeline_cfg, catalog_backend=self._catalog
                )
                tracklets = list(res.tracklets)
            elif mode == "windowed":
                res = run_windowed_track_and_stack(
                    batch, self._pipeline_cfg, catalog_backend=self._catalog
                )
                tracklets = list(res.tracklets)
            else:
                tracklets = list(
                    run_pipeline(batch, self._pipeline_cfg, catalog_backend=self._catalog)
                )
        except Exception as exc:
            log.exception("opta-pipeline reduction failed on window %d", wid)
            error = f"{type(exc).__name__}: {exc}"

        elapsed = time.monotonic() - t0
        denom = span_s if span_s > 0.05 else max(self._cfg.stack.window_seconds, 0.1)
        records = tracklets_to_records(tracklets) if tracklets else []
        return WindowReductionResult(
            window_id=wid,
            n_frames=len(frames),
            start_date_obs=frames[0].date_obs,
            end_date_obs=frames[-1].date_obs,
            window_span_s=span_s,
            reduce_duration_s=elapsed,
            realtime_ratio=elapsed / denom,
            mode=mode,
            star_matches=len(shared_matches),
            tracklet_count=len(tracklets),
            record_count=len(records),
            wcs_summary=wcs_summary,
            tracklets=tracklets,
            records=records,
            error=error,
        )


def pipeline_config_summary(cfg: PipelineConfig) -> dict[str, Any]:
    return {
        "hardware_profile": cfg.hardware_profile,
        "stacking": asdict(cfg.stacking),
        "detection": asdict(cfg.detection),
    }
