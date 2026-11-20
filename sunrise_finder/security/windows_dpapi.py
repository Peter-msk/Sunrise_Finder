# -*- coding: utf-8 -*-
"""Windows 사용자 계정 범위 DPAPI 기반 API 키 저장소.

소스/배포물에 비밀정보를 넣지 않고, Windows 사용자의 현재 계정으로만
복호화 가능한 blob을 %LOCALAPPDATA% 사용자 데이터 영역에 보관한다.
비 Windows 환경에서는 명시적으로 사용 불가를 반환한다.
"""
from __future__ import annotations

import ctypes
import json
import os
import sys
from ctypes import wintypes
from pathlib import Path
from typing import Mapping

from ..utils.paths import user_data_dir

_STORE_FILENAME = "api_keys.dpapi"
_DESCRIPTION = "Sunrise Finder API Keys"


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_byte))]


def is_available() -> bool:
    return bool(sys.platform.startswith("win") and hasattr(ctypes, "windll"))


def store_path() -> Path:
    return user_data_dir() / "security" / _STORE_FILENAME


def _blob_from_bytes(data: bytes) -> tuple[_DATA_BLOB, object]:
    if not data:
        data = b"{}"
    buffer = ctypes.create_string_buffer(data, len(data))
    blob = _DATA_BLOB(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_byte)))
    return blob, buffer


def _protect(data: bytes) -> bytes:
    if not is_available():
        raise RuntimeError("Windows DPAPI는 Windows에서만 사용할 수 있습니다.")
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    in_blob, _buffer = _blob_from_bytes(data)
    out_blob = _DATA_BLOB()
    ok = crypt32.CryptProtectData(
        ctypes.byref(in_blob), _DESCRIPTION, None, None, None, 0,
        ctypes.byref(out_blob),
    )
    if not ok:
        raise ctypes.WinError()
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        if out_blob.pbData:
            kernel32.LocalFree(out_blob.pbData)


def _unprotect(data: bytes) -> bytes:
    if not is_available():
        raise RuntimeError("Windows DPAPI는 Windows에서만 사용할 수 있습니다.")
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    in_blob, _buffer = _blob_from_bytes(data)
    out_blob = _DATA_BLOB()
    description = wintypes.LPWSTR()
    ok = crypt32.CryptUnprotectData(
        ctypes.byref(in_blob), ctypes.byref(description), None, None, None, 0,
        ctypes.byref(out_blob),
    )
    if not ok:
        raise ctypes.WinError()
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        if out_blob.pbData:
            kernel32.LocalFree(out_blob.pbData)
        if description:
            kernel32.LocalFree(description)


def save_key_map(values: Mapping[str, str]) -> Path:
    """비어 있지 않은 키/도메인 값을 현재 Windows 계정 DPAPI로 저장한다."""
    clean = {str(k): str(v).strip() for k, v in values.items() if str(v).strip()}
    payload = json.dumps(clean, ensure_ascii=False, sort_keys=True).encode("utf-8")
    encrypted = _protect(payload)
    path = store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".writing")
    with temp.open("wb") as fp:
        fp.write(encrypted)
        fp.flush()
        os.fsync(fp.fileno())
    os.replace(temp, path)
    return path


def load_key_map() -> dict[str, str]:
    if not is_available():
        return {}
    path = store_path()
    if not path.exists() or not path.is_file():
        return {}
    try:
        raw = _unprotect(path.read_bytes())
        parsed = json.loads(raw.decode("utf-8"))
    except Exception:
        return {}
    if not isinstance(parsed, dict):
        return {}
    return {str(k): str(v).strip() for k, v in parsed.items() if str(v).strip()}


def clear_store() -> bool:
    path = store_path()
    if not path.exists():
        return False
    path.unlink()
    return True
