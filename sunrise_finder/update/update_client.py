# -*- coding: utf-8 -*-
"""latest.json 조회 클라이언트.

프로그램 시작 시에는 조회만 수행할 수 있으며 다운로드나 교체는 하지 않는다.
실제 업데이트는 사용자가 명시적으로 승인한 뒤 별도 단계에서 진행한다.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import requests

from ..constants import DEFAULT_UPDATE_INFO_URL, REQUEST_TIMEOUT, UPDATE_INFO_ENV_NAME
from ..utils.paths import candidate_dirs
from .schema import LatestRelease, ReleaseSchemaError, validate_latest_payload
from .source_location import local_path_from_source
from .source_policy import friendly_endpoint_error, is_allowed_network_url, is_placeholder_url


class UpdateClientError(RuntimeError):
    pass


def _read_text_from_source(source: str, timeout: int = REQUEST_TIMEOUT) -> str:
    source = str(source or "").strip()
    if not source:
        raise UpdateClientError("업데이트 정보 위치가 설정되어 있지 않습니다.")
    local = local_path_from_source(source)
    if local is not None:
        return local.read_text(encoding="utf-8-sig")
    if not is_allowed_network_url(source):
        raise UpdateClientError("업데이트 정보 위치는 HTTPS, localhost 또는 로컬 파일이어야 합니다.")
    with requests.Session() as session:
        response = session.get(source, timeout=timeout, headers={"User-Agent": "Sunrise-Finder-Update-Check"})
        response.raise_for_status()
        if not is_allowed_network_url(str(response.url or source)):
            raise UpdateClientError("안전하지 않은 주소로 이동되어 업데이트 정보 조회를 중단했습니다.")
        response.encoding = response.encoding or "utf-8"
        return response.text


def _find_packaged_fallback() -> str:
    """실행형 폴더와 개발 도구 실행경로 모두에서 내장 latest.json을 찾는다."""
    for folder in candidate_dirs():
        path = Path(folder) / "latest.json"
        if path.is_file():
            return str(path)
    return ""


def resolve_update_info_url() -> str:
    """명시적 환경변수 > 안전한 제품 기본값 > 실행파일 옆 latest.json 순서로 결정한다."""
    env_value = os.environ.get(UPDATE_INFO_ENV_NAME, "").strip()
    if env_value and not is_placeholder_url(env_value):
        return env_value
    if DEFAULT_UPDATE_INFO_URL and not is_placeholder_url(DEFAULT_UPDATE_INFO_URL):
        return DEFAULT_UPDATE_INFO_URL
    return _find_packaged_fallback()


class UpdateClient:
    def __init__(self, source: str | None = None, timeout: int = REQUEST_TIMEOUT):
        self.source = source if source is not None else resolve_update_info_url()
        self.timeout = timeout
        self.last_source = ""

    def fetch_latest(self) -> LatestRelease:
        sources = [str(self.source or "").strip()]
        local = _find_packaged_fallback()
        if local and local not in sources:
            sources.append(local)
        last_error: Exception | None = None
        attempted = False
        for source in [item for item in sources if item]:
            if is_placeholder_url(source):
                last_error = UpdateClientError("개인용 업데이트 배포 주소가 아직 설정되지 않았습니다.")
                continue
            attempted = True
            try:
                text = _read_text_from_source(source, self.timeout)
                data = json.loads(text)
                release = validate_latest_payload(data)
                self.last_source = source
                return release
            except (OSError, requests.RequestException, json.JSONDecodeError, ReleaseSchemaError, UpdateClientError) as exc:
                last_error = exc
                continue
        if isinstance(last_error, json.JSONDecodeError):
            raise UpdateClientError("내장 latest.json 형식이 올바르지 않습니다.") from last_error
        if not attempted and last_error is None:
            raise UpdateClientError("개인용 업데이트 서버가 설정되지 않았습니다. 현재 설치본은 수동 배포 방식입니다.")
        raise UpdateClientError(friendly_endpoint_error(last_error or "", subject="업데이트 정보")) from last_error
