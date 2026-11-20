# -*- coding: utf-8 -*-
"""사용자용 업데이트·공지사항 패널."""
from __future__ import annotations

import html
import os
from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QApplication, QGroupBox, QHBoxLayout, QLabel, QMessageBox, QProgressBar,
    QPushButton, QTextBrowser, QVBoxLayout, QWidget,
)

from sunrise_finder.constants import APP_VERSION
from sunrise_finder.services.task_coordinator import bind_qthread
from sunrise_finder.services.app_settings_service import AppSettingsService
from sunrise_finder.update.executable_replace import is_frozen_executable
from sunrise_finder.update.manager import CombinedCheckResult, UpdateCheckResult, UpdateManager
from sunrise_finder.update.source_policy import friendly_endpoint_error
from sunrise_finder.workers.update_worker import UpdateWorker


class UpdateNoticePanel(QWidget):
    """조회는 자동으로 허용하되 다운로드·교체는 사용자 승인 후에만 수행한다."""

    status_changed = Signal(str)

    def __init__(self, manager: UpdateManager | None = None, parent=None):
        super().__init__(parent)
        self.manager = manager or UpdateManager()
        self.worker: UpdateWorker | None = None
        self.last_result: UpdateCheckResult | None = None
        self._startup_request = False

        self.version_label = QLabel(f"현재 버전  v{APP_VERSION}")
        self.version_label.setProperty("uiRole", "sectionTitle")
        self.update_status = QLabel("업데이트 확인 전")
        self.update_status.setWordWrap(True)
        self.btn_check = QPushButton("업데이트 확인")
        self.btn_update = QPushButton("업데이트 진행")
        self.btn_update.setEnabled(False)
        self.btn_notice = QPushButton("공지 새로고침")
        self.progress = QProgressBar()
        self.progress.setVisible(False)
        self.progress.setRange(0, 100)

        update_row = QHBoxLayout()
        update_row.addWidget(self.btn_check)
        update_row.addWidget(self.btn_update)
        update_row.addWidget(self.btn_notice)
        update_row.addStretch(1)

        update_box = QGroupBox("프로그램 업데이트")
        update_layout = QVBoxLayout(update_box)
        update_layout.addWidget(self.version_label)
        update_layout.addWidget(self.update_status)
        update_layout.addWidget(self.progress)
        update_layout.addLayout(update_row)

        self.notice_title = QLabel("등록된 공지사항")
        self.notice_title.setProperty("uiRole", "sectionTitle")
        self.notice_browser = QTextBrowser()
        self.notice_browser.setOpenExternalLinks(False)
        self.notice_browser.setMinimumHeight(125)
        self.notice_browser.setHtml("<p>공지사항을 확인하면 여기에 표시됩니다.</p>")
        notice_box = QGroupBox("공지사항")
        notice_layout = QVBoxLayout(notice_box)
        notice_layout.addWidget(self.notice_title)
        notice_layout.addWidget(self.notice_browser, 1)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        layout.addWidget(update_box)
        layout.addWidget(notice_box, 1)

        self.btn_check.clicked.connect(lambda: self.start_check(startup=False))
        self.btn_notice.clicked.connect(lambda: self.start_check(startup=False))
        self.btn_update.clicked.connect(self.start_update)

    def is_running(self) -> bool:
        return self.worker is not None and self.worker.isRunning()

    def startup_check(self) -> None:
        if not AppSettingsService.load().auto_check_updates:
            return
        self.start_check(startup=True)

    def start_check(self, *, startup: bool) -> None:
        if self.is_running():
            if not startup:
                QMessageBox.information(self, "확인 중", "업데이트와 공지사항을 확인하고 있습니다.")
            return
        self._startup_request = bool(startup)
        self.btn_check.setEnabled(False)
        self.btn_notice.setEnabled(False)
        self.update_status.setText("새 버전과 공지사항을 확인하고 있습니다…")
        self.progress.setVisible(True)
        self.progress.setRange(0, 0)
        self.worker = UpdateWorker(self.manager, "check", parent=self)
        self.worker.check_finished.connect(self._on_check_finished)
        self.worker.failed.connect(self._on_worker_failed)
        self.worker.finished.connect(self._cleanup_worker)
        bind_qthread(self.worker, "update_check")
        self.worker.start()

    def _on_check_finished(self, combined: CombinedCheckResult) -> None:
        self.last_result = combined.update
        update = combined.update
        if update.ok and update.update_available and update.latest:
            release = update.latest
            extra = " · 중요 업데이트" if release.is_critical or release.is_security_update else ""
            if update.install_source_available:
                source_text = "로컬 패키지" if update.local_artifact else "개인용 배포 서버"
                self.update_status.setText(
                    f"새 버전 {release.latest_version_display}이 있습니다{extra} · {source_text} 준비 완료."
                )
                self.btn_update.setEnabled(True)
            else:
                self.update_status.setText(update.message)
                self.btn_update.setEnabled(False)
        elif update.ok:
            self.update_status.setText("현재 최신 버전을 사용하고 있습니다.")
            self.btn_update.setEnabled(False)
        else:
            self.update_status.setText(update.message)
            self.btn_update.setEnabled(False)

        notice_result = combined.notice
        if notice_result.ok and notice_result.notice:
            notice = notice_result.notice
            date_text = f" · {html.escape(notice.date)}" if notice.date else ""
            self.notice_title.setText(f"{notice.title}{date_text}")
            body = html.escape(notice.body or "공지 내용이 없습니다.").replace("\n", "<br>")
            self.notice_browser.setHtml(f"<p>{body}</p>")
            is_new = AppSettingsService.notice_is_new(notice.notice_id, notice.signature)
            if is_new:
                AppSettingsService.mark_notice_seen(notice.notice_id, notice.signature)
                if self._startup_request and notice.show_once and os.environ.get("SF_UI_TEST_MODE") != "1":
                    QMessageBox.information(self, notice.title or "Sunrise Finder 공지", notice.body or "공지 내용이 없습니다.")
        elif not notice_result.ok:
            self.notice_browser.setHtml(f"<p>{html.escape(notice_result.message)}</p>")

        self.status_changed.emit(self.update_status.text())
        self._reset_controls()
        self._startup_request = False

    def start_update(self) -> None:
        result = self.last_result
        if result is None or not result.update_available or result.latest is None:
            QMessageBox.information(self, "업데이트", "진행할 새 업데이트가 없습니다.")
            return
        if not is_frozen_executable():
            QMessageBox.information(self, "업데이트", "배포된 실행형 프로그램에서 업데이트할 수 있습니다.")
            return
        latest = result.latest
        size = self._format_size(latest.file_size_bytes)
        message = (
            f"새 버전 {latest.latest_version_display}을 준비하여 설치하시겠습니까?\n\n"
            f"파일 크기: {size}\n"
            "다운로드가 끝나면 무결성을 확인한 뒤 프로그램을 종료하고 새 버전으로 교체합니다.\n"
            "API 키와 사용자 설정, 프로젝트 자료는 보존됩니다."
        )
        if QMessageBox.question(self, "업데이트 진행", message, QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        self.btn_update.setEnabled(False)
        self.btn_check.setEnabled(False)
        self.btn_notice.setEnabled(False)
        self.progress.setVisible(True)
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.update_status.setText(
            "로컬 업데이트 파일을 확인하고 있습니다…" if result.local_artifact
            else "업데이트 파일을 내려받고 있습니다…"
        )
        self.worker = UpdateWorker(self.manager, "download", result, parent=self)
        self.worker.download_progress.connect(self._on_download_progress)
        self.worker.download_finished.connect(self._on_download_finished)
        self.worker.failed.connect(self._on_worker_failed)
        self.worker.finished.connect(self._cleanup_worker)
        bind_qthread(self.worker, "update_download")
        self.worker.start()

    def _on_download_progress(self, done: int, total: int) -> None:
        local = bool(self.last_result and self.last_result.local_artifact)
        action = "로컬 업데이트 파일 확인 중" if local else "업데이트 파일 다운로드 중"
        if total > 0:
            self.progress.setRange(0, 100)
            self.progress.setValue(min(100, int(done * 100 / total)))
            self.update_status.setText(f"{action} · {self._format_size(done)} / {self._format_size(total)}")
        else:
            self.progress.setRange(0, 0)
            self.update_status.setText(f"{action} · {self._format_size(done)}")

    def _on_download_finished(self, path: Path) -> None:
        try:
            if self.last_result is None:
                raise RuntimeError("업데이트 확인 결과가 없습니다.")
            self.update_status.setText("새 버전을 준비하고 있습니다…")
            prepared = self.manager.prepare_replacement(self.last_result, Path(path))
            self.manager.launch_replacement(self.last_result, prepared)
            QMessageBox.information(
                self,
                "업데이트 준비 완료",
                "프로그램을 종료한 뒤 새 버전으로 교체합니다. 잠시 후 Sunrise Finder가 다시 실행됩니다.",
            )
            QApplication.instance().quit()
        except Exception as exc:
            self._on_worker_failed(str(exc))

    def _on_worker_failed(self, message: str) -> None:
        message = friendly_endpoint_error(message, subject="업데이트")
        self.update_status.setText(message)
        self._reset_controls()
        startup_request = self._startup_request
        self._startup_request = False
        if not startup_request and os.environ.get("SF_UI_TEST_MODE") != "1":
            QMessageBox.warning(self, "업데이트·공지 확인", message)

    def _cleanup_worker(self) -> None:
        if self.worker is not None:
            self.worker.deleteLater()
        self.worker = None

    def _reset_controls(self) -> None:
        self.btn_check.setEnabled(True)
        self.btn_notice.setEnabled(True)
        self.progress.setVisible(False)
        if self.last_result and self.last_result.update_available and self.last_result.latest:
            self.btn_update.setEnabled(self.last_result.install_source_available)

    @staticmethod
    def _format_size(value: int) -> str:
        size = max(0, int(value or 0))
        if size < 1024:
            return f"{size} B"
        if size < 1024 * 1024:
            return f"{size / 1024:.1f} KB"
        if size < 1024 * 1024 * 1024:
            return f"{size / (1024 * 1024):.1f} MB"
        return f"{size / (1024 * 1024 * 1024):.2f} GB"
