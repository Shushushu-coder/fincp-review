from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from typing import Any


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def compute_sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def compute_sha256_text(text: str) -> str:
    return compute_sha256_bytes(text.encode("utf-8"))


class TraceLogger:
    """Append-only JSONL audit trace writer modeled on parentUuid event chains."""

    def __init__(self, traces_dir: Path, execution_id: str, kb_version_tag: str) -> None:
        traces_dir.mkdir(parents=True, exist_ok=True)
        self.file_path = traces_dir / f"{execution_id}.jsonl"
        self.execution_id = execution_id
        self.kb_version_tag = kb_version_tag
        self._last_uuid: str | None = None

    _append_lock = Lock()

    def append(
        self, stage: str, entry_type: str, payload: dict[str, Any], *, resume: bool = False
    ) -> str:
        with self._append_lock:
            if resume and self.file_path.exists():
                lines = self.file_path.read_bytes().splitlines()
                if lines:
                    self._last_uuid = json.loads(lines[-1])["uuid"]
            return self._append_record(stage, entry_type, payload)

    def _append_record(self, stage: str, entry_type: str, payload: dict[str, Any]) -> str:
        entry_uuid = str(uuid.uuid4())
        record = {
            "uuid": entry_uuid,
            "parent_uuid": self._last_uuid,
            "execution_id": self.execution_id,
            "kb_version_tag": self.kb_version_tag,
            "stage": stage,
            "entry_type": entry_type,
            "timestamp": utc_now_iso(),
            "payload": payload,
        }
        line = json.dumps(record, ensure_ascii=False) + "\n"
        with self.file_path.open("a", encoding="utf-8") as f:
            f.write(line)
        self._last_uuid = entry_uuid
        return entry_uuid

    def finalize_sha256(self) -> str:
        if not self.file_path.exists():
            self.file_path.write_text("", encoding="utf-8")
        return compute_sha256_bytes(self.file_path.read_bytes())


def write_frozen_snapshot_file(snapshots_dir: Path, version_tag: str, payload: dict[str, Any]) -> tuple[Path, str]:
    snapshots_dir.mkdir(parents=True, exist_ok=True)
    canonical_bytes = json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2).encode("utf-8")
    digest = compute_sha256_bytes(canonical_bytes)
    target_path = snapshots_dir / f"{version_tag}.json"
    if not target_path.exists() or compute_sha256_bytes(target_path.read_bytes()) != digest:
        target_path.write_bytes(canonical_bytes)
    return target_path, digest
