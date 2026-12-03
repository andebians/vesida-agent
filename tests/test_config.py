from __future__ import annotations

from pathlib import Path

import pytest

from vesida_agent.config import AgentConfig


def test_config_roundtrip(tmp_path: Path) -> None:
    cfg = AgentConfig(node_id="NODE-TEST")
    cfg.stack.window_seconds = 2.5
    cfg.camera.fps = 20.0
    assert cfg.stack.window_frame_count(cfg.camera.fps) == 50

    out = cfg.save(tmp_path / "agent.yaml")
    loaded = AgentConfig.load(out)
    assert loaded == cfg


def test_config_validation_rejects_bad_values() -> None:
    with pytest.raises(ValueError, match="latitude_deg"):
        AgentConfig.from_dict({"site": {"latitude_deg": 120.0}})

    with pytest.raises(ValueError, match="Unknown keys"):
        AgentConfig.from_dict({"camera": {"not_a_real_key": 123}})

    with pytest.raises(ValueError, match="window_seconds"):
        AgentConfig.from_dict({"stack": {"window_seconds": -1.0}})
