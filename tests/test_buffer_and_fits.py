from __future__ import annotations

from pathlib import Path

import numpy as np
from opta_pipeline.ingest import load_frame

from vesida_agent.buffer import FrameRingBuffer
from vesida_agent.capture.base import CapturedFrame, bin2x2_u16
from vesida_agent.fits_io import write_i01_fits


def _dummy_frame(fid: int, mjd: float, shape: tuple[int, int] = (64, 64)) -> CapturedFrame:
    return CapturedFrame(
        frame_id=fid,
        raw_u16=np.full(shape, 500 + fid, dtype=np.uint16),
        utc_mjd=mjd,
        date_obs="2026-12-03T22:00:00.123456",
        node_id="VESIDA-NODE-0",
        exptime_s=0.04,
        instrume="imx462",
        gain_e_adu=1.0,
        temp_c=32.5,
    )


def test_ring_buffer_evicts_by_duration_and_ram() -> None:
    buf = FrameRingBuffer(retention_seconds=2.0, max_ram_mb=1.0)
    base_mjd = 61377.9
    for i in range(6):
        buf.append(_dummy_frame(i, base_mjd + (i * 0.6) / 86400.0))

    stats = buf.stats()
    assert stats.frames <= 4
    assert stats.span_seconds <= 2.01
    recent = buf.snapshot(last_seconds=1.0)
    assert 1 <= len(recent) <= 3


def test_i01_fits_passes_opta_pipeline_load_frame(tmp_path: Path) -> None:
    frame = _dummy_frame(7, 61377.9, shape=(32, 48))
    out = write_i01_fits(frame, tmp_path / "test_i01.fits")

    header, data = load_frame(out)
    assert header.node_id == "VESIDA-NODE-0"
    assert header.instrume == "imx462"
    assert abs(header.exptime_s - 0.04) < 1e-6
    assert data.shape == (32, 48)
    assert int(data[0, 0]) == 507


def test_bin2x2_u16() -> None:
    arr = np.array([[10, 20, 30, 40], [30, 40, 50, 60]], dtype=np.uint16)
    binned = bin2x2_u16(arr)
    assert binned.shape == (1, 2)
    assert binned.tolist() == [[25, 45]]
