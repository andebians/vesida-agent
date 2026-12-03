# vesida-agent

Part of [Project Vesida](https://github.com/project-vesida). AGPL-3.0.

Autonomous single-camera OpTA node agent for Raspberry Pi 5 (and Linux dev hosts).
Coordinates one camera per node, keeps frame capture, ring buffering, and windowed
stacking/detection in RAM via [opta-pipeline](https://github.com/project-vesida/opta-pipeline),
spools I-02 JSON and CCSDS TDM outputs locally, and exposes a minimal Config & Health Web UI.

## Architecture

One `vesida-agent` instance owns one camera node (`OpTA.SCALE`: build an array by deploying
multiple Pi 5 nodes at a site):

```text
FrameSource (Picamera2 / Synthetic) + TimeSource (NTP now, GNSS PPS I-05 later)
  └──► Capture Thread ──► In-RAM Ring Buffer (configurable seconds / MB, on-demand I-01 FITS dump)
         │
         ├──► Configurable Stack Window Queue (in RAM) ──► PipelineRunner (opta-pipeline library)
         │                                                   └──► LocalSpool (I-02 JSON + CCSDS TDM)
         └──► Optional MJPEG Preview Tap (Focus Bench)

Web Server (stdlib HTTP + vanilla SPA): Health, NTP status, YAML Config Editor, Live Bench, Spool
```

`vesida-agent` imports `opta-pipeline` strictly as an external library (Apache-2.0) and copies none
of its code.

## Quickstart (Raspberry Pi 5)

```bash
python3 -m venv --system-site-packages .venv
.venv/bin/pip install --no-cache-dir -e ".[dev]"

cp configs/agent.example.yaml configs/agent.yaml
.venv/bin/vesida-agent run --config configs/agent.yaml
```

Open `http://<pi-ip>:8080` in a browser to configure the node, check NTP/thermal/stack health,
focus the lens in **Live Preview**, and start/stop quasi-realtime stacking.

## Verification

```bash
.venv/bin/ruff check src tests
.venv/bin/pytest
```
