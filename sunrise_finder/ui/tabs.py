# -*- coding: utf-8 -*-
"""메인 탭 UI."""
from __future__ import annotations

from pathlib import Path
from typing import List, Optional, Tuple

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QProgressBar,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

from ..constants import APP_FILE_BASENAME
from ..io.excel_io import create_input_template, read_batch_input, save_batch_state_to_excel, save_results_to_csv
from ..models import BatchState
from ..services.search_service import AddressSearchService
from ..services.task_coordinator import bind_qthread
from ..utils.paths import app_base_dir, now_file_stamp, open_folder
from ..workers.batch_worker import BatchWorker
from ..workers.search_worker import SingleSearchWorker
from .widgets import ResultTable
from .layout_utils import apply_toolbar_spacing, style_button, style_button_group, style_hero_button

class BaseTab(QWidget):
    def __init__(self, title: str, parent=None):
        super().__init__(parent)
        self.title = title
        self.state = BatchState()
        self.table = ResultTable()
        self.filter_combo = QComboBox()
        self.filter_combo.addItems(["전체", "성공만", "미변환만"])
        self.filter_combo.currentTextChanged.connect(self.table.apply_filter)

    def top_filter_layout(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(9)
        row.addWidget(QLabel("결과 필터:"))
        row.addWidget(self.filter_combo)
        row.addStretch(1)
        btn_save_all = QPushButton("엑셀 저장")
        btn_save_csv = QPushButton("CSV 내보내기")
        style_button_group((btn_save_all, btn_save_csv), role="export", width=136)
        btn_save_all.clicked.connect(lambda: self.save_excel(False, False))
        btn_save_csv.clicked.connect(self.save_csv)
        row.addWidget(btn_save_all)
        row.addWidget(btn_save_csv)
        apply_toolbar_spacing(row)
        return row

    def update_table(self) -> None:
        self.table.set_results(self.state.results)
        self.table.apply_filter(self.filter_combo.currentText())

    def save_excel(self, only_failed: bool = False, only_candidates_issue: bool = False) -> None:
        default_name = f"{APP_FILE_BASENAME}_{'failed_' if only_failed else ''}{now_file_stamp()}.xlsx"
        path, _ = QFileDialog.getSaveFileName(self, "엑셀 저장", str(app_base_dir() / default_name), "Excel Files (*.xlsx)")
        if not path:
            return
        try:
            save_batch_state_to_excel(Path(path), self.state, only_failed=only_failed, only_candidates_issue=only_candidates_issue)
            QMessageBox.information(self, "저장 완료", f"저장했습니다.\n{path}")
            open_folder(Path(path))
        except Exception as exc:
            QMessageBox.critical(self, "저장 오류", str(exc))

    def save_csv(self) -> None:
        default_name = f"{APP_FILE_BASENAME}_{now_file_stamp()}.csv"
        path, _ = QFileDialog.getSaveFileName(self, "CSV 저장", str(app_base_dir() / default_name), "CSV Files (*.csv)")
        if not path:
            return
        try:
            save_results_to_csv(Path(path), self.state.results)
            QMessageBox.information(self, "저장 완료", f"저장했습니다.\n{path}")
            open_folder(Path(path))
        except Exception as exc:
            QMessageBox.critical(self, "저장 오류", str(exc))


class SingleTab(BaseTab):
    def __init__(self, get_keys_callback, parent=None):
        super().__init__("단건 변환", parent)
        self.get_keys_callback = get_keys_callback
        self._searching = False
        self.worker: Optional[SingleSearchWorker] = None
        self._pending_point_name = ""
        self.input_line = QLineEdit()
        self.input_line.setPlaceholderText("주소 또는 좌표 입력 예: 서울특별시 종로구 종로 1 / 126.9780, 37.5665")
        self.point_name_line = QLineEdit()
        self.point_name_line.setPlaceholderText("예: 시청, 지점 1")
        self.point_name_line.setMinimumWidth(128)
        self.search_mode_combo = QComboBox()
        self.search_mode_combo.addItem("자동(주소+장소)", "auto")
        self.search_mode_combo.addItem("주소 우선", "address")
        self.search_mode_combo.addItem("장소명 우선", "place")
        self.search_mode_combo.setToolTip("자동 모드는 주소 형식을 판별하고, 서울시청·경복궁 같은 시설명은 Kakao/TMAP 장소검색을 우선 사용합니다.")
        self.historical_check = QCheckBox("30년 이상 구주소 추적 모드")
        self.historical_check.setToolTip("VWorld/JUSO 기본 검색 실패 시 JUSO hstryYn=Y 키워드 확장과 선택형 공공데이터·Kakao·TMAP 보조검색으로 후보와 수동검토 사유를 기록합니다.")
        self.btn_search = QPushButton("검색")
        self.btn_clear = QPushButton("결과 초기화")
        style_hero_button(self.btn_search, role="lookup", width=118, height=38, expanding=False)
        style_button(self.btn_clear, role="neutral", width=132)
        self.btn_search.clicked.connect(self.search_one)
        self.btn_clear.clicked.connect(self.clear_results)
        # 주소 입력 후 Enter만으로 검색한다. 지점명 칸에서도 Enter를 누르면 같은 동작이다.
        self.input_line.returnPressed.connect(self.search_one)
        self.point_name_line.returnPressed.connect(self.search_one)

        top = QGroupBox()
        top.setObjectName("inputPanel")
        top_layout = QVBoxLayout(top)
        top_layout.setContentsMargins(10, 10, 10, 9)
        top_layout.setSpacing(6)

        input_row = QHBoxLayout()
        input_row.setSpacing(9)
        input_label = QLabel("입력")
        input_label.setProperty("uiRole", "fieldLabel")
        point_label = QLabel("지점명")
        point_label.setProperty("uiRole", "fieldLabel")
        input_row.addWidget(input_label)
        input_row.addWidget(self.input_line, 5)
        input_row.addWidget(point_label)
        input_row.addWidget(self.point_name_line, 1)
        input_row.addWidget(QLabel("검색방식"))
        input_row.addWidget(self.search_mode_combo)
        input_row.addWidget(self.historical_check)
        input_row.addWidget(self.btn_search)
        top_layout.addLayout(input_row)

        filter_row = self.top_filter_layout()
        filter_row.insertWidget(3, self.btn_clear)
        top_layout.addLayout(filter_row)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)
        layout.addWidget(top, 0)
        layout.addWidget(self.table, 1)

    def clear_results(self) -> None:
        if self._searching:
            QMessageBox.information(self, "검색 진행 중", "현재 검색이 끝난 뒤 결과를 초기화하세요.")
            return
        self.state = BatchState()
        self.table.set_results([])

    def _set_searching(self, active: bool) -> None:
        self._searching = active
        self.btn_search.setEnabled(not active)
        self.btn_clear.setEnabled(not active)
        self.input_line.setEnabled(not active)
        self.point_name_line.setEnabled(not active)
        self.search_mode_combo.setEnabled(not active)
        self.btn_search.setText("검색 중..." if active else "검색")

    def search_one(self) -> None:
        if self._searching:
            return
        value = self.input_line.text().strip()
        if not value:
            QMessageBox.warning(self, "입력 필요", "주소·시설명·좌표 중 하나를 입력하세요.")
            self.input_line.setFocus()
            return
        vworld_key, juso_key, public_data_key, kakao_key, tmap_key = self.get_keys_callback()
        self._pending_point_name = self.point_name_line.text().strip()
        next_row_id = len(self.state.results) + 1
        preference = str(self.search_mode_combo.currentData() or "auto")
        self._set_searching(True)
        self.worker = SingleSearchWorker(
            value, next_row_id, vworld_key, juso_key, public_data_key, kakao_key, tmap_key,
            historical_mode=self.historical_check.isChecked(),
            search_preference=preference,
            parent=self,
        )
        self.worker.finished_ok.connect(self.on_search_finished)
        self.worker.error.connect(self.on_search_error)
        self.worker.finished.connect(self._cleanup_search_worker)
        bind_qthread(self.worker, "address_single", total=1)
        self.worker.start()

    def on_search_finished(self, state: BatchState) -> None:
        if self._pending_point_name:
            for offset, result in enumerate(state.results):
                result.point_name = self._pending_point_name if len(state.results) == 1 else f"{self._pending_point_name}-{offset + 1}"
        self.state.extend(state)
        self.update_table()
        self._set_searching(False)
        self.input_line.setFocus()
        self.input_line.selectAll()

    def on_search_error(self, message: str) -> None:
        self._set_searching(False)
        QMessageBox.critical(self, "검색 오류", message)

    def _cleanup_search_worker(self) -> None:
        self.worker = None
        if self._searching:
            self._set_searching(False)



