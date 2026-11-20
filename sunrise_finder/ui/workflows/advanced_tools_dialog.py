# -*- coding: utf-8 -*-
"""일반 화면에서 분리한 문제 해결용 고급 점검 도구."""
from __future__ import annotations

import html
from pathlib import Path

from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QFileDialog, QGridLayout, QLabel, QLineEdit,
    QMessageBox, QPushButton, QTextBrowser, QVBoxLayout,
)

from sunrise_finder.constants import APP_FILE_BASENAME
from sunrise_finder.db.geocode_cache import clear_default_cache
from sunrise_finder.services.task_coordinator import bind_qthread
from sunrise_finder.security.api_keys import import_api_key_file_to_secure_store
from sunrise_finder.security.windows_dpapi import is_available as dpapi_available
from sunrise_finder.services.api_communication_service import ApiCommunicationService
from sunrise_finder.services.api_quota_service import api_quota_service
from sunrise_finder.services.api_response_cache import api_response_cache
from sunrise_finder.services.diagnostics_service import RuntimeDiagnosticsService
from sunrise_finder.services.performance_metrics import performance_metrics
from sunrise_finder.utils.paths import app_base_dir, now_file_stamp, open_folder, user_data_dir
from sunrise_finder.workers.api_diagnostics_worker import ApiDiagnosticsWorker


