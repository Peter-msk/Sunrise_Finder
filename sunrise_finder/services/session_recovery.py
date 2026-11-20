# -*- coding: utf-8 -*-
"""Crash/session marker used to offer project recovery after an unclean exit."""
from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any

from ..security.sanitizer import anonymize_path, redact_text
from ..utils.paths import user_data_dir
from .atomic_io import atomic_write_json, valid_json
from .logging_service import get_logger

logger = get_logger("session_recovery")


class SessionRecovery:
    @staticmethod
    def marker_path() -> Path:
        return user_data_dir() / "session" / "active_session.json"

    @classmethod
    def begin(cls, version: str) -> bool:
        """Return True when the previous run left a valid active marker."""
        path = cls.marker_path()
        unclean = bool(path.exists() and valid_json(path))
        payload = {
            "pid": os.getpid(),
            "version": str(version),
            "started_at": datetime.now().isoformat(timespec="seconds"),
            "last_tab": "",
            "project": "",
            "last_error_code": "",
            "last_error_feature": "",
        }
        try:
            atomic_write_json(path, payload, keep_previous=False)
        except Exception as exc:
            logger.warning("세션 마커 기록 실패: %s", type(exc).__name__)
        return unclean

    @classmethod
    def _read(cls) -> dict[str, Any]:
        path = cls.marker_path()
        if not valid_json(path):
            return {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, UnicodeError, json.JSONDecodeError):
            return {}

    @classmethod
    def update_context(cls, *, tab: str | None = None, project: str | Path | None = None) -> None:
        path = cls.marker_path()
        payload = cls._read()
        if not payload:
            return
        if tab is not None:
            payload["last_tab"] = redact_text(tab)[:160]
        if project is not None:
            payload["project"] = anonymize_path(project)[:700]
        payload["updated_at"] = datetime.now().isoformat(timespec="seconds")
        try:
            atomic_write_json(path, payload, keep_previous=False)
        except Exception as exc:
            logger.debug("세션 context 기록 실패: %s", type(exc).__name__)

    @classmethod
    def record_error(cls, error_code: str, feature: str = "") -> None:
        path = cls.marker_path()
        payload = cls._read()
        if not payload:
            return
        payload["last_error_code"] = redact_text(error_code)[:120]
        payload["last_error_feature"] = redact_text(feature)[:160]
        payload["updated_at"] = datetime.now().isoformat(timespec="seconds")
        try:
            atomic_write_json(path, payload, keep_previous=False)
        except Exception as exc:
            logger.debug("세션 error context 기록 실패: %s", type(exc).__name__)

    @classmethod
    def previous_context(cls) -> dict[str, Any]:
        """Read the current marker before begin() overwrites it (test/support helper)."""
        return cls._read()

    @classmethod
    def end_clean(cls) -> None:
        path = cls.marker_path()
        try:
            path.unlink(missing_ok=True)
        except OSError as exc:
            logger.warning("세션 마커 정리 실패: %s", type(exc).__name__)
