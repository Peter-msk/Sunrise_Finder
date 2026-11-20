# -*- coding: utf-8 -*-
"""Safely obtain an approved update from HTTPS, localhost, or a local file."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Callable

import requests

from ..constants import REQUEST_TIMEOUT
from .checksum import verify_sha256
from .source_location import local_path_from_source
from .source_policy import is_allowed_network_url, is_placeholder_url


class DownloadError(RuntimeError):
    pass


ProgressCallback = Callable[[int, int], None]
CancelCallback = Callable[[], bool]

_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_MAX_DOWNLOAD_BYTES = 4 * 1024 * 1024 * 1024
def _allowed_url(url: str) -> bool:
    return is_allowed_network_url(url)


def _local_path(source: str) -> Path | None:
    return local_path_from_source(source)


def _validate_contract(expected_sha256: str, expected_size: int) -> str:
    digest = str(expected_sha256 or "").strip().lower()
    if not _SHA256_RE.fullmatch(digest):
        raise DownloadError("무결성 확인값이 올바르지 않습니다.")
    if expected_size and not 0 < int(expected_size) <= _MAX_DOWNLOAD_BYTES:
        raise DownloadError("업데이트 파일 크기 정보가 허용 범위를 벗어났습니다.")
    return digest


def _finalize(target: Path, partial: Path, expected_sha256: str, expected_size: int, received: int) -> Path:
    if received <= 0:
        raise DownloadError("업데이트 파일이 비어 있습니다.")
    if expected_size and received != int(expected_size):
        raise DownloadError("업데이트 파일 크기가 배포 정보와 일치하지 않습니다.")
    partial.replace(target)
    if not verify_sha256(target, expected_sha256):
        target.unlink(missing_ok=True)
        raise DownloadError("업데이트 파일의 무결성 검증에 실패했습니다.")
    return target


def _copy_local(
    source: Path,
    target: Path,
    expected_sha256: str,
    expected_size: int,
    progress_callback: ProgressCallback | None,
    cancel_callback: CancelCallback | None,
) -> Path:
    try:
        source = source.resolve(strict=True)
    except OSError as exc:
        raise DownloadError("로컬 업데이트 ZIP을 찾을 수 없습니다.") from exc
    try:
        source_size = source.stat().st_size
    except OSError as exc:
        raise DownloadError("로컬 업데이트 파일 정보를 읽을 수 없습니다.") from exc
    if not source.is_file() or not 0 < source_size <= _MAX_DOWNLOAD_BYTES:
        raise DownloadError("로컬 업데이트 파일이 올바르지 않습니다.")
    if expected_size and source_size != int(expected_size):
        raise DownloadError("로컬 업데이트 파일 크기가 배포 정보와 일치하지 않습니다.")
    try:
        same_target = source == target.resolve(strict=False)
    except (OSError, RuntimeError):
        same_target = False
    if same_target:
        if not verify_sha256(source, expected_sha256):
            raise DownloadError("로컬 업데이트 파일의 무결성 검증에 실패했습니다.")
        if progress_callback:
            progress_callback(source_size, source_size)
        return source
    partial = target.with_suffix(target.suffix + ".copying")
    partial.unlink(missing_ok=True)
    target.unlink(missing_ok=True)
    received = 0
    try:
        with source.open("rb") as src, partial.open("wb") as dst:
            while True:
                if cancel_callback and cancel_callback():
                    raise DownloadError("사용자가 업데이트 준비를 취소했습니다.")
                chunk = src.read(1024 * 1024)
                if not chunk:
                    break
                received += len(chunk)
                dst.write(chunk)
                if progress_callback:
                    progress_callback(received, source_size)
        result = _finalize(target, partial, expected_sha256, expected_size, received)
        if progress_callback:
            progress_callback(received, received)
        return result
    except Exception:
        partial.unlink(missing_ok=True)
        if target.exists() and not verify_sha256(target, expected_sha256):
            target.unlink(missing_ok=True)
        raise


def download_to_temp(
    url: str,
    target: Path,
    expected_sha256: str,
    timeout: int = REQUEST_TIMEOUT,
    *,
    expected_size: int = 0,
    progress_callback: ProgressCallback | None = None,
    cancel_callback: CancelCallback | None = None,
) -> Path:
    source = str(url or "").strip()
    digest = _validate_contract(expected_sha256, expected_size)
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)

    local = _local_path(source)
    if local is not None:
        return _copy_local(local, target, digest, expected_size, progress_callback, cancel_callback)
    if is_placeholder_url(source):
        raise DownloadError("개인용 업데이트 배포 주소가 아직 설정되지 않았습니다.")
    if not _allowed_url(source):
        raise DownloadError("다운로드 주소가 올바르지 않습니다.")

    partial = target.with_suffix(target.suffix + ".download")
    partial.unlink(missing_ok=True)
    target.unlink(missing_ok=True)
    received = 0
    total = max(0, int(expected_size or 0))
    try:
        with requests.Session() as session:
            with session.get(
                source,
                stream=True,
                timeout=(min(10, timeout), max(30, timeout)),
                headers={"User-Agent": "Sunrise-Finder-Updater"},
            ) as response:
                response.raise_for_status()
                if not _allowed_url(str(response.url or source)):
                    raise DownloadError("안전하지 않은 주소로 이동되어 다운로드를 중단했습니다.")
                try:
                    header_total = int(response.headers.get("Content-Length") or 0)
                except (TypeError, ValueError):
                    header_total = 0
                if header_total > _MAX_DOWNLOAD_BYTES:
                    raise DownloadError("업데이트 파일이 허용된 최대 크기를 초과합니다.")
                if expected_size and header_total and header_total != int(expected_size):
                    raise DownloadError("서버 파일 크기가 배포 정보와 일치하지 않습니다.")
                if header_total > 0:
                    total = header_total
                with partial.open("wb") as stream:
                    for chunk in response.iter_content(chunk_size=1024 * 1024):
                        if cancel_callback and cancel_callback():
                            raise DownloadError("사용자가 업데이트 다운로드를 취소했습니다.")
                        if not chunk:
                            continue
                        received += len(chunk)
                        if received > _MAX_DOWNLOAD_BYTES:
                            raise DownloadError("업데이트 파일이 허용된 최대 크기를 초과합니다.")
                        stream.write(chunk)
                        if progress_callback:
                            progress_callback(received, total)
        result = _finalize(target, partial, digest, expected_size, received)
        if progress_callback:
            progress_callback(received, total or received)
        return result
    except Exception:
        partial.unlink(missing_ok=True)
        if target.exists() and not verify_sha256(target, digest):
            target.unlink(missing_ok=True)
        raise
