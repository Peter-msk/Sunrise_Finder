# -*- coding: utf-8 -*-
"""Sunrise Group latest.json 스키마 검증 및 정규화."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from .source_location import is_windows_absolute_path, local_path_from_source, source_file_name
from .source_policy import is_allowed_network_url, is_placeholder_url

_ALLOWED_DISTRIBUTIONS = {"executable"}
_ALLOWED_PACKAGE_KINDS = {"onefile", "portable_zip", "onedir_zip", "folder_package"}
_ALLOWED_UPDATE_MODES = {"user_approved_self_replace"}
_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")


class ReleaseSchemaError(ValueError):
    pass


@dataclass(frozen=True)
class LatestRelease:
    schema_version: str
    app_id: str
    app_name: str
    channel: str
    latest_version: str
    latest_version_display: str
    release_code_name: str
    release_date: str
    distribution_class: str
    package_kind: str
    update_mode: str
    requires_permanent_updater: bool
    download_url: str
    download_file_name: str
    sha256: str
    file_size_bytes: int
    release_notes_url: str
    notice_url: str
    is_critical: bool
    is_security_update: bool
    force_update: bool
    minimum_supported_version: str
    publisher: str

    @property
    def is_zip_package(self) -> bool:
        return self.package_kind in {"portable_zip", "onedir_zip", "folder_package"}

    @property
    def is_onefile(self) -> bool:
        return self.package_kind == "onefile"


def _text(data: dict[str, Any], key: str, default: str = "") -> str:
    return str(data.get(key, default) or default).strip()


def _boolean(data: dict[str, Any], key: str, default: bool = False) -> bool:
    value = data.get(key, default)
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "y", "on"}
    return bool(value)


def _safe_file_name(value: str) -> str:
    return source_file_name(value)


def _validate_optional_url(value: str, field_name: str) -> None:
    if not value:
        return
    if is_placeholder_url(value):
        raise ReleaseSchemaError(f"{field_name}에 자리표시자 .invalid 주소를 사용할 수 없습니다.")
    local = local_path_from_source(value)
    if local is not None:
        if is_windows_absolute_path(value) or str(value).lower().startswith("file:") or local.expanduser().exists():
            return
        raise ReleaseSchemaError(f"{field_name}의 로컬 경로를 찾을 수 없습니다.")
    if is_allowed_network_url(value):
        return
    raise ReleaseSchemaError(f"{field_name}은 HTTPS, localhost 또는 유효한 로컬 경로여야 합니다.")


def validate_latest_payload(data: dict[str, Any], *, expected_app_id: str = "sunrise_finder") -> LatestRelease:
    if not isinstance(data, dict):
        raise ReleaseSchemaError("latest.json 최상위 형식은 object여야 합니다.")

    app_id = _text(data, "app_id")
    if expected_app_id and app_id and app_id != expected_app_id:
        raise ReleaseSchemaError("다른 프로그램의 업데이트 정보입니다.")

    latest_version = _text(data, "latest_version") or _text(data, "version")
    if not latest_version:
        raise ReleaseSchemaError("latest_version 값이 없습니다.")

    distribution_class = _text(data, "distribution_class", "executable")
    if distribution_class not in _ALLOWED_DISTRIBUTIONS:
        raise ReleaseSchemaError("Sunrise Finder는 실행형 업데이트만 지원합니다.")

    package_kind = _text(data, "package_kind", "onedir_zip")
    if package_kind not in _ALLOWED_PACKAGE_KINDS:
        raise ReleaseSchemaError(f"지원하지 않는 package_kind입니다: {package_kind}")

    update_mode = _text(data, "update_mode", "user_approved_self_replace")
    if update_mode not in _ALLOWED_UPDATE_MODES:
        raise ReleaseSchemaError("사용자 승인 자동교체 방식만 허용됩니다.")

    requires_permanent_updater = _boolean(data, "requires_permanent_updater", False)
    if requires_permanent_updater:
        raise ReleaseSchemaError("실행형에는 영구 updater를 사용할 수 없습니다.")

    download_url = _text(data, "download_url") or _text(data, "artifact_url")
    release_notes_url = _text(data, "release_notes_url")
    notice_url = _text(data, "notice_url")
    _validate_optional_url(download_url, "download_url")
    _validate_optional_url(release_notes_url, "release_notes_url")
    _validate_optional_url(notice_url, "notice_url")

    sha256 = (_text(data, "sha256") or _text(data, "artifact_sha256")).lower()
    if sha256 and not _SHA256_RE.fullmatch(sha256):
        raise ReleaseSchemaError("sha256 값은 64자리 16진수여야 합니다.")

    download_file_name = _safe_file_name(_text(data, "download_file_name") or _text(data, "artifact_name"))
    if not download_file_name and download_url:
        download_file_name = source_file_name(download_url)
    if download_url and not sha256:
        raise ReleaseSchemaError("다운로드가 등록된 릴리즈에는 SHA256 값이 필요합니다.")
    if download_url and not download_file_name:
        raise ReleaseSchemaError("다운로드 파일명이 필요합니다.")
    if download_url and package_kind == "onefile" and not download_file_name.lower().endswith(".exe"):
        raise ReleaseSchemaError("단일 실행파일 업데이트는 .exe 파일이어야 합니다.")
    if download_url and package_kind in {"portable_zip", "onedir_zip", "folder_package"} and not download_file_name.lower().endswith(".zip"):
        raise ReleaseSchemaError("폴더형 실행 패키지는 .zip 파일이어야 합니다.")

    try:
        file_size_bytes = max(0, int(data.get("file_size_bytes") or 0))
    except (TypeError, ValueError):
        raise ReleaseSchemaError("file_size_bytes는 0 이상의 정수여야 합니다.") from None

    return LatestRelease(
        schema_version=_text(data, "schema_version", "1.0"),
        app_id=app_id or expected_app_id,
        app_name=_text(data, "app_name", "Sunrise Finder"),
        channel=_text(data, "channel", "stable"),
        latest_version=latest_version,
        latest_version_display=_text(data, "latest_version_display", f"v{latest_version.lstrip('vV')}"),
        release_code_name=_text(data, "release_code_name"),
        release_date=_text(data, "release_date"),
        distribution_class=distribution_class,
        package_kind=package_kind,
        update_mode=update_mode,
        requires_permanent_updater=False,
        download_url=download_url,
        download_file_name=download_file_name,
        sha256=sha256,
        file_size_bytes=file_size_bytes,
        release_notes_url=release_notes_url,
        notice_url=notice_url,
        is_critical=_boolean(data, "is_critical"),
        is_security_update=_boolean(data, "is_security_update"),
        force_update=_boolean(data, "force_update"),
        minimum_supported_version=_text(data, "minimum_supported_version"),
        publisher=_text(data, "publisher", "Sunrise Group"),
    )
