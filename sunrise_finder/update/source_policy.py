# -*- coding: utf-8 -*-
"""Private update-endpoint policy and user-safe error formatting."""
from __future__ import annotations

from urllib.parse import urlparse

import requests

_PLACEHOLDER_HOSTS = {
    "private.invalid",
    "example.invalid",
    "updates.invalid",
}
_PLACEHOLDER_SUFFIXES = (".invalid",)
_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}


def hostname(value: str) -> str:
    return (urlparse(str(value or "").strip()).hostname or "").strip().lower().rstrip(".")


def is_placeholder_url(value: str) -> bool:
    host = hostname(value)
    return bool(host) and (host in _PLACEHOLDER_HOSTS or host.endswith(_PLACEHOLDER_SUFFIXES))


def is_allowed_network_url(value: str) -> bool:
    parsed = urlparse(str(value or "").strip())
    host = (parsed.hostname or "").lower()
    if not host or parsed.username or parsed.password or is_placeholder_url(value):
        return False
    if parsed.scheme.lower() == "https":
        return True
    return parsed.scheme.lower() == "http" and host in _LOCAL_HOSTS


def is_configured_download_url(value: str) -> bool:
    return is_allowed_network_url(value)


def friendly_endpoint_error(exc: BaseException | str, *, subject: str) -> str:
    text = str(exc or "").strip()
    lowered = text.lower()
    if any(token in text for token in ("배포 주소가 아직 설정", "서버가 설정되지 않았", "자동 업데이트를 사용할 수 없습니다")):
        return text
    if "private.invalid" in lowered or ".invalid" in lowered:
        return f"{subject} 배포 주소가 아직 설정되지 않았습니다. 실제 개인용 HTTPS 주소를 등록한 뒤 다시 시도하세요."
    if isinstance(exc, requests.Timeout) or "timed out" in lowered or "timeout" in lowered:
        return f"{subject} 서버 응답 시간이 초과되었습니다. 네트워크 연결을 확인한 뒤 다시 시도하세요."
    if isinstance(exc, requests.RequestException) or any(token in lowered for token in (
        "nameresolutionerror", "name or service not known", "getaddrinfo failed",
        "connectionpool", "max retries exceeded", "connection refused",
    )):
        return f"{subject} 서버에 연결하지 못했습니다. 네트워크 연결 또는 개인용 배포 주소 설정을 확인하세요."
    if text:
        return f"{subject} 처리 중 오류가 발생했습니다. 설정과 배포 파일을 확인하세요."
    return f"{subject} 처리 중 오류가 발생했습니다."
