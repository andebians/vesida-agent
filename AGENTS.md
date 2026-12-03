# AGENTS.md

Read this before working in `vesida-agent`.

## Ground rules

1. **License boundary**: `vesida-agent` is AGPL-3.0 and depends on `opta-pipeline` (Apache-2.0) strictly as an external library. Never copy code from `opta-pipeline` or `opta-model`.
2. **Single-node boundary**: One `vesida-agent` instance owns one camera on one node (e.g. one Raspberry Pi 5 + one CSI camera). Multi-camera arrays scale by deploying multiple nodes.
3. **In-RAM hot path**: Frame capture, ring buffering, and windowed stacking/reduction stay in RAM so quasi-realtime processing is not bottlenecked by SD-card I/O. Only reduced outputs (I-02 JSON, CCSDS TDM) and optional triggered/manual I-01 FITS clips touch disk.
4. **Clean hardware/timing interfaces**: Camera sources implement `FrameSource` and clocks implement `TimeSource` (NTP today, GNSS PPS I-05 later). All unit tests must run without Pi camera hardware.
5. **Verify before reporting**:
   ```bash
   .venv/bin/ruff check src tests
   .venv/bin/pytest
   ```
