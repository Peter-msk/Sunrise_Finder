# -*- coding: utf-8 -*-
"""Sunrise Group 표준 notice.txt 조회·파싱 클라이언트."""
from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass
from pathlib import Path

import requests

from ..constants import APP_VERSION, DEFAULT_NOTICE_INFO_URL, NOTICE_INFO_ENV_NAME, REQUEST_TIMEOUT
from ..utils.paths import candidate_dirs
from .source_location import local_path_from_source
from .source_policy import friendly_endpoint_error, is_allowed_network_url, is_placeholder_url


class NoticeClientError(RuntimeError):
    pass


@dataclass(frozen=True)
class NoticeDocument:
    source: str
    raw_text: str
    body: str
    signature: str
    notice_id: str = ""
    title: str = "공지사항"
    date: str = ""
    level: str = "info"
    target_app: str = "all"
    target_version: str = "all"
    show_once: bool = True

    @property
    def text(self) -> str:
        """구버전 호출부 호환용."""
        return self.raw_text

    def applies_to(self, app_id: str = "sunrise_finder", version: str = APP_VERSION) -> bool:
        target_app = self.target_app.strip().lower()
        target_version = self.target_version.strip().lower()
        app_ok = target_app in {"", "all", app_id.lower(), "sunrise finder", "sunrise_finder"}
        version_ok = target_version in {"", "all", version.lower(), f"v{version}".lower()}
        return app_ok and version_ok


def _read_text_from_source(source: str, timeout: int = REQUEST_TIMEOUT) -> str:
    source = str(source or "").strip()
    if not source:
        raise NoticeClientError("공지사항 위치가 설정되어 있지 않습니다.")
    local = local_path_from_source(source)
    if local is not None:
        return local.read_text(encoding="utf-8-sig")
    if not is_allowed_network_url(source):
        raise NoticeClientError("공지사항 위치는 HTTPS, localhost 또는 로컬 파일이어야 합니다.")
    with requests.Session() as session:
        response = session.get(source, timeout=timeout, headers={"User-Agent": "Sunrise-Finder-Notice-Check"})
        response.raise_for_status()
        if not is_allowed_network_url(str(response.url or source)):
            raise NoticeClientError("안전하지 않은 주소로 이동되어 공지사항 조회를 중단했습니다.")
        response.encoding = response.encoding or "utf-8"
        return response.text


def _find_packaged_fallback() -> str:
    """실행형 폴더와 개발 도구 실행경로 모두에서 내장 notice.txt을 찾는다."""
    for folder in candidate_dirs():
        path = Path(folder) / "notice.txt"
        if path.is_file():
            return str(path)
    return ""


def resolve_notice_info_url() -> str:
    env_value = os.environ.get(NOTICE_INFO_ENV_NAME, "").strip()
    if env_value and not is_placeholder_url(env_value):
        return env_value
    if DEFAULT_NOTICE_INFO_URL and not is_placeholder_url(DEFAULT_NOTICE_INFO_URL):
        return DEFAULT_NOTICE_INFO_URL
    return _find_packaged_fallback()


def _parse_notice(text: str, source: str) -> NoticeDocument:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    header: dict[str, str] = {}
    body_lines: list[str] = []
    in_body = False
    for line in normalized.split("\n"):
        stripped = line.strip()
        if not in_body:
            if not stripped:
                in_body = True
                continue
            if stripped.lower() == "[sunrise notice]":
                continue
            if "=" in line:
                key, value = line.split("=", 1)
                header[key.strip().upper()] = value.strip()
                continue
            in_body = True
        if in_body:
            body_lines.append(line)
    body = "\n".join(body_lines).strip()
    if not body:
        # 구형 한 줄 공지도 사용자에게 계속 보이도록 본문으로 취급한다.
        metadata_tokens = {"ID", "TITLE", "DATE", "LEVEL", "TARGET_APP", "TARGET_VERSION", "SHOW_ONCE"}
        if not any(key in header for key in metadata_tokens):
            body = normalized
    signature = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
    show_once = header.get("SHOW_ONCE", "true").strip().lower() not in {"0", "false", "no", "off"}
    return NoticeDocument(
        source=source,
        raw_text=normalized,
        body=body,
        signature=signature,
        notice_id=header.get("ID", ""),
        title=header.get("TITLE", "공지사항") or "공지사항",
        date=header.get("DATE", ""),
        level=(header.get("LEVEL", "info") or "info").lower(),
        target_app=header.get("TARGET_APP", "all") or "all",
        target_version=header.get("TARGET_VERSION", "all") or "all",
        show_once=show_once,
    )


class NoticeClient:
    def __init__(self, source: str | None = None, timeout: int = REQUEST_TIMEOUT):
        self.source = source if source is not None else resolve_notice_info_url()
        self.timeout = timeout

    def fetch_notice(self) -> NoticeDocument:
        sources = [str(self.source or "").strip()]
        local = _find_packaged_fallback()
        if local and local not in sources:
            sources.append(local)
        last_error: Exception | None = None
        attempted = False
        for source in [item for item in sources if item]:
            if is_placeholder_url(source):
                last_error = NoticeClientError("개인용 공지 배포 주소가 아직 설정되지 않았습니다.")
                continue
            attempted = True
            try:
                return _parse_notice(_read_text_from_source(source, self.timeout), source)
            except (OSError, requests.RequestException, NoticeClientError) as exc:
                last_error = exc
                continue
        if not attempted and last_error is None:
            raise NoticeClientError("내장 공지사항이 없고 개인용 공지 서버도 설정되지 않았습니다.")
        raise NoticeClientError(friendly_endpoint_error(last_error or "", subject="공지사항")) from last_error
