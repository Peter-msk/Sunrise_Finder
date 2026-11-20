# -*- coding: utf-8 -*-
"""Persistent, bounded activity history shared by workflow tabs."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from threading import RLock
from typing import Any, Dict, List

from ..security.sanitizer import anonymize_path, redact_text
from ..utils.paths import user_data_dir

MAX_ENTRIES = 200
PERSISTED_ENTRIES = 120


class ActivityLog:
    def __init__(self, path: Path | None = None) -> None:
        self._lock = RLock()
        self.path = Path(path) if path else user_data_dir() / "logs" / "activity.jsonl"
        self.entries: List[Dict[str, Any]] = []
        self._load_recent()

    def _load_recent(self) -> None:
        try:
            if not self.path.exists():
                return
            rows: list[dict[str, Any]] = []
            for line in self.path.read_text(encoding="utf-8").splitlines()[-PERSISTED_ENTRIES:]:
                try:
                    item = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(item, dict):
                    rows.append(item)
            self.entries = rows[-MAX_ENTRIES:]
        except OSError:
            self.entries = []

    @staticmethod
    def _sanitize_detail(detail: str) -> str:
        # Activity history is user-visible but persistent. Redact credentials and
        # collapse the current user's home prefix while keeping useful filenames.
        return anonymize_path(redact_text(detail))[:1200]

    def add(self, action_type: str, detail: str, user: str = "user") -> None:
        entry = {
            "시각": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "작업유형": redact_text(action_type)[:120],
            "작업내용": self._sanitize_detail(detail),
            "사용자": redact_text(user)[:80],
        }
        with self._lock:
            self.entries.append(entry)
            if len(self.entries) > MAX_ENTRIES:
                self.entries = self.entries[-MAX_ENTRIES:]
            self._append(entry)

    def _append(self, entry: dict[str, Any]) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
            # Periodic compaction prevents unbounded growth across long-lived installs.
            if self.path.stat().st_size > 512 * 1024:
                compact = self.entries[-PERSISTED_ENTRIES:]
                temp = self.path.with_name(".activity.jsonl.writing")
                temp.write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in compact), encoding="utf-8")
                temp.replace(self.path)
        except OSError:
            # Activity logging must not break the user's primary operation.
            return

    def recent(self, n: int = 20) -> List[Dict[str, Any]]:
        with self._lock:
            return list(reversed(self.entries[-max(1, int(n)):]))
