from __future__ import annotations

import time
from pathlib import Path

from vesida_agent.agent import VesidaAgent
from vesida_agent.capture.synthetic import SyntheticFrameSource
from vesida_agent.config import AgentConfig


def test_agent_in_ram_capture_detect_spool_and_fits_dump(tmp_path: Path) -> None:
    cfg = AgentConfig(node_id="TEST-NODE")
    cfg.camera.backend = "synthetic"
    cfg.camera.width = 512
    cfg.camera.height = 512
    cfg.camera.frame_mode = "raw"
    cfg.camera.fps = 25.0
    cfg.camera.exposure_us = 40000
    cfg.stack.window_seconds = 0.6  # 15 frames per stack window
    cfg.stack.mode = "pipeline"
    cfg.stack.stacking_enabled = False
    cfg.stack.shared_window_wcs = True
    cfg.stack.pointing.radius_deg = 2.2
    cfg.stack.pointing.mag_limit = 11.5
    cfg.buffer.retention_seconds = 10.0
    cfg.buffer.max_ram_mb = 32.0
    cfg.spool.directory = str(tmp_path / "spool")

    agent = VesidaAgent(
        cfg,
        config_path=tmp_path / "agent.yaml",
        frame_source_factory=lambda c, ts: SyntheticFrameSource(c, ts, realtime_pace=True),
    )
    try:
        assert agent.set_mode("RUNNING") == "RUNNING"
        deadline = time.monotonic() + 25.0
        while agent.windows_processed < 1 and time.monotonic() < deadline:
            time.sleep(0.1)

        health = agent.get_health()
        assert health["pipeline"]["windows_processed"] >= 1
        assert health["pipeline"]["last_window"]["error"] is None
        assert health["pipeline"]["last_window"]["star_matches"] >= 5
        assert health["pipeline"]["tracklets_total"] >= 1
        assert health["buffer"]["frames"] >= 15

        spool_items = agent.spool.list_items()
        kinds = {it["kind"] for it in spool_items}
        assert "tdm" in kinds
        assert "i02" in kinds

        dump = agent.dump_buffer_fits(last_seconds=5.0)
        assert "clip_dir" in dump
        assert dump["frames"] >= 1
        fits_files = list(Path(dump["clip_dir"]).glob("*.fits"))
        assert len(fits_files) == dump["frames"]
    finally:
        agent.shutdown()
