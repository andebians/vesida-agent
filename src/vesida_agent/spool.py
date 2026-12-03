"""Local durable spool for I-02 JSON records, CCSDS TDM messages, and optional FITS clips."""

from __future__ import annotations

import json
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from opta_pipeline.tdm import write_tdm
from opta_pipeline.tracklet import Tracklet

from vesida_agent.capture.base import CapturedFrame
from vesida_agent.config import AgentConfig
from vesida_agent.fits_io import write_i01_fits


class LocalSpool:
    """Stores reduced outputs locally with bounded disk quota (ready for future uploader)."""

    def __init__(self, cfg: AgentConfig) -> None:
        self._cfg = cfg
        self.root = Path(cfg.spool.directory)
        self.tdm_dir = self.root / "tdm"
        self.json_dir = self.root / "i02"
        self.fits_dir = self.root / "fits"
        self.ensure_dirs()

    def ensure_dirs(self) -> None:
        for d in (self.root, self.tdm_dir, self.json_dir, self.fits_dir):
            d.mkdir(parents=True, exist_ok=True)

    def update_config(self, cfg: AgentConfig) -> None:
        self._cfg = cfg
        self.root = Path(cfg.spool.directory)
        self.tdm_dir = self.root / "tdm"
        self.json_dir = self.root / "i02"
        self.fits_dir = self.root / "fits"
        self.ensure_dirs()

    def save_detection(
        self,
        *,
        window_id: int,
        tracklets: list[Tracklet],
        records: list[dict[str, object]],
        frames: list[CapturedFrame] | None = None,
    ) -> dict[str, str]:
        self.ensure_dirs()
        ts = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        stem = f"{self._cfg.node_id}_{ts}_w{window_id:05d}"
        saved: dict[str, str] = {}

        json_path = self.json_dir / f"{stem}.json"
        json_path.write_text(json.dumps(records, indent=2), encoding="utf-8")
        saved["i02_json"] = str(json_path)

        if tracklets:
            tdm_path = self.tdm_dir / f"{stem}.tdm"
            write_tdm(
                tracklets,
                tdm_path,
                originator=self._cfg.spool.originator,
                participant_1=self._cfg.node_id,
            )
            saved["tdm"] = str(tdm_path)

        if frames and self._cfg.buffer.save_fits_on_detection:
            clip_dir = self.save_fits_clip(frames, label=stem)
            saved["fits_clip"] = str(clip_dir)

        self.enforce_quota()
        return saved

    def save_fits_clip(self, frames: list[CapturedFrame], label: str | None = None) -> Path:
        self.ensure_dirs()
        ts = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        clip_name = label or f"{self._cfg.node_id}_{ts}_clip"
        clip_dir = self.fits_dir / clip_name
        clip_dir.mkdir(parents=True, exist_ok=True)
        for i, frame in enumerate(frames):
            fname = f"{self._cfg.node_id}_f{frame.frame_id:06d}_{i:04d}.fits"
            write_i01_fits(frame, clip_dir / fname)
        self.enforce_quota()
        return clip_dir

    def list_items(self, limit: int = 40) -> list[dict[str, Any]]:
        self.ensure_dirs()
        items: list[dict[str, Any]] = []
        for kind, folder in (("tdm", self.tdm_dir), ("i02", self.json_dir)):
            for p in folder.iterdir():
                if p.is_file():
                    st = p.stat()
                    items.append(
                        {
                            "kind": kind,
                            "name": p.name,
                            "relpath": f"{kind}/{p.name}",
                            "bytes": st.st_size,
                            "mtime": st.st_mtime,
                        }
                    )
        for p in self.fits_dir.iterdir():
            if p.is_dir():
                files = list(p.glob("*.fits"))
                total_b = sum(f.stat().st_size for f in files)
                items.append(
                    {
                        "kind": "fits_clip",
                        "name": p.name,
                        "relpath": f"fits/{p.name}",
                        "files": len(files),
                        "bytes": total_b,
                        "mtime": p.stat().st_mtime,
                    }
                )
        items.sort(key=lambda x: x["mtime"], reverse=True)
        return items[:limit]

    def resolve_download(self, kind: str, name: str) -> Path | None:
        base = {"tdm": self.tdm_dir, "i02": self.json_dir}.get(kind)
        if base is None:
            return None
        safe = Path(name).name
        target = base / safe
        return target if target.is_file() else None

    def disk_usage_mb(self) -> float:
        total = 0
        if self.root.exists():
            for p in self.root.rglob("*"):
                if p.is_file():
                    total += p.stat().st_size
        return round(total / (1024 * 1024), 2)

    def enforce_quota(self) -> None:
        max_bytes = int(max(0.0, self._cfg.spool.max_disk_mb) * 1024 * 1024)
        if max_bytes <= 0 or not self.root.exists():
            return
        # Prune oldest FITS clips first, then oldest JSON/TDM files
        candidates: list[tuple[int, float, Path]] = []
        for p in self.fits_dir.iterdir():
            if p.is_dir():
                candidates.append((0, p.stat().st_mtime, p))
        for folder in (self.json_dir, self.tdm_dir):
            for p in folder.iterdir():
                if p.is_file():
                    candidates.append((1, p.stat().st_mtime, p))
        candidates.sort(key=lambda x: (x[0], x[1]))

        used = sum(p.stat().st_size for p in self.root.rglob("*") if p.is_file())
        for _, _, target in candidates:
            if used <= max_bytes:
                break
            if target.is_dir():
                sz = sum(f.stat().st_size for f in target.rglob("*") if f.is_file())
                shutil.rmtree(target, ignore_errors=True)
                used -= sz
            elif target.is_file():
                sz = target.stat().st_size
                target.unlink(missing_ok=True)
                used -= sz