class BatchTab(BaseTab):
    def __init__(self, get_keys_callback, parent=None):
        super().__init__("엑셀 일괄 처리", parent)
        self.get_keys_callback = get_keys_callback
        self.items: List[Tuple[int, str, str]] = []
        self.worker: Optional[BatchWorker] = None

        self.path_line = QLineEdit()
        self.path_line.setReadOnly(True)
        btn_template = QPushButton("입력 양식 다운로드")
        btn_open = QPushButton("엑셀/CSV 불러오기")
        self.btn_start = QPushButton("일괄 검색 시작")
        self.btn_cancel = QPushButton("중지")
        self.btn_retry = QPushButton("실패만 재시도")
        style_button_group((btn_template, btn_open), role="neutral", width=168)
        style_button(self.btn_start, role="lookup", width=144)
        style_button(self.btn_cancel, role="danger", width=120)
        style_button(self.btn_retry, role="neutral", width=120)
        self.btn_cancel.setEnabled(False)
        self.btn_retry.setEnabled(False)
        self._retry_row_ids: set[int] = set()
        self._retry_base_state = None
        self.speed_combo = QComboBox()
        self.speed_combo.addItems(["안정 모드", "빠른 모드"])
        self.search_mode_combo = QComboBox()
        self.search_mode_combo.addItem("자동(주소+장소)", "auto")
        self.search_mode_combo.addItem("주소 우선", "address")
        self.search_mode_combo.addItem("장소명 우선", "place")
        self.search_mode_combo.setToolTip("자동 모드는 주소 형식을 판별하고, 서울시청·경복궁 같은 시설명은 Kakao/TMAP 장소검색을 우선 사용합니다.")
        self.historical_check = QCheckBox("30년 이상 구주소 추적 모드")
        self.historical_check.setToolTip("대량 처리 중 기본 검색 실패 주소를 JUSO 확장검색과 선택형 공공데이터·Kakao·TMAP 보조검색으로 추가 추적합니다.")
        self.validate_legal_dong_check = QCheckBox("법정동코드 교차검증(느림)")
        self.validate_legal_dong_check.setToolTip("이미 성공한 결과에도 공공데이터포털 법정동코드 조회를 1건씩 추가로 호출합니다. 정확도 검증에는 도움이 되지만 건당 API 왕복이 추가되어 대량 처리 속도가 크게 느려집니다. 기본은 꺼짐입니다.")

        btn_template.clicked.connect(self.download_template)
        btn_open.clicked.connect(self.open_file)
        self.btn_start.clicked.connect(self.start_batch)
        self.btn_cancel.clicked.connect(self.cancel_batch)
        self.btn_retry.clicked.connect(self.retry_failed_only)

        self.progress = QProgressBar()
        self.status_label = QLabel("대기 중")

        top = QWidget()
        top_layout = QVBoxLayout(top)
        top_layout.setContentsMargins(0, 0, 0, 0)
        top_layout.setSpacing(6)
        row1 = QHBoxLayout()
        apply_toolbar_spacing(row1)
        row1.addWidget(btn_template)
        row1.addWidget(btn_open)
        row1.addWidget(self.path_line, 1)
        top_layout.addLayout(row1)
        row2 = QHBoxLayout()
        apply_toolbar_spacing(row2)
        row2.addWidget(QLabel("대량 처리 속도:"))
        row2.addWidget(self.speed_combo)
        row2.addWidget(QLabel("검색방식:"))
        row2.addWidget(self.search_mode_combo)
        row2.addWidget(self.historical_check)
        row2.addWidget(self.validate_legal_dong_check, 1)
        row2.addWidget(self.btn_start)
        row2.addWidget(self.btn_cancel)
        row2.addWidget(self.btn_retry)
        top_layout.addLayout(row2)
        row3 = QHBoxLayout()
        apply_toolbar_spacing(row3)
        row3.addWidget(self.progress, 1)
        row3.addWidget(self.status_label, 2)
        top_layout.addLayout(row3)
        top_layout.addLayout(self.top_filter_layout())

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)
        layout.addWidget(top, 0)
        layout.addWidget(self.table, 1)

    def download_template(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "입력 양식 저장", str(app_base_dir() / f"{APP_FILE_BASENAME}_input_template.csv"), "CSV Files (*.csv);;Excel Files (*.xlsx)")
        if not path:
            return
        try:
            create_input_template(Path(path))
            QMessageBox.information(self, "완료", f"입력 양식을 저장했습니다.\n{path}")
            open_folder(Path(path))
        except Exception as exc:
            QMessageBox.critical(self, "오류", str(exc))

    def open_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "입력 파일 선택", str(app_base_dir()), "Input Files (*.xlsx *.xlsm *.csv)")
        if not path:
            return
        try:
            self.items, warnings = read_batch_input(Path(path))
            self.path_line.setText(path)
            self.status_label.setText(f"입력 {len(self.items)}건 불러옴 · 지점명/주소/경도·위도/TM(X)·TM(Y) 자동 판독")
            if warnings:
                QMessageBox.warning(self, "입력 파일 확인 필요", "\n".join(warnings))
        except Exception as exc:
            QMessageBox.critical(self, "불러오기 오류", str(exc))

    def start_batch(self) -> None:
        if not self.items:
            QMessageBox.warning(self, "입력 필요", "먼저 엑셀/CSV 파일을 불러오세요.")
            return
        vworld_key, juso_key, public_data_key, kakao_key, tmap_key = self.get_keys_callback()
        speed_mode = "fast" if self.speed_combo.currentText() == "빠른 모드" else "stable"
        self.state = BatchState()
        self.table.set_results([])
        self.progress.setMaximum(len(self.items))
        self.progress.setValue(0)
        self.btn_start.setEnabled(False)
        self.btn_cancel.setEnabled(True)
        self.worker = BatchWorker(
            self.items, vworld_key, juso_key, public_data_key, kakao_key, tmap_key,
            speed_mode=speed_mode,
            historical_mode=self.historical_check.isChecked(),
            validate_legal_dong=self.validate_legal_dong_check.isChecked(),
            search_preference=str(self.search_mode_combo.currentData() or "auto"),
        )
        self.worker.row_done.connect(self.on_row_done)
        self.worker.progress.connect(self.on_progress)
        self.worker.finished_state.connect(self.on_finished)
        self.worker.error.connect(self.on_error)
        bind_qthread(self.worker, "address_batch", total=len(self.items))
        self.worker.start()

    def cancel_batch(self) -> None:
        if self.worker:
            self.worker.request_cancel()
            self.status_label.setText("중지 요청됨: 현재 처리 중인 행 완료 후 중지합니다.")

    def on_row_done(self, state: BatchState) -> None:
        self.state.extend(state)
        self.table.append_results(state.results)

    def on_progress(self, current: int, total: int, success: int, failed: int, current_value: str) -> None:
        self.progress.setValue(current)
        self.status_label.setText(f"총 {total}건 중 {current}건 처리 | 성공 {success} / 실패 {failed} | 현재: {current_value}")

    def on_finished(self, state: BatchState) -> None:
        # worker의 최종 BatchState에는 중복병합정보, 다중API후보목록 등
        # row_done 누적 과정에서 누락될 수 있는 부가 로그가 포함된다.
        self.state = state
        self.update_table()
        self.btn_start.setEnabled(True)
        self.btn_cancel.setEnabled(False)
        success = sum(1 for r in self.state.results if str(r.status).startswith("성공"))
        failed = sum(1 for r in self.state.results if str(r.status).startswith("실패") or str(r.status).startswith("미처리"))
        dup = sum(1 for r in self.state.results if "중복" in str(r.duplicate_status))
        self._retry_row_ids = {int(r.row_id) for r in self.state.results if str(r.status).startswith("실패") or str(r.status).startswith("미처리")}
        self.btn_retry.setEnabled(bool(self._retry_row_ids))
        self.status_label.setText(f"완료 | 총 {len(self.state.results)}건 | 성공 {success} / 실패 {failed} | 중복 재사용 {dup}건")

    def retry_failed_only(self) -> None:
        if self.worker is not None and self.worker.isRunning():
            return
        if not self._retry_row_ids:
            QMessageBox.information(self, "재시도 대상 없음", "재시도할 실패 항목이 없습니다.")
            return
        retry_items = [item for item in self.items if int(item[0]) in self._retry_row_ids]
        if not retry_items:
            return
        vworld_key, juso_key, public_data_key, kakao_key, tmap_key = self.get_keys_callback()
        speed_mode = "fast" if self.speed_combo.currentText() == "빠른 모드" else "stable"
        from copy import deepcopy
        self._retry_base_state = deepcopy(self.state)
        self.btn_start.setEnabled(False)
        self.btn_retry.setEnabled(False)
        self.btn_cancel.setEnabled(True)
        self.progress.setMaximum(len(retry_items))
        self.progress.setValue(0)
        self.worker = BatchWorker(
            retry_items, vworld_key, juso_key, public_data_key, kakao_key, tmap_key,
            speed_mode=speed_mode, historical_mode=self.historical_check.isChecked(),
            validate_legal_dong=self.validate_legal_dong_check.isChecked(),
            search_preference=str(self.search_mode_combo.currentData() or "auto"),
        )
        self.worker.progress.connect(self.on_progress)
        self.worker.finished_state.connect(self.on_retry_finished)
        self.worker.error.connect(self.on_error)
        bind_qthread(self.worker, "address_batch_retry", total=len(retry_items))
        self.worker.start()

    def on_retry_finished(self, retry_state: BatchState) -> None:
        base = self._retry_base_state or BatchState()
        retry_ids = set(self._retry_row_ids)
        base.results = [r for r in base.results if int(getattr(r, "row_id", 0) or 0) not in retry_ids]
        base.api_logs = [r for r in base.api_logs if int(getattr(r, "row_id", 0) or 0) not in retry_ids]
        base.candidates = [r for r in base.candidates if int(getattr(r, "row_id", 0) or 0) not in retry_ids]
        base.provider_candidates = [r for r in base.provider_candidates if int(getattr(r, "row_id", 0) or 0) not in retry_ids]
        base.extend(retry_state)
        self._retry_base_state = None
        self.on_finished(base)

    def on_error(self, msg: str) -> None:
        self.btn_start.setEnabled(True)
        self.btn_cancel.setEnabled(False)
        QMessageBox.critical(self, "처리 오류", msg)


