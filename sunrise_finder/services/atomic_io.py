# -*- coding: utf-8 -*-
"""Atomic text/JSON writes with one-generation rollback support."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Callable

from .errors import ProjectStorageError


Validator = Callable[[Path], None]


def _fsync_directory(path: Path) -> None:
    if os.name == "nt":
        return
    try:
        fd = os.open(str(path), os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        pass


def atomic_write_text(path: Path, text: str, *, encoding: str = "utf-8", validator: Validator | None = None, keep_previous: bool = True) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.writing")
    previous = path.with_name(path.name + ".previous")
    try:
        with temp.open("w", encoding=encoding, newline="") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        if validator is not None:
            validator(temp)
        if keep_previous and path.exists():
            previous_temp = previous.with_name(f".{previous.name}.writing")
            with path.open("rb") as src, previous_temp.open("wb") as dst:
                while True:
                    chunk = src.read(1024 * 1024)
                    if not chunk:
                        break
                    dst.write(chunk)
                dst.flush()
                os.fsync(dst.fileno())
            os.replace(previous_temp, previous)
        os.replace(temp, path)
        _fsync_directory(path.parent)
        return path
    except Exception as exc:
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass
        raise ProjectStorageError(
            f"'{path.name}' 저장에 실패했습니다. 기존 정상본은 유지했습니다.",
            detail=f"{type(exc).__name__}: {exc}",
            feature="atomic_write",
        ) from exc


def atomic_write_json(path: Path, payload: Any, *, indent: int = 2, keep_previous: bool = True) -> Path:
    text = json.dumps(payload, ensure_ascii=False, indent=indent) + "\n"

    def validate(candidate: Path) -> None:
        json.loads(candidate.read_text(encoding="utf-8"))

    return atomic_write_text(path, text, validator=validate, keep_previous=keep_previous)


def valid_json(path: Path) -> bool:
    try:
        json.loads(Path(path).read_text(encoding="utf-8"))
        return True
    except (OSError, UnicodeError, json.JSONDecodeError):
        return False
