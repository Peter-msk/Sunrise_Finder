# -*- coding: utf-8 -*-
"""Sunrise Finder 보안 마스킹/로그 정리 유틸리티.

공통 개발표준 v1.0 FINAL 기준:
- API 키/토큰/서비스키 원문을 UI, 로그, 진단파일에 남기지 않는다.
- 사용자 PC 경로는 필요한 경우 표시하되, 민감도가 높은 홈 경로는 축약한다.
- traceback/예외 문자열에 URL query로 포함된 key/serviceKey/confmKey 등을 마스킹한다.
"""
from __future__ import annotations

import os
import re
import threading
from pathlib import Path
from typing import Any, Mapping

SECRET_FIELD_RE = re.compile(
    r"(?i)(serviceKey|confmKey|appKey|api[_-]?key|rest[_-]?api[_-]?key|javascript[_-]?key|access[_-]?token|refresh[_-]?token|authorization|password|secret)"
)
QUERY_SECRET_RE = re.compile(
    r"(?i)([?&](?:serviceKey|confmKey|appKey|api[_-]?key|key|access[_-]?token|refresh[_-]?token|password|secret)=)([^&\s]+)"
)
ASSIGN_SECRET_RE = re.compile(
    r"(?im)^\s*([A-Z0-9_\-]*(?:API_KEY|APP_KEY|SERVICE_KEY|TOKEN|PASSWORD|SECRET|CONFMKEY|KEY)[A-Z0-9_\-]*)\s*[:=]\s*([^\r\n]+)"
)
HEADER_SECRET_RE = re.compile(r"(?i)(Authorization\s*[:=]\s*)(Bearer\s+|KakaoAK\s+)?([^,;\s]+)")
COOKIE_HEADER_RE = re.compile(r"(?im)(^\s*(?:Set-)?Cookie\s*[:=]\s*)([^\r\n]+)")
SESSION_VALUE_RE = re.compile(r"(?i)(\b(?:JSESSIONID|SESSIONID|PHPSESSID|ASPSESSIONID[A-Z0-9]*|SID)\s*=\s*)([^;,&\s]+)")
VWORLD_WMTS_PATH_KEY_RE = re.compile(
    r"(?i)((?:https?://api\.vworld\.kr)?/req/wmts/(?:1\.0\.0/)?)([^/\s?#]+)"
)

_REGISTERED_SECRET_LOCK = threading.RLock()
_REGISTERED_SECRET_VALUES: tuple[str, ...] = ()


def register_secret_values(values) -> None:
    """Register runtime secrets so even bare values are removed from logs."""
    global _REGISTERED_SECRET_VALUES
    cleaned = {str(value) for value in values if value and len(str(value)) >= 8}
    with _REGISTERED_SECRET_LOCK:
        _REGISTERED_SECRET_VALUES = tuple(sorted(cleaned, key=len, reverse=True))


def _redact_registered_values(text: str) -> str:
    with _REGISTERED_SECRET_LOCK:
        values = _REGISTERED_SECRET_VALUES
    for secret in values:
        if secret in text:
            text = text.replace(secret, "[REDACTED]")
    return text


def mask_secret(value: Any) -> str:
    text = "" if value is None else str(value)
    if not text:
        return ""
    if len(text) <= 8:
        return "***"
    return text[:4] + "*" * max(4, min(len(text) - 8, 24)) + text[-4:]


def redact_text(value: Any) -> str:
    text = "" if value is None else str(value)
    if not text:
        return ""
    text = QUERY_SECRET_RE.sub(lambda m: m.group(1) + "[REDACTED]", text)
    text = VWORLD_WMTS_PATH_KEY_RE.sub(lambda m: m.group(1) + "[REDACTED]", text)
    text = ASSIGN_SECRET_RE.sub(lambda m: f"{m.group(1)}={mask_secret(m.group(2).strip().strip(chr(34)).strip(chr(39)))}", text)
    text = HEADER_SECRET_RE.sub(lambda m: m.group(1) + (m.group(2) or "") + "[REDACTED]", text)
    # Cookie 헤더 전체와 흔한 웹 세션 식별자는 진단/예외 문자열 어디에 있든 제거한다.
    text = COOKIE_HEADER_RE.sub(lambda m: m.group(1) + "[REDACTED]", text)
    text = SESSION_VALUE_RE.sub(lambda m: m.group(1) + "[REDACTED]", text)
    return _redact_registered_values(text)


def sanitize_mapping(data: Mapping[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in data.items():
        if SECRET_FIELD_RE.search(str(key)):
            out[str(key)] = mask_secret(value)
        elif isinstance(value, Mapping):
            out[str(key)] = sanitize_mapping(value)
        else:
            out[str(key)] = redact_text(value)
    return out


def anonymize_path(path: Any) -> str:
    text = "" if path is None else str(path)
    if not text:
        return ""
    try:
        home = str(Path.home())
        if home and text.lower().startswith(home.lower()):
            text = "%USERPROFILE%" + text[len(home):]
    except Exception:
        pass
    userprofile = os.environ.get("USERPROFILE", "")
    if userprofile and text.lower().startswith(userprofile.lower()):
        text = "%USERPROFILE%" + text[len(userprofile):]
    return redact_text(text)


def safe_exception_message(exc: BaseException | str) -> str:
    return redact_text(str(exc))