class CoordinateTab(BaseTab):
    def __init__(self, get_keys_callback, parent=None):
        super().__init__("좌표 목록 판독", parent)
        self.get_keys_callback = get_keys_callback
        self.text = QPlainTextEdit()
        self.text.setPlaceholderText("좌표를 여러 줄로 붙여넣으세요. 예:\n126.9780, 37.5665\n37.5665 126.9780")
        btn = QPushButton("좌표 목록 판독")
        style_button(btn, role="lookup", width=144)
        btn.clicked.connect(self.parse_list)

        top = QWidget()
        top_layout = QVBoxLayout(top)
        top_layout.setContentsMargins(0, 0, 0, 0)
        top_layout.setSpacing(6)
        top_layout.addWidget(self.text)
        top_layout.addWidget(btn, 0, Qt.AlignLeft)
        top_layout.addLayout(self.top_filter_layout())

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)
        layout.addWidget(top, 0)
        layout.addWidget(self.table, 1)

    def parse_list(self) -> None:
        lines = [ln.strip() for ln in self.text.toPlainText().splitlines() if ln.strip()]
        vworld_key, juso_key, public_data_key, kakao_key, tmap_key = self.get_keys_callback()
        service = AddressSearchService(vworld_key, juso_key, public_data_key, kakao_key, tmap_key)
        self.state = BatchState()
        for idx, line in enumerate(lines, start=1):
            self.state.extend(service.search_coordinate(line, idx))
        self.update_table()
