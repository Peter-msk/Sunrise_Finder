# -*- coding: utf-8 -*-
"""Central rotating application log with secret masking."""
from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

from ..security.sanitizer import redact_text
from ..utils.paths import user_data_dir


class _SanitizingFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        text = super().format(record)
        return redact_text(text)


def configure_logging(level: int = logging.INFO) -> Path:
    log_dir = user_data_dir() / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / "Sunrise_Finder.log"
    root = logging.getLogger("sunrise_finder")
    root.setLevel(level)
    if not any(isinstance(handler, RotatingFileHandler) for handler in root.handlers):
        handler = RotatingFileHandler(
            log_path,
            maxBytes=5 * 1024 * 1024,
            backupCount=5,
            encoding="utf-8",
        )
        handler.setFormatter(_SanitizingFormatter("%(asctime)s | %(levelname)s | %(name)s | %(message)s"))
        root.addHandler(handler)
    return log_path


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(f"sunrise_finder.{name}")
