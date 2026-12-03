from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from vesida_agent.agent import VesidaAgent
from vesida_agent.capture.synthetic import SyntheticFrameSource
from vesida_agent.config import AgentConfig
from vesida_agent.web import create_web_server


def _req(url: str, method: str = "GET", payload: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read().decode("utf-8"))


def test_web_ui_health_config_and_mode_api(tmp_path: Path) -> None:
    cfg = AgentConfig(node_id="WEB-TEST")
    cfg.camera.backend = "synthetic"
    cfg.camera.width = 128
    cfg.camera.height = 128
    cfg.camera.frame_mode = "raw"
    cfg.stack.window_seconds = 0.2
    cfg.spool.directory = str(tmp_path / "spool")

    cfg_path = tmp_path / "agent.yaml"
    cfg.save(cfg_path)

    agent = VesidaAgent(
        cfg,
        config_path=cfg_path,
        frame_source_factory=lambda c, ts: SyntheticFrameSource(c, ts, realtime_pace=False),
    )
    httpd = create_web_server(agent, host="127.0.0.1", port=0)
    port = httpd.server_address[1]
    base = f"http://127.0.0.1:{port}"
    srv_thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    srv_thread.start()
    try:
        # Index HTML
        with urllib.request.urlopen(f"{base}/", timeout=5) as resp:
            assert resp.status == 200
            assert b"VESIDA" in resp.read()

        # Health & config GET
        code, health = _req(f"{base}/api/health")
        assert code == 200
        assert health["node_id"] == "WEB-TEST"
        assert health["mode"] == "IDLE"
        assert "optics" in health and "pointing" in health["optics"]
        assert "calibration" in health["optics"]

        code, cfg_resp = _req(f"{base}/api/config")
        assert code == 200
        assert cfg_resp["config"]["node_id"] == "WEB-TEST"

        # Invalid config returns 400
        bad = dict(cfg_resp["config"])
        bad["stack"] = dict(bad["stack"], window_seconds=-5.0)
        code, err = _req(f"{base}/api/config", method="POST", payload={"config": bad})
        assert code == 400
        assert "error" in err

        # Valid config update persists to disk
        good = dict(cfg_resp["config"])
        good["stack"] = dict(good["stack"], window_seconds=2.0)
        code, saved = _req(f"{base}/api/config", method="POST", payload={"config": good})
        assert code == 200
        assert saved["config"]["stack"]["window_seconds"] == 2.0
        assert AgentConfig.load(cfg_path).stack.window_seconds == 2.0

        # Source toggle API (synthetic -> stays non-destructive on disk)
        code, src_res = _req(
            f"{base}/api/source",
            method="POST",
            payload={"source": "synthetic", "auto_start": False},
        )
        assert code == 200
        assert src_res["source"] == "synthetic"

        # Mode switch to BENCH and back to IDLE
        code, m = _req(f"{base}/api/mode", method="POST", payload={"mode": "BENCH"})
        assert code == 200
        assert m["mode"] == "BENCH"
        time.sleep(0.15)
        code, m = _req(f"{base}/api/mode", method="POST", payload={"mode": "IDLE"})
        assert code == 200
        assert m["mode"] == "IDLE"
    finally:
        httpd.shutdown()
        httpd.server_close()
        agent.shutdown()