class AdvancedToolsDialog(QDialog):
    def __init__(self, get_key_status_callback, reload_keys_callback=None, get_api_keys_callback=None, parent=None):
        super().__init__(parent)
        self.get_key_status_callback = get_key_status_callback
        self.reload_keys_callback = reload_keys_callback
        self.get_api_keys_callback = get_api_keys_callback
        self.api_worker: ApiDiagnosticsWorker | None = None
        self.setWindowTitle("Sunrise Finder 문제 해결 도구")
        self.resize(980, 650)

        self.status_browser = QTextBrowser()
        self.status_browser.setMinimumHeight(200)
        self.status_browser.setHtml(self._key_status_html())
        self.sample_address = QLineEdit(ApiCommunicationService.DEFAULT_ADDRESS)
        self.sample_address.setPlaceholderText("실제 주소 예시")
        self.sample_address.setClearButtonEnabled(True)
        self.sample_poi = QLineEdit(ApiCommunicationService.DEFAULT_POI)
        self.sample_poi.setPlaceholderText("장소명 예시")
        self.sample_poi.setClearButtonEnabled(True)
        self.configured_only_check = QCheckBox("등록된 키가 있는 서비스만 확인")
        self.configured_only_check.setChecked(True)
        self.configured_only_check.setToolTip("사용하지 않는 서비스의 NO_KEY 실패를 결과에서 제외합니다.")
        self.deep_hub_check = QCheckBox("건축자료 상세 연결 10종까지 확인")
        self.deep_hub_check.setChecked(False)
        self.btn_api_check = QPushButton("외부 서비스 연결 확인")
        buttons = [
            ("연결정보 다시 읽기", self.reload_keys),
            ("API 키 안전저장(DPAPI)", self.import_secure_api_keys),
            ("성능 상태 보기", self.show_performance_diagnostics),
            ("실행환경 확인", self.run_diagnostics),
            ("점검결과 저장", self.save_diagnostics),
            ("주소검색 임시자료 비우기", self.clear_search_cache),
            ("외부조회 임시자료 비우기", self.clear_api_response_cache),
            ("외부 서비스 사용량 보기", self.show_api_quota_status),
        ]
        grid = QGridLayout()
        grid.addWidget(QLabel("검증 주소"), 0, 0)
        grid.addWidget(self.sample_address, 0, 1, 1, 2)
        grid.addWidget(QLabel("검증 장소"), 1, 0)
        grid.addWidget(self.sample_poi, 1, 1, 1, 2)
        grid.addWidget(self.configured_only_check, 2, 0, 1, 2)
        grid.addWidget(self.deep_hub_check, 2, 2)
        grid.addWidget(self.btn_api_check, 3, 0)
        for i, (label, callback) in enumerate(buttons, start=1):
            button = QPushButton(label)
            button.clicked.connect(callback)
            grid.addWidget(button, 3 + i // 3, i % 3)
        for col in range(3):
            grid.setColumnStretch(col, 1)

        self.btn_api_check.clicked.connect(self.run_api_communication_check)
        dialog_buttons = QDialogButtonBox(QDialogButtonBox.Close)
        dialog_buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(self.status_browser, 1)
        layout.addLayout(grid)
        layout.addWidget(dialog_buttons)

    def _key_status_html(self) -> str:
        try:
            return self.get_key_status_callback()
        except Exception:
            return "<p>서비스 연결 정보를 읽지 못했습니다.</p>"

    def reload_keys(self) -> None:
        if self.reload_keys_callback:
            self.reload_keys_callback()
        self.status_browser.setHtml(self._key_status_html())

    def import_secure_api_keys(self) -> None:
        if not dpapi_available():
            QMessageBox.information(self, "API 키 안전저장", "Windows 사용자 계정 DPAPI 저장소는 Windows에서만 사용할 수 있습니다.")
            return
        path, _ = QFileDialog.getOpenFileName(
            self,
            "API 키 파일 선택",
            str(app_base_dir()),
            "API 키 파일 (*.txt *.env);;모든 파일 (*.*)",
        )
        if not path:
            return
        try:
            secure_path = import_api_key_file_to_secure_store(Path(path))
        except Exception as exc:
            QMessageBox.warning(self, "API 키 안전저장", f"안전저장에 실패했습니다.\n{html.escape(str(exc))}")
            return
        if self.reload_keys_callback:
            self.reload_keys_callback()
        self.status_browser.setHtml(self._key_status_html())
        QMessageBox.information(
            self,
            "API 키 안전저장",
            "API 연결정보를 현재 Windows 사용자 계정으로만 복호화 가능한 DPAPI 저장소에 저장했습니다.\n"
            "기존 평문 키 파일은 자동 삭제하지 않았습니다. 정상 연결 확인 후 직접 보관 또는 제거하십시오.\n\n"
            f"저장 위치: {secure_path.parent}",
        )

    def run_api_communication_check(self) -> None:
        if self.api_worker is not None and self.api_worker.isRunning():
            QMessageBox.information(self, "연결 확인", "이미 연결 상태를 확인하고 있습니다.")
            return
        if self.get_api_keys_callback is None:
            QMessageBox.warning(self, "연결 확인", "연결정보를 읽을 수 없습니다.")
            return
        keys = dict(self.get_api_keys_callback() or {})
        if not any(keys.values()):
            QMessageBox.warning(self, "연결 확인", "등록된 서비스 키가 없습니다. api_key.txt를 확인하십시오.")
            return
        self.btn_api_check.setEnabled(False)
        self.btn_api_check.setText("연결 확인 중")
        address = self.sample_address.text().strip() or ApiCommunicationService.DEFAULT_ADDRESS
        poi = self.sample_poi.text().strip() or ApiCommunicationService.DEFAULT_POI
        self.api_worker = ApiDiagnosticsWorker(
            keys,
            self,
            deep_hub=self.deep_hub_check.isChecked(),
            sample_address=address,
            sample_poi=poi,
            configured_only=self.configured_only_check.isChecked(),
        )
        self.api_worker.progress.connect(lambda done, total, label: self.btn_api_check.setText(f"{done}/{total} {label}"))
        self.api_worker.finished_ok.connect(self._on_api_finished)
        self.api_worker.error.connect(self._on_api_error)
        bind_qthread(self.api_worker, "api_diagnostics")
        self.api_worker.start()

    def _reset_api_button(self) -> None:
        self.btn_api_check.setEnabled(True)
        self.btn_api_check.setText("외부 서비스 연결 확인")
        self.api_worker = None

    def _on_api_finished(self, report) -> None:
        try:
            report_dir = user_data_dir() / "reports"
            report_dir.mkdir(parents=True, exist_ok=True)
            text_path = report_dir / "LIVE_API_COMMUNICATION_REPORT.txt"
            json_path = report_dir / "LIVE_API_COMMUNICATION_REPORT.json"
            text_path.write_text(report.to_text(), encoding="utf-8")
            json_path.write_text(report.to_json(), encoding="utf-8")
            rows = []
            for item in report.results:
                color = "#166534" if item.ok else "#B42318"
                rows.append(
                    f"<tr><td>{html.escape(item.service)}</td><td>{html.escape(item.operation)}</td>"
                    f"<td style='color:{color};font-weight:700'>{html.escape(item.status)}</td>"
                    f"<td>{item.latency_ms}</td><td>{html.escape(item.detail or '')}</td></tr>"
                )
            summary = (
                f"성공 {report.passed}건 / 실패 {report.failed}건"
                if report.results else "확인할 등록 키가 없습니다. 연결정보를 다시 읽은 뒤 실행하세요."
            )
            self.status_browser.setHtml(
                f"<h3>연결 확인 결과</h3><p>{summary}</p>"
                "<table border='1' cellspacing='0' cellpadding='5'><tr><th>서비스</th><th>기능</th><th>상태</th><th>시간(ms)</th><th>상세</th></tr>"
                + "".join(rows) + "</table>"
            )
        finally:
            self._reset_api_button()

    def _on_api_error(self, message: str) -> None:
        self._reset_api_button()
        QMessageBox.critical(self, "연결 확인 오류", message)

    def show_performance_diagnostics(self) -> None:
        groups = performance_metrics().snapshot().get("groups", {})
        if not groups:
            QMessageBox.information(self, "성능 상태", "아직 수집된 작업 기록이 없습니다.")
            return
        rows = []
        for key, row in sorted(groups.items(), key=lambda item: (-float(item[1].get("p95_ms", 0.0)), item[0])):
            rows.append(
                f"<tr><td>{html.escape(str(key))}</td><td>{row.get('count', 0)}</td>"
                f"<td>{row.get('success', 0)}/{row.get('failure', 0)}</td><td>{row.get('avg_ms', 0)}</td>"
                f"<td>{row.get('p95_ms', 0)}</td></tr>"
            )
        self.status_browser.setHtml(
            "<h3>작업 성능 상태</h3><table border='1' cellspacing='0' cellpadding='5'>"
            "<tr><th>작업</th><th>건수</th><th>성공/실패</th><th>평균(ms)</th><th>상위 5%(ms)</th></tr>"
            + "".join(rows) + "</table>"
        )

    def run_diagnostics(self) -> None:
        self.status_browser.setHtml(RuntimeDiagnosticsService.to_html(RuntimeDiagnosticsService.run()))

    def save_diagnostics(self) -> None:
        default = app_base_dir() / f"{APP_FILE_BASENAME}_점검결과_{now_file_stamp()}.txt"
        path, _ = QFileDialog.getSaveFileName(self, "점검결과 저장", str(default), "Text Files (*.txt)")
        if path:
            Path(path).write_text(RuntimeDiagnosticsService.to_text(RuntimeDiagnosticsService.run()), encoding="utf-8-sig")
            open_folder(Path(path))

    def clear_search_cache(self) -> None:
        if QMessageBox.question(self, "임시자료 비우기", "주소검색 임시자료를 모두 비우시겠습니까?", QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        ok, message = clear_default_cache()
        (QMessageBox.information if ok else QMessageBox.warning)(self, "완료" if ok else "실패", message)

    def clear_api_response_cache(self) -> None:
        if QMessageBox.question(self, "임시자료 비우기", "외부조회 임시자료를 모두 비우시겠습니까?", QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        ok, message = api_response_cache().clear()
        (QMessageBox.information if ok else QMessageBox.warning)(self, "완료" if ok else "실패", message)

    def show_api_quota_status(self) -> None:
        rows = []
        for provider, row in api_quota_service().snapshot().items():
            day = "-" if row.daily_limit <= 0 else f"{row.daily_used:,} / {row.daily_limit:,}"
            month = "-" if row.monthly_limit <= 0 else f"{row.monthly_used:,} / {row.monthly_limit:,}"
            rows.append(f"<tr><td>{html.escape(provider)}</td><td>{day}</td><td>{month}</td></tr>")
        self.status_browser.setHtml(
            "<h3>이 PC의 외부 서비스 사용량</h3><p>다른 PC나 프로그램의 사용량은 포함되지 않습니다.</p>"
            "<table border='1' cellspacing='0' cellpadding='5'><tr><th>서비스</th><th>오늘</th><th>이번 달</th></tr>"
            + "".join(rows) + "</table>"
        )
