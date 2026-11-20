# -*- coding: utf-8 -*-
"""공통 UI 위젯."""
from __future__ import annotations

from typing import Dict, List

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QGuiApplication
from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QMenu, QTableWidget, QTableWidgetItem

from ..constants import USER_RESULT_COLUMNS
from ..models import SearchResult


class ResultTable(QTableWidget):
    """주소↔좌표 변환 결과 테이블.

    내부 SearchResult는 그대로 보관하되 화면에는 사용자에게 필요한 최소 항목만 표시한다.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setColumnCount(len(USER_RESULT_COLUMNS))
        self.setHorizontalHeaderLabels(USER_RESULT_COLUMNS)
        header_tips = {
            "경도": "WGS84 / EPSG:4326 경도",
            "위도": "WGS84 / EPSG:4326 위도",
            "TM(X)": "주소의 경도를 기준으로 자동 선택한 Korea 2000 TM 원점의 X 좌표",
            "TM(Y)": "주소의 경도를 기준으로 자동 선택한 Korea 2000 TM 원점의 Y 좌표",
            "TM좌표계": "서부·중부·동부·동해 원점 및 EPSG 코드. 경도 126/128/130도를 경계로 자동 선택",
        }
        for idx, name in enumerate(USER_RESULT_COLUMNS):
            item = self.horizontalHeaderItem(idx)
            if item is not None and name in header_tips:
                item.setToolTip(header_tips[name])
        header = self.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Interactive)
        header.setStretchLastSection(False)
        # 주소는 줄바꿈으로 전체 내용을 확인하고 나머지 숫자 열은 한 줄로 유지한다.
        self.setWordWrap(True)
        self.setTextElideMode(Qt.ElideRight)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setAlternatingRowColors(True)
        self.verticalHeader().setVisible(False)
        self.verticalHeader().setDefaultSectionSize(36)
        self.horizontalHeader().setMinimumSectionSize(54)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.SelectedClicked | QAbstractItemView.EditKeyPressed)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self.show_context_menu)
        self._all_results: List[SearchResult] = []
        self._visible_results: List[SearchResult] = []
        self._rendering = False
        self._current_filter = "전체"
        self._width_refresh_pending = False
        self.itemChanged.connect(self._on_item_changed)

    def set_results(self, results: List[SearchResult]) -> None:
        self._all_results = list(results or [])
        self.apply_filter(self._current_filter)

    def append_results(self, results: List[SearchResult]) -> None:
        """새 결과만 증분 삽입한다.

        과거 구현은 한 행이 끝날 때마다 전체 결과를 지우고 다시 만들었다.
        대량 처리에서는 O(n²) UI 비용이 발생하므로 현재 필터에 해당하는 새 행만
        추가하고 행높이/열폭 계산도 짧은 debounce 후 한 번만 수행한다.
        """
        incoming = list(results or [])
        if not incoming:
            return
        self._all_results.extend(incoming)
        visible = [r for r in incoming if self._matches_filter(r, self._current_filter)]
        if not visible:
            return
        if not self._visible_results and self.rowCount() == 1 and self.item(0, 0) is not None:
            self.clearSpans()
            self.setRowCount(0)
        self._rendering = True
        try:
            for result in visible:
                self._visible_results.append(result)
                self._append_result_row(result)
        finally:
            self._rendering = False
        self._schedule_compact_widths()

    @staticmethod
    def _matches_filter(result: SearchResult, filter_name: str) -> bool:
        status = str(result.status)
        if filter_name == "성공만":
            return status.startswith("성공")
        if filter_name in {"미변환만", "실패만"}:
            return status.startswith("실패") or status.startswith("미처리")
        if filter_name == "후보다수":
            return "후보다수" in status or int(result.candidate_count or 0) > 1
        if filter_name == "API오류":
            return "API키" in status or "응답" in status
        if filter_name == "좌표오류":
            return "좌표" in status and status.startswith("실패")
        if filter_name == "구주소추적":
            return "구주소" in status or "구주소" in str(result.method) or "30년" in str(result.memo)
        if filter_name == "사용자중지":
            return "사용자중지" in status
        return True

    def apply_filter(self, filter_name: str) -> None:
        self._current_filter = str(filter_name or "전체")
        rows = [r for r in self._all_results if self._matches_filter(r, self._current_filter)]
        self._render_results(rows)

    def _append_result_row(self, result: SearchResult) -> None:
        editable_cols = {USER_RESULT_COLUMNS.index("지점명")}
        center_cols = {USER_RESULT_COLUMNS.index(c) for c in ("구분", "경도", "위도", "TM(X)", "TM(Y)", "TM좌표계") if c in USER_RESULT_COLUMNS}
        row_idx = self.rowCount()
        self.insertRow(row_idx)
        for col_idx, value in enumerate(result.to_user_row()):
            text = str(value)
            item = QTableWidgetItem(text)
            column_name = USER_RESULT_COLUMNS[col_idx]
            item.setTextAlignment(Qt.AlignCenter if col_idx in center_cols else (Qt.AlignLeft | Qt.AlignVCenter))
            if column_name in {"주소", "지점명"}:
                item.setToolTip(text)
            if col_idx not in editable_cols:
                item.setFlags(item.flags() & ~Qt.ItemIsEditable)
            self.setItem(row_idx, col_idx, item)
        self.setRowHeight(row_idx, 36)

    def _schedule_compact_widths(self) -> None:
        if self._width_refresh_pending:
            return
        self._width_refresh_pending = True
        QTimer.singleShot(140, self._run_scheduled_width_refresh)

    def _run_scheduled_width_refresh(self) -> None:
        self._width_refresh_pending = False
        self._apply_compact_widths()

    def _render_results(self, results: List[SearchResult]) -> None:
        self._visible_results = list(results or [])
        self._rendering = True
        try:
            self.clearSpans()
            self.setRowCount(0)
            if not self._visible_results:
                self.insertRow(0)
                hint = QTableWidgetItem("검색 결과가 없습니다. 주소/좌표를 입력하고 검색을 실행하세요.")
                hint.setTextAlignment(Qt.AlignCenter)
                hint.setFlags(Qt.NoItemFlags)
                self.setItem(0, 0, hint)
                if self.columnCount() > 1:
                    self.setSpan(0, 0, 1, self.columnCount())
                self.setRowHeight(0, 48)
                return
            for result in self._visible_results:
                self._append_result_row(result)
        finally:
            self._rendering = False
        self._apply_compact_widths()

    def _on_item_changed(self, item: QTableWidgetItem) -> None:
        if self._rendering or item is None:
            return
        row = item.row()
        col = item.column()
        if row < 0 or row >= len(self._visible_results):
            return
        result = self._visible_results[row]
        column_name = USER_RESULT_COLUMNS[col] if 0 <= col < len(USER_RESULT_COLUMNS) else ""
        if column_name == "지점명":
            result.point_name = item.text().strip()

    def _apply_compact_widths(self) -> None:
        """8개 핵심 컬럼을 기본 창 폭에서 판독 가능하게 배치한다.

        주소는 남는 폭을 우선 사용하고 줄바꿈한다. 경도·위도·TM 좌표는 숫자가
        잘리지 않는 고정폭을 사용한다.
        """
        header = self.horizontalHeader()
        header.setStretchLastSection(False)
        width_map = {
            "구분": 58,
            "지점명": 132,
            "경도": 104,
            "위도": 104,
            "TM(X)": 112,
            "TM(Y)": 112,
            "TM좌표계": 188,
        }
        for name, width in width_map.items():
            if name not in USER_RESULT_COLUMNS:
                continue
            idx = USER_RESULT_COLUMNS.index(name)
            header.setSectionResizeMode(idx, QHeaderView.Interactive)
            self.setColumnWidth(idx, width)
        address_idx = USER_RESULT_COLUMNS.index("주소")
        header.setSectionResizeMode(address_idx, QHeaderView.Stretch)
        self.setColumnWidth(address_idx, 360)
        self.resizeRowsToContents()
        for row in range(self.rowCount()):
            self.setRowHeight(row, max(36, self.rowHeight(row)))

    def selected_rows_data(self) -> List[List[str]]:
        rows = sorted({idx.row() for idx in self.selectedIndexes()})
        data: List[List[str]] = []
        for r in rows:
            data.append([self.item(r, c).text() if self.item(r, c) else "" for c in range(self.columnCount())])
        return data

    def show_context_menu(self, pos) -> None:
        menu = QMenu(self)
        act_cell = QAction("선택 셀 복사", self)
        act_row = QAction("선택 행 복사", self)
        act_addr = QAction("주소 복사", self)
        act_xy = QAction("WGS84 경도/위도 복사", self)
        act_tm = QAction("TM X/Y 복사", self)
        act_cell.triggered.connect(self.copy_selected_cells)
        act_row.triggered.connect(self.copy_selected_rows)
        act_addr.triggered.connect(lambda: self.copy_column_text("주소"))
        act_xy.triggered.connect(self.copy_xy)
        act_tm.triggered.connect(self.copy_tm_xy)
        for act in (act_cell, act_row, act_addr, act_xy, act_tm):
            menu.addAction(act)
        menu.exec(self.viewport().mapToGlobal(pos))

    def copy_selected_cells(self) -> None:
        indexes = sorted(self.selectedIndexes(), key=lambda x: (x.row(), x.column()))
        if not indexes:
            return
        rows: Dict[int, Dict[int, str]] = {}
        for idx in indexes:
            rows.setdefault(idx.row(), {})[idx.column()] = self.item(idx.row(), idx.column()).text() if self.item(idx.row(), idx.column()) else ""
        lines = []
        for r in sorted(rows):
            cols = rows[r]
            lines.append("\t".join(cols[c] for c in sorted(cols)))
        QGuiApplication.clipboard().setText("\n".join(lines))

    def copy_selected_rows(self) -> None:
        rows = self.selected_rows_data()
        if rows:
            text = "\t".join(USER_RESULT_COLUMNS) + "\n" + "\n".join("\t".join(r) for r in rows)
            QGuiApplication.clipboard().setText(text)

    def copy_column_text(self, column_name: str) -> None:
        col = USER_RESULT_COLUMNS.index(column_name)
        rows = self.selected_rows_data()
        if rows:
            QGuiApplication.clipboard().setText("\n".join(r[col] for r in rows))

    def copy_xy(self) -> None:
        x_col = USER_RESULT_COLUMNS.index("경도")
        y_col = USER_RESULT_COLUMNS.index("위도")
        rows = self.selected_rows_data()
        if rows:
            QGuiApplication.clipboard().setText("\n".join(f"{r[x_col]}\t{r[y_col]}" for r in rows))

    def copy_tm_xy(self) -> None:
        x_col = USER_RESULT_COLUMNS.index("TM(X)")
        y_col = USER_RESULT_COLUMNS.index("TM(Y)")
        zone_col = USER_RESULT_COLUMNS.index("TM좌표계")
        rows = self.selected_rows_data()
        if rows:
            QGuiApplication.clipboard().setText("\n".join(f"{r[x_col]}\t{r[y_col]}\t{r[zone_col]}" for r in rows))
