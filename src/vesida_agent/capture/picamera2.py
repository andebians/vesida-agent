"""Raspberry Pi 5 Picamera2 single-camera CSI frame source."""

from __future__ import annotations

import logging
from typing import Any

import numpy as np
from picamera2 import Picamera2

from vesida_agent.capture.base import CapturedFrame, bin2x2_u16
from vesida_agent.config import AgentConfig
from vesida_agent.timing import TimeSource

log = logging.getLogger(__name__)


class Picamera2FrameSource:
    """Captures 12-bit unpacked raw frames in RAM via Picamera2/libcamera on Pi 5."""

    def __init__(self, cfg: AgentConfig, time_source: TimeSource) -> None:
        self._cfg = cfg
        self._time = time_source
        self._cam: Picamera2 | None = None
        self._frame_id = 0
        self._bit_shift = 0
        self._model = cfg.camera.instrume or f"csi-cam{cfg.camera.camera_num}"

    @property
    def instrume(self) -> str:
        return self._cfg.camera.instrume or self._model

    @staticmethod
    def list_cameras() -> list[dict[str, Any]]:
        return [
            {"num": i, "model": info.get("Model", f"cam{i}"), "id": info.get("Id", "")}
            for i, info in enumerate(Picamera2.global_camera_info())
        ]

    def _select_sensor_mode(self, cam: Picamera2) -> dict[str, Any]:
        modes = cam.sensor_modes
        want_bits = self._cfg.camera.bit_depth
        want_size = (self._cfg.camera.width, self._cfg.camera.height)

        candidates = [m for m in modes if m.get("bit_depth") == want_bits] or list(modes)
        for m in candidates:
            if tuple(m["size"]) == want_size:
                return m
        # Closest pixel count matching requested bit depth
        target_px = want_size[0] * want_size[1]
        candidates.sort(key=lambda m: abs(m["size"][0] * m["size"][1] - target_px))
        return candidates[0]

    def start(self) -> None:
        if self._cam is not None:
            return
        cam_cfg = self._cfg.camera
        infos = Picamera2.global_camera_info()
        if cam_cfg.camera_num >= len(infos):
            raise RuntimeError(
                f"Requested camera_num={cam_cfg.camera_num}, but only {len(infos)} camera(s) detected"
            )
        self._model = infos[cam_cfg.camera_num].get("Model", self._model)

        cam = Picamera2(camera_num=cam_cfg.camera_num)
        mode = self._select_sensor_mode(cam)
        raw_size = tuple(mode["size"])
        raw_fmt = str(mode["unpacked"])
        actual_bits = int(mode.get("bit_depth", 12))
        # Pi 5 CFE RG16 left-aligns N-bit samples inside uint16 (shift right by 16 - N)
        self._bit_shift = max(0, 16 - actual_bits)

        # Keep main preview stream modest (max 1280x720) to save CPU/RAM during capture
        prev_w = min(raw_size[0], 1280)
        prev_h = min(raw_size[1], 720)
        controls: dict[str, Any] = {
            "FrameRate": float(cam_cfg.fps),
            "AeEnable": bool(cam_cfg.ae_enable),
        }
        if not cam_cfg.ae_enable:
            controls["ExposureTime"] = int(cam_cfg.exposure_us)
            controls["AnalogueGain"] = float(cam_cfg.analogue_gain)

        config = cam.create_video_configuration(
            main={"size": (prev_w, prev_h), "format": "RGB888"},
            raw={"size": raw_size, "format": raw_fmt},
            controls=controls,
            buffer_count=4,
            queue=False,
        )
        cam.configure(config)
        cam.start()
        self._cam = cam
        log.info(
            "Started Picamera2 cam%d (%s) raw=%s %s (%d-bit, shift=%d) @ %.1f fps",
            cam_cfg.camera_num,
            self._model,
            raw_size,
            raw_fmt,
            actual_bits,
            self._bit_shift,
            cam_cfg.fps,
        )

    def update_controls(
        self, *, ae_enable: bool, exposure_us: int, analogue_gain: float, fps: float
    ) -> None:
        if self._cam is None:
            return
        controls: dict[str, Any] = {"AeEnable": bool(ae_enable), "FrameRate": float(fps)}
        if not ae_enable:
            controls["ExposureTime"] = int(exposure_us)
            controls["AnalogueGain"] = float(analogue_gain)
        self._cam.set_controls(controls)

    def capture(self, include_preview: bool = False) -> CapturedFrame:
        if self._cam is None:
            raise RuntimeError("Picamera2FrameSource is not started")

        request = self._cam.capture_request()
        capture_end = self._time.now_utc()
        try:
            raw_view = request.make_array("raw").view(np.uint16)
            # Right-align to native 0..(2^N-1) ADU and copy out of DMA buffer before release
            if self._bit_shift:
                raw_u16 = np.right_shift(raw_view, self._bit_shift).astype(np.uint16, copy=False)
            else:
                raw_u16 = raw_view.copy()
            preview = request.make_array("main").copy() if include_preview else None
            meta = request.get_metadata()
        finally:
            request.release()

        if self._cfg.camera.frame_mode == "bin2x2":
            raw_u16 = bin2x2_u16(raw_u16)

        exptime_s = float(meta.get("ExposureTime", self._cfg.camera.exposure_us)) * 1e-6
        mid_utc = self._time.mid_exposure_utc(capture_end, exptime_s)
        temp_c = float(meta.get("SensorTemperature", 25.0))
        analogue_gain = float(meta.get("AnalogueGain", self._cfg.camera.analogue_gain))
        focus_fom = int(meta.get("FocusFoM", 0))

        self._frame_id += 1
        return CapturedFrame(
            frame_id=self._frame_id,
            raw_u16=raw_u16,
            utc_mjd=self._time.to_mjd(mid_utc),
            date_obs=self._time.format_date_obs(mid_utc),
            node_id=self._cfg.node_id,
            exptime_s=exptime_s,
            instrume=self.instrume,
            gain_e_adu=self._cfg.camera.gain_e_adu,
            temp_c=temp_c,
            time_source=self._time.status().source,
            analogue_gain=analogue_gain,
            focus_fom=focus_fom,
            preview_bgr=preview,
            metadata={
                "ExposureTime": meta.get("ExposureTime"),
                "AnalogueGain": analogue_gain,
                "DigitalGain": meta.get("DigitalGain"),
                "ColourTemperature": meta.get("ColourTemperature"),
                "FocusFoM": focus_fom,
                "SensorTimestamp": meta.get("SensorTimestamp"),
            },
        )

    def stop(self) -> None:
        if self._cam is not None:
            try:
                self._cam.stop()
                self._cam.close()
            except Exception:
                log.exception("Error closing Picamera2")
            finally:
                self._cam = None
