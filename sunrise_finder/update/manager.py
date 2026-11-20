# -*- coding: utf-8 -*-
"""Sunrise Finder 업데이트·공지사항 고수준 관리 계층."""
from __future__ import annotations

import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from ..constants import APP_FILE_BASENAME, APP_VERSION
from ..utils.paths import app_base_dir
from .downloader import download_to_temp
from .executable_replace import current_executable_path, is_frozen_executable, launch_replacement_and_exit
from .notice_client import NoticeClient, NoticeDocument
from .package_replace import PreparedPortablePackage, launch_portable_replacement, prepare_portable_package
from .local_artifact import resolve_local_artifact
from .schema import LatestRelease
from .source_policy import friendly_endpoint_error, is_configured_download_url
from .update_client import UpdateClient
from .versioning import is_newer_version


@dataclass(frozen=True)
class UpdateCheckResult:
    ok: bool
    message: str
    latest: LatestRelease | None = None
    update_available: bool = False
    local_artifact: str = ""

    @property
    def install_source_available(self) -> bool:
        if not self.latest or not self.latest.sha256:
            return False
        return bool(is_configured_download_url(self.latest.download_url) or self.local_artifact)

    @property
    def latest_version(self) -> str:
        return self.latest.latest_version if self.latest else ""


@dataclass(frozen=True)
class NoticeResult:
    ok: bool
    message: str
    notice: NoticeDocument | None = None


@dataclass(frozen=True)
class CombinedCheckResult:
    update: UpdateCheckResult
    notice: NoticeResult


class UpdateManager:
    """조회와 실행을 분리해 자동 다운로드를 구조적으로 방지한다."""

    def __init__(
        self,
        current_version: str = APP_VERSION,
        *,
        update_client: UpdateClient | None = None,
        notice_client: NoticeClient | None = None,
    ):
        self.current_version = current_version
        self.update_client = update_client or UpdateClient()
        self.notice_client = notice_client or NoticeClient()

    def check_update(self) -> UpdateCheckResult:
        try:
            latest = self.update_client.fetch_latest()
            newer = is_newer_version(latest.latest_version, self.current_version)
            metadata_source = str(getattr(self.update_client, "last_source", "") or "")
            local_artifact = resolve_local_artifact(latest, metadata_source)
            has_remote = is_configured_download_url(latest.download_url)
            has_local = local_artifact is not None
            if newer and latest.sha256 and has_local:
                message = f"새 버전 {latest.latest_version_display} 로컬 업데이트 패키지를 확인했습니다."
            elif newer and latest.sha256 and has_remote:
                message = "새 버전이 있습니다."
            elif newer:
                message = (
                    f"새 버전 {latest.latest_version_display} 정보는 확인됐지만 업데이트 ZIP 또는 "
                    "무결성 정보가 없어 진행할 수 없습니다."
                )
            else:
                message = "현재 버전이 최신입니다."
            return UpdateCheckResult(
                True, message, latest, newer, str(local_artifact or "")
            )
        except Exception as exc:
            return UpdateCheckResult(False, friendly_endpoint_error(exc, subject="업데이트 정보"))

    def fetch_notice(self) -> NoticeResult:
        try:
            notice = self.notice_client.fetch_notice()
            if not notice.applies_to(version=self.current_version):
                return NoticeResult(True, "현재 버전에 적용되는 새 공지가 없습니다.", None)
            return NoticeResult(True, "공지사항을 확인했습니다.", notice)
        except Exception as exc:
            return NoticeResult(False, f"공지사항을 확인하지 못했습니다: {exc}")

    def check_all(self) -> CombinedCheckResult:
        return CombinedCheckResult(self.check_update(), self.fetch_notice())

    def download_and_verify(
        self,
        result: UpdateCheckResult,
        *,
        progress_callback: Callable[[int, int], None] | None = None,
        cancel_callback: Callable[[], bool] | None = None,
    ) -> Path:
        latest = result.latest
        if not result.ok or not latest or not result.update_available:
            raise RuntimeError("진행할 새 업데이트가 없습니다.")
        if not latest.sha256:
            raise RuntimeError("무결성 확인값이 없어 업데이트를 진행할 수 없습니다.")
        source = result.local_artifact or latest.download_url
        if not source:
            raise RuntimeError("업데이트 ZIP 또는 개인용 배포 주소가 준비되지 않았습니다.")
        file_name = Path(latest.download_file_name).name
        if not file_name:
            file_name = f"{APP_FILE_BASENAME}_update" + (".exe" if latest.is_onefile else ".zip")
        target_dir = Path(tempfile.gettempdir()) / "Sunrise_Finder_Update"
        return download_to_temp(
            source,
            target_dir / file_name,
            latest.sha256,
            expected_size=latest.file_size_bytes,
            progress_callback=progress_callback,
            cancel_callback=cancel_callback,
        )

    def prepare_replacement(self, result: UpdateCheckResult, downloaded: Path) -> PreparedPortablePackage | Path:
        latest = result.latest
        if latest is None:
            raise RuntimeError("업데이트 정보가 없습니다.")
        if latest.is_onefile:
            if Path(downloaded).suffix.lower() != ".exe":
                raise RuntimeError("단일 실행파일 업데이트 형식이 올바르지 않습니다.")
            return Path(downloaded)
        if latest.is_zip_package:
            executable_name = current_executable_path().name if is_frozen_executable() else "Sunrise Finder.exe"
            return prepare_portable_package(
                downloaded,
                app_base_dir(),
                executable_name,
                expected_version=latest.latest_version,
            )
        raise RuntimeError("지원하지 않는 업데이트 패키지 형식입니다.")

    def launch_replacement(self, result: UpdateCheckResult, prepared: PreparedPortablePackage | Path) -> Path:
        if not is_frozen_executable():
            raise RuntimeError("배포된 실행형 프로그램에서만 자동교체할 수 있습니다.")
        latest = result.latest
        if latest is None:
            raise RuntimeError("업데이트 정보가 없습니다.")
        if isinstance(prepared, PreparedPortablePackage):
            return launch_portable_replacement(prepared, sys.argv[1:])
        return launch_replacement_and_exit(current_executable_path(), Path(prepared), sys.argv[1:])
