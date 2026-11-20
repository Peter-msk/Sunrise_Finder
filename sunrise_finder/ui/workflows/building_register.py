# -*- coding: utf-8 -*-
"""건축HUB 공개 API 자료조회 화면.

민원 발급 기능은 활성 애플리케이션 범위에서 제외하고
``archived_features/seumteo_v1_4_0``에 보관한다.
"""
from __future__ import annotations

import csv
import json
import re
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QFileDialog, QGridLayout, QGroupBox,
    QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox, QProgressBar,
    QPushButton, QScrollArea, QSizePolicy, QSplitter, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from sunrise_finder.constants import APP_FILE_BASENAME
from sunrise_finder.clients.building_register import BuildingRegisterClient
from sunrise_finder.integrations.api_registry import BUILDING_HUB_OPERATION_BY_KEY
from sunrise_finder.models import FieldSurveyState, SurveyPoint
from sunrise_finder.utils.text import normalize_address_text
from sunrise_finder.services.activity_log import ActivityLog
from sunrise_finder.services.building_hub_freshness import assess_refresh_candidate
from sunrise_finder.services.building_register_service import BuildingRegisterService
from sunrise_finder.ui.workflows.building_hub_result_view import BuildingHubResultView
from sunrise_finder.services.api_quota_service import api_quota_service
from sunrise_finder.services.task_coordinator import bind_qthread
from sunrise_finder.ui.workflows.building_register_usage import BuildingRegisterUsageMixin
from sunrise_finder.ui.layout_utils import apply_toolbar_spacing, style_mixed_button_group
from sunrise_finder.ui.styles import building_page_stylesheet
from sunrise_finder.ui.workflow_components import WorkflowPageHeader
from sunrise_finder.utils.paths import app_base_dir, now_file_stamp, open_folder
from sunrise_finder.workers.building_worker import BuildingRegisterWorker


# 일반 사용자는 건축HUB 내부 응답구조를 선택할 필요가 없다.
# 업무 판단에 필요한 핵심 열만 고정 표시하고 원본 JSON·내부 식별자는 UI에서 숨긴다.
HUB_BASE_COLUMNS = ("지점ID", "입력주소")
HUB_OPERATION_COLUMNS = {
    "basis": "기본개요",
    "recap_title": "총괄표제부",
    "title": "표제부",
    "floor": "층별개요",
    "attached_jibun": "부속지번",
    "exclusive_public_area": "전유공용면적",
    "sewage": "오수정화시설",
    "housing_price": "주택가격",
    "exclusive": "전유부",
    "region_zone": "지역지구구역",
}



class BuildingRegisterTab(BuildingRegisterUsageMixin, QWidget):
    """공공데이터포털 건축HUB의 제한된 공개 자료를 조회한다."""

    def __init__(self, shared_state: FieldSurveyState, get_keys_callback, activity_log: ActivityLog | None = None, parent=None):
        super().__init__(parent)
        self.setProperty("uiPage", "building")
        self.setStyleSheet(building_page_stylesheet())
        self.shared_state = shared_state
        self.get_keys_callback = get_keys_callback
        self.activity_log = activity_log or ActivityLog()
        self._table_updating = False
        self.building_worker: BuildingRegisterWorker | None = None
        self._building_target_ids: set[int] = set()
        # 건축HUB 직접조회 주소는 현장조사 통합 지점과 분리한다.
        # 음수 ID는 현재 프로젝트의 건축HUB 독립 조회결과를 식별하는 내부 키이며
        # 사용자가 명시적으로 '조회 주소를 지점으로 추가'를 누르기 전에는
        # shared_state.points에 들어가지 않는다.
        self._direct_query_points: dict[int, SurveyPoint] = {}
        self.building_operation_checks: dict[str, QCheckBox] = {}

        self.table = QTableWidget()
        self._configure_table(self.table)
        self.table.itemChanged.connect(self.on_building_table_changed)


        self.btn_query = QPushButton("전체 조회")
        self.btn_retry_failed = QPushButton("후보 재조회")
        self.btn_retry_failed.setEnabled(False)
        self.btn_retry_failed.setToolTip("실패·불완전·신선도 기준 경과 지점만 사용자 확인 후 다시 조회합니다.")
        self.btn_cancel_building = QPushButton("중지")
        self.btn_cancel_building.setEnabled(False)
        self.btn_result_csv = QPushButton("CSV")
        self.btn_reset_results = QPushButton("초기화")
        style_mixed_button_group(
            ((self.btn_query, "lookup"), (self.btn_retry_failed, "lookup"),
             (self.btn_cancel_building, "danger"), (self.btn_result_csv, "export"),
             (self.btn_reset_results, "neutral")),
            width=88,
        )
        self.btn_query.clicked.connect(self.query_buildings)
        self.btn_retry_failed.clicked.connect(self.retry_failed_buildings)
        self.btn_cancel_building.clicked.connect(self.cancel_building_query)
        self.btn_result_csv.clicked.connect(self.export_buildings_csv)
        self.btn_reset_results.clicked.connect(self.reset_building_results)

        self.direct_address_edit = QLineEdit()
        self.direct_address_edit.setPlaceholderText("도로명주소 또는 지번주소를 직접 입력하세요")
        self.filter_address_edit = self.direct_address_edit
        self.filter_point_combo = QComboBox()
        self.filter_point_combo.addItem("전체 지점")
        self.btn_direct_query = QPushButton("조회")
        self.btn_filter_query = QPushButton("조회")
        self.btn_add_direct_point = QPushButton("선택 주소를 지점으로 추가")
        self.btn_add_direct_point.setEnabled(False)
        self.btn_add_direct_point.setToolTip(
            "건축HUB 직접조회 결과는 자동으로 조사지점에 추가되지 않습니다. "
            "필요한 주소만 이 버튼으로 명시적으로 추가하세요."
        )
        style_mixed_button_group(
            ((self.btn_direct_query, "lookup"), (self.btn_filter_query, "lookup")),
            width=72, expanding=False,
        )
        style_mixed_button_group(
            ((self.btn_add_direct_point, "neutral"),), width=150, expanding=True,
        )
        self.btn_direct_query.clicked.connect(self.query_direct_address)
        self.btn_filter_query.clicked.connect(self.query_selected_point)
        self.btn_add_direct_point.clicked.connect(self.add_selected_hub_result_as_point)
        self.direct_address_edit.returnPressed.connect(self.query_direct_address)

        # Result cards stay on the wide right side; the address selector is embedded
        # under the lookup target on the left so no third horizontal column is created.
        self.result_view = BuildingHubResultView()
        self.result_view.setProperty("uiCard", "resultView")
        self.result_hint = self.result_view.summary_label
        self.result_view.pointSelected.connect(self._on_hub_result_selected)

        filter_box = QGroupBox("조회 대상")
        filter_box.setObjectName("panelBox")
        filter_box.setProperty("uiCard", "queryTarget")
        filter_box.setObjectName("panelBox")
        filter_layout = QVBoxLayout(filter_box)
        filter_layout.setContentsMargins(6, 7, 6, 6)
        filter_layout.setSpacing(5)
        direct_guide = QLabel("직접 조회는 건축물 확인용이며 조사지점에는 자동 추가되지 않습니다.")
        direct_guide.setProperty("uiRole", "hintText")
        direct_guide.setWordWrap(True)
        filter_layout.addWidget(direct_guide)
        lookup_grid = QGridLayout()
        lookup_grid.setContentsMargins(0, 0, 0, 0)
        lookup_grid.setHorizontalSpacing(5)
        lookup_grid.setVerticalSpacing(5)
        addr_label = QLabel("주소")
        addr_label.setFixedWidth(38)
        self.direct_address_edit.setMinimumWidth(190)
        self.direct_address_edit.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        lookup_grid.addWidget(addr_label, 0, 0)
        lookup_grid.addWidget(self.direct_address_edit, 0, 1)
        lookup_grid.addWidget(self.btn_direct_query, 0, 2)
        point_label = QLabel("지점")
        point_label.setFixedWidth(38)
        self.filter_point_combo.setMinimumWidth(190)
        self.filter_point_combo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        lookup_grid.addWidget(point_label, 1, 0)
        lookup_grid.addWidget(self.filter_point_combo, 1, 1)
        lookup_grid.addWidget(self.btn_filter_query, 1, 2)
        lookup_grid.setColumnMinimumWidth(0, 38)
        lookup_grid.setColumnMinimumWidth(2, 72)
        lookup_grid.setColumnStretch(1, 1)
        filter_layout.addLayout(lookup_grid)
        filter_box.setMinimumWidth(420)

        left_panel = QWidget()
        left_column = QVBoxLayout(left_panel)
        left_column.setContentsMargins(0, 0, 0, 0)
        left_column.setSpacing(6)
        left_column.addWidget(filter_box)
        left_column.addWidget(self.result_view.address_box, 1)
        left_column.addWidget(self.btn_add_direct_point)
        left_column.addWidget(self._make_building_operation_selector())
        left_scroll = QScrollArea()
        left_scroll.setWidgetResizable(True)
        left_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        left_scroll.setWidget(left_panel)
        left_scroll.setMinimumWidth(440)
        left_scroll.setMaximumWidth(500)

        self._reset_building_table_headers()

        # 기존 가로 표는 CSV·회귀호환용으로만 유지하고 사용자 화면에서는 숨긴다.
        self.table.setVisible(False)

        body = QSplitter(Qt.Horizontal)
        body.addWidget(left_scroll)
        body.addWidget(self.result_view)
        body.setSizes([460, 1020])
        body.setStretchFactor(0, 0)
        body.setStretchFactor(1, 1)
        body.setChildrenCollapsible(False)

        toolbar = QHBoxLayout()
        apply_toolbar_spacing(toolbar)
        toolbar.addWidget(self.btn_query)
        toolbar.addWidget(self.btn_retry_failed)
        toolbar.addWidget(self.btn_cancel_building)
        toolbar.addWidget(self.btn_result_csv)
        toolbar.addWidget(self.btn_reset_results)
        toolbar.addStretch(1)

        self.building_progress = QProgressBar()
        self.building_progress.setRange(0, 1)
        self.building_progress.setValue(0)
        self.building_progress.setVisible(False)
        self.building_status_label = QLabel("")
        self.building_status_label.setVisible(False)
        progress_row = QHBoxLayout()
        progress_row.setContentsMargins(0, 0, 0, 0)
        progress_row.setSpacing(6)
        progress_row.addWidget(self.building_progress, 2)
        progress_row.addWidget(self.building_status_label, 3)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(6)
        self.page_header = WorkflowPageHeader(
            "05", "건축HUB 자료조회",
            "선택한 건축HUB 공개자료를 조회하고 최종 조사결과만 한 표로 정리합니다.",
            "조회 대기",
        )
        layout.addWidget(self.page_header)
        layout.addLayout(toolbar)
        layout.addLayout(progress_row)
        layout.addWidget(body, 1)
        self.refresh_building_table()
    @staticmethod
    def _read_operation_payload(register) -> dict:
        try:
            value = json.loads(str(register.hub_raw_data_json or "{}"))
            return value if isinstance(value, dict) else {}
        except Exception:
            return {}

    @staticmethod
    def _operation_preview(items: list[dict], fallback: str = "") -> str:
        if not items:
            return str(fallback or "")[:700]
        preferred = (
            "platPlc", "roadPlatPlc", "bldNm", "mainPurpsCdNm", "dongNm",
            "flrNoNm", "hoNm", "area", "jijiguCdNm", "regstrKindCdNm",
        )
        values: list[str] = []
        first = items[0]
        for key in preferred:
            value = first.get(key)
            if value not in (None, ""):
                values.append(str(value))
            if len(values) >= 4:
                break
        if not values:
            values = [str(value) for value in list(first.values())[:4] if value not in (None, "")]
        text = " / ".join(values)
        if len(items) > 1:
            text += f" 외 {len(items)-1}건"
        return text[:700]

    def _operation_value(self, register, key: str) -> str:
        raw = self._read_operation_payload(register)
        result = raw.get(key) if isinstance(raw, dict) else None
        fallback_by_key = {
            "basis": register.basis_summary,
            "floor": register.floor_summary,
            "attached_jibun": register.attached_jibun_summary,
            "exclusive_public_area": register.exclusive_public_area_summary,
            "sewage": register.sewage_treatment_info,
            "housing_price": register.housing_price_summary,
            "exclusive": register.exclusive_summary,
            "region_zone": register.region_zone_summary,
        }
        if isinstance(result, dict):
            items = [item for item in (result.get("items") or []) if isinstance(item, dict)]
            if items:
                return self._operation_preview(items, fallback_by_key.get(key, ""))
            if result.get("ok"):
                return "조회결과없음"
            message = str(result.get("message") or result.get("status") or "조회실패")
            return message[:500]
        if key in {"recap_title", "title"}:
            values = [register.plat_plc, register.building_name, register.main_purpose, register.gross_area]
            return " / ".join(str(v) for v in values if v)[:700]
        return str(fallback_by_key.get(key, "") or "")[:700]


    def _configure_table(self, table: QTableWidget) -> None:
        table.setAlternatingRowColors(True)
        table.verticalHeader().setVisible(False)
        table.verticalHeader().setDefaultSectionSize(28)
        table.horizontalHeader().setMinimumSectionSize(54)
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.SelectedClicked | QAbstractItemView.EditKeyPressed)
        table.setWordWrap(False)
        table.setTextElideMode(Qt.ElideRight)
        table.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        table.horizontalHeader().setStretchLastSection(False)

    def _table_item(self, value, editable: bool = False, center: bool = False) -> QTableWidgetItem:
        item = QTableWidgetItem(str(value))
        if center:
            item.setTextAlignment(Qt.AlignCenter)
        if not editable:
            item.setFlags(item.flags() & ~Qt.ItemIsEditable)
        return item

    def _make_building_operation_selector(self) -> QGroupBox:
        """건축물대장정보 서비스의 공개 상세기능 10종을 선택한다."""
        tips = {
            "basis": "건축물대장 기본 식별·대장구분·위치 정보",
            "recap_title": "대지 또는 단지 단위 총괄 정보",
            "title": "동별 표제부의 용도·면적·층수·사용승인일",
            "floor": "층별 구조·용도·면적",
            "attached_jibun": "대표지번 외 부속지번",
            "exclusive_public_area": "집합건축물 호별 전유·공용면적",
            "sewage": "오수정화시설 형식·용량",
            "housing_price": "건축물대장 연계 주택가격",
            "exclusive": "집합건축물 전유부 동·층·호 정보",
            "region_zone": "대장에 기록된 지역·지구·구역",
        }
        box = QGroupBox("건축HUB 실제 조회 항목 · 전체 10종")
        box.setObjectName("panelBox")
        box.setProperty("uiCard", "operationSelector")
        grid = QGridLayout(box)
        grid.setContentsMargins(7, 9, 7, 7)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(5)
        for idx, key in enumerate(BuildingRegisterClient.DEFAULT_OPERATIONS):
            label = BuildingRegisterClient.OPERATION_LABELS[key]
            chk = QCheckBox(label)
            operation = BUILDING_HUB_OPERATION_BY_KEY.get(key)
            chk.setChecked(bool(operation.default_selected) if operation is not None else True)
            chk.setToolTip(f"{BuildingRegisterClient.OPERATION_ENDPOINTS[key]} · {tips.get(key, '')}")
            self.building_operation_checks[key] = chk
            chk.toggled.connect(self.refresh_building_table)
            grid.addWidget(chk, idx // 2, idx % 2)
        btn_all = QPushButton("전체 선택")
        btn_none = QPushButton("전체 해제")
        style_mixed_button_group(((btn_all, "neutral"), (btn_none, "neutral")), width=90, expanding=True)
        btn_all.clicked.connect(lambda: self._set_all_building_operations(True))
        btn_none.clicked.connect(lambda: self._set_all_building_operations(False))
        grid.addWidget(btn_all, 5, 0)
        grid.addWidget(btn_none, 5, 1)
        note = QLabel("필요한 항목만 선택하면 조회시간과 API 호출량을 줄일 수 있습니다.")
        note.setProperty("uiRole", "hintText")
        note.setWordWrap(True)
        note.setMinimumHeight(34)
        grid.addWidget(note, 6, 0, 1, 2)
        return box

    def _set_all_building_operations(self, checked: bool) -> None:
        for chk in self.building_operation_checks.values():
            chk.setChecked(bool(checked))

    def _selected_building_operations(self) -> list[str]:
        return [key for key in BuildingRegisterClient.DEFAULT_OPERATIONS
                if self.building_operation_checks.get(key) and self.building_operation_checks[key].isChecked()]

    def _selected_building_columns(self) -> list[str]:
        columns = list(HUB_BASE_COLUMNS)
        columns.extend(HUB_OPERATION_COLUMNS[key] for key in self._selected_building_operations())
        columns.extend(["조회상태", "메모"])
        return columns

    def _reset_building_table_headers(self) -> list[str]:
        columns = self._selected_building_columns()
        self.table.setColumnCount(len(columns))
        self.table.setHorizontalHeaderLabels(columns)
        if hasattr(self, "result_hint"):
            self.result_hint.setText(f"선택 자료 {len(self._selected_building_operations())}종 · 조사결과 {len(self.shared_state.building_registers)}건")
        return columns

    def _apply_building_table_widths(self) -> None:
        header_view = self.table.horizontalHeader()
        operation_labels = set(HUB_OPERATION_COLUMNS.values())
        for idx in range(self.table.columnCount()):
            header = self.table.horizontalHeaderItem(idx).text() if self.table.horizontalHeaderItem(idx) else ""
            if header == "지점ID":
                header_view.setSectionResizeMode(idx, QHeaderView.Fixed)
                self.table.setColumnWidth(idx, 60)
            elif header == "입력주소":
                header_view.setSectionResizeMode(idx, QHeaderView.Fixed)
                self.table.setColumnWidth(idx, 220)
            elif header == "조회상태":
                header_view.setSectionResizeMode(idx, QHeaderView.Fixed)
                self.table.setColumnWidth(idx, 88)
            elif header == "메모":
                header_view.setSectionResizeMode(idx, QHeaderView.Stretch)
            elif header in operation_labels:
                header_view.setSectionResizeMode(idx, QHeaderView.Stretch)
            else:
                header_view.setSectionResizeMode(idx, QHeaderView.Interactive)
                self.table.setColumnWidth(idx, 120)

    def _refresh_filter_point_combo(self) -> None:
        current = self.filter_point_combo.currentText()
        self.filter_point_combo.blockSignals(True)
        self.filter_point_combo.clear()
        self.filter_point_combo.addItem("전체 지점")
        for point in self.shared_state.points:
            self.filter_point_combo.addItem(point.name or f"지점 {point.point_id}")
        idx = self.filter_point_combo.findText(current)
        self.filter_point_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.filter_point_combo.blockSignals(False)

    def _selected_points_from_combo(self) -> list[SurveyPoint]:
        points = list(self.shared_state.points)
        selected_point = self.filter_point_combo.currentText()
        if selected_point and selected_point != "전체 지점":
            points = [p for p in points if (p.name or f"지점 {p.point_id}") == selected_point]
        return points

    @staticmethod
    def _normalize_direct_address(address: str) -> str:
        return normalize_address_text(address)

    @classmethod
    def _address_identity(cls, address: str) -> str:
        text = cls._normalize_direct_address(address)
        road = re.search(r"([가-힣0-9]+(?:대로|로|길))\s*(\d+(?:-\d+)?)", text)
        if road:
            return re.sub(r"\s+", "", f"{road.group(1)}{road.group(2)}")
        parcel = re.search(r"([가-힣0-9]+(?:읍|면|동|리|가))\s*((?:산\s*)?\d+(?:-\d+)?)\s*$", text)
        if parcel:
            return re.sub(r"\s+", "", f"{parcel.group(1)}{parcel.group(2)}")
        return re.sub(r"\s+", "", text)

    def _next_direct_query_id(self) -> int:
        ids: list[int] = []
        ids.extend(int(p.point_id) for p in self._direct_query_points.values())
        ids.extend(
            int(r.point_id) for r in self.shared_state.building_registers
            if int(getattr(r, "point_id", 0) or 0) <= 0
        )
        return min(ids or [0]) - 1

    def _direct_point_for_address(self, address: str) -> SurveyPoint:
        """건축HUB 직접조회 전용 임시 대상을 만든다.

        이 객체는 작업용 ``shared_state.points``에 추가하지 않는다. 동일 주소의
        기존 독립 조회결과가 있으면 같은 음수 ID를 재사용한다.
        """
        normalized = self._normalize_direct_address(address)
        identity = self._address_identity(normalized)

        for point in self._direct_query_points.values():
            if self._address_identity(point.address()) == identity:
                return point

        for register in self.shared_state.building_registers:
            register_id = int(getattr(register, "point_id", 0) or 0)
            if register_id > 0:
                continue
            candidates = (
                getattr(register, "input_address", ""),
                getattr(register, "road_plat_plc", ""),
                getattr(register, "plat_plc", ""),
            )
            if any(value and self._address_identity(str(value)) == identity for value in candidates):
                # Never trust a previously returned HUB address when the user is
                # explicitly re-querying the typed address. Older builds could attach
                # the first JUSO candidate and persist an unrelated parcel. Rebuild the
                # temporary target from the input and resolve it again through JUSO.
                is_road = bool(re.search(r"[가-힣0-9](?:대로|로|길)\s*\d", normalized))
                point = SurveyPoint(
                    point_id=register_id,
                    name="건축HUB 직접조회",
                    original_input=normalized,
                    road_address=normalized if is_road else "",
                    jibun_address="" if is_road else normalized,
                    source_api="BUILDING_HUB_LOOKUP_ONLY",
                    memo="건축HUB 독립 직접조회 대상 · 입력주소 재검증",
                )
                self._direct_query_points[register_id] = point
                return point

        point_id = self._next_direct_query_id()
        is_road = bool(re.search(r"[가-힣0-9](?:대로|로|길)\s*\d", normalized))
        point = SurveyPoint(
            point_id=point_id,
            name="건축HUB 직접조회",
            original_input=normalized,
            road_address=normalized if is_road else "",
            jibun_address="" if is_road else normalized,
            source_api="BUILDING_HUB_LOOKUP_ONLY",
            memo="건축HUB 독립 직접조회 대상(조사지점 아님)",
        )
        self._direct_query_points[point_id] = point
        return point

    def select_point_id(self, point_id: str) -> None:
        values = [part.strip() for part in str(point_id or "").split(",") if part.strip()]
        if not values:
            return
        try:
            self.result_view.select_point(int(values[0]))
        except ValueError:
            return

    def _selected_hub_register(self):
        point_id = int(self.result_view.current_point_id() or 0)
        return next(
            (row for row in self.shared_state.building_registers if int(row.point_id) == point_id),
            None,
        )

    def _matching_shared_point(self, *addresses: str) -> SurveyPoint | None:
        identities = {self._address_identity(value) for value in addresses if str(value or "").strip()}
        identities.discard("")
        for point in self.shared_state.points:
            point_values = (point.original_input, point.road_address, point.jibun_address, point.address())
            if any(self._address_identity(value) in identities for value in point_values if str(value or "").strip()):
                return point
        return None

    def _on_hub_result_selected(self, _point_id: int) -> None:
        self._update_add_point_button()

    def _update_add_point_button(self) -> None:
        register = self._selected_hub_register()
        direct_result = register is not None and int(getattr(register, "point_id", 0) or 0) <= 0
        self.btn_add_direct_point.setEnabled(bool(direct_result) and not self.is_query_running())
        self.btn_add_direct_point.setText("선택 주소를 지점으로 추가")
        if direct_result:
            tooltip = "선택한 직접조회 주소를 사용자가 명시적으로 통합 지점에 추가합니다."
        elif register is not None:
            tooltip = "이 결과는 이미 통합 지점에 연결되어 있습니다."
        else:
            tooltip = "왼쪽 조회 주소 목록에서 직접조회 결과를 선택하세요."
        self.btn_add_direct_point.setToolTip(tooltip)

    def add_selected_hub_result_as_point(self) -> None:
        """사용자가 선택한 직접조회 결과만 명시적으로 통합 지점으로 승격한다."""
        register = self._selected_hub_register()
        if register is None or int(getattr(register, "point_id", 0) or 0) > 0:
            QMessageBox.information(self, "직접조회 결과 선택", "왼쪽 주소 목록에서 직접조회 결과를 선택하세요.")
            return

        old_id = int(register.point_id)
        addresses = (register.input_address, register.road_plat_plc, register.plat_plc)
        existing = self._matching_shared_point(*addresses)
        if existing is not None:
            new_point = existing
            action_text = f"기존 통합 지점 '{existing.name}'에 건축HUB 결과를 연결했습니다."
        else:
            positive_ids = [int(p.point_id) for p in self.shared_state.points if int(p.point_id) > 0]
            new_id = max(positive_ids or [0]) + 1
            official_road = str(register.road_plat_plc or "").strip()
            official_jibun = str(register.plat_plc or "").strip()
            payload = self._read_operation_payload(register)
            meta = payload.get("_meta") if isinstance(payload.get("_meta"), dict) else {}
            parcel_count = int(meta.get("parcel_count", 0) or 0)
            multi_parcel = parcel_count > 1
            new_point = SurveyPoint(
                point_id=new_id,
                name=f"지점 {new_id}",
                original_input=str(register.input_address or official_road or official_jibun),
                road_address=official_road or str(register.input_address or ""),
                jibun_address="" if multi_parcel else official_jibun,
                source_api="BUILDING_HUB_MANUAL_ADD",
                review_required="Y",
                memo=(
                    f"건축HUB 직접조회 결과에서 사용자가 지점으로 추가 · 연결대지 {parcel_count}필지 · "
                    "도로명주소/좌표 확인 필요"
                    if multi_parcel else
                    "건축HUB 직접조회 결과에서 사용자가 지점으로 추가 · 주소/좌표 확인 필요"
                ),
                sigungu_code="" if multi_parcel else str(register.sigungu_code or ""),
                bjdong_code="" if multi_parcel else str(register.bjdong_code or ""),
                plat_gb_cd="" if multi_parcel else str(register.plat_gb_cd or ""),
                bun="" if multi_parcel else str(register.bun or ""),
                ji="" if multi_parcel else str(register.ji or ""),
            )
            if not new_point.road_address and not new_point.jibun_address:
                normalized = self._normalize_direct_address(register.input_address)
                if re.search(r"[가-힣0-9](?:대로|로|길)\s*\d", normalized):
                    new_point.road_address = normalized
                else:
                    new_point.jibun_address = normalized
            self.shared_state.points.append(new_point)
            action_text = (
                f"'{new_point.address()}'을 통합 지점으로 추가했습니다.\n\n"
                + (f"이 도로명주소에는 연결 대지 {parcel_count}필지가 있어 하나의 지번을 자동 지정하지 않았습니다.\n" if multi_parcel else "")
                + "건축HUB 조회에는 좌표가 포함되지 않으므로 주소·좌표 변환 탭에서 좌표를 확인한 뒤 "
                "지도·경로·사진 작업에 사용하세요."
            )

        # 직접조회 결과를 명시적으로 선택한 통합 지점에 연결한다.
        self.shared_state.building_registers = [
            row for row in self.shared_state.building_registers
            if int(row.point_id) not in {int(new_point.point_id)}
        ]
        register.point_id = int(new_point.point_id)
        self.shared_state.building_registers.append(register)
        self.shared_state.building_registers.sort(key=lambda row: int(row.point_id))
        self._direct_query_points.pop(old_id, None)
        self._refresh_filter_point_combo()
        self.refresh_building_table()
        self.result_view.select_point(int(new_point.point_id))
        self.activity_log.add("건축HUB 결과 지점 추가", action_text.replace("\n", " "))
        QMessageBox.information(self, "지점 추가 완료", action_text)

    def is_query_running(self) -> bool:
        return self.building_worker is not None and self.building_worker.isRunning()

    def _set_building_busy(self, active: bool, total: int = 0) -> None:
        self.btn_query.setEnabled(not active)
        if active:
            self.btn_retry_failed.setEnabled(False)
        else:
            self._update_retry_button()
        self.btn_direct_query.setEnabled(not active)
        self.btn_filter_query.setEnabled(not active)
        if active:
            self.btn_add_direct_point.setEnabled(False)
        self.btn_cancel_building.setEnabled(active)
        self.btn_result_csv.setEnabled(not active)
        self.btn_reset_results.setEnabled(not active)
        self.direct_address_edit.setEnabled(not active)
        self.filter_point_combo.setEnabled(not active)
        for chk in self.building_operation_checks.values():
            chk.setEnabled(not active)
        self.building_progress.setVisible(active)
        self.building_status_label.setVisible(active)
        if active:
            self.building_progress.setRange(0, max(1, total))
            self.building_progress.setValue(0)
            self.building_progress.setFormat("0/%m")
            self.building_status_label.setText("건축HUB 조회 준비 중…")
            self.page_header.set_status(f"조회 중 0/{max(1, total)}", "warning")
        else:
            self.building_progress.setVisible(False)
            self.building_status_label.setVisible(False)
            register_count = len(self.shared_state.building_registers)
            self.page_header.set_status(f"조회 결과 {register_count}", "success" if register_count else "neutral")
            self._update_add_point_button()

    def _start_building_query(self, target_points: list[SurveyPoint], *, direct_mode: bool = False) -> None:
        if self.is_query_running():
            return
        operations = self._selected_building_operations()
        if not operations:
            QMessageBox.warning(self, "조회 항목 없음", "'건축HUB 실제 조회 항목'에서 하나 이상 선택하세요.")
            return
        _vworld_key, juso_key, public_data_key, _kakao_key, _tmap_key = self.get_keys_callback()
        if not target_points:
            QMessageBox.warning(self, "조회 대상 없음", "조회할 주소 또는 통합 지점을 선택하세요.")
            return
        if not public_data_key:
            QMessageBox.warning(
                self,
                "건축HUB 키 필요",
                "공공데이터포털 건축HUB 활용신청 후 발급받은 일반 인증키(Decoding)가 필요합니다.\n\n"
                "api_key.txt의 PUBLIC_DATA_API_KEY 값을 확인하세요.",
            )
            return
        budget = BuildingRegisterService.estimate_call_budget(len(target_points), operations)
        budget_text = (
            f"대상 {budget['points']}건 × 조회항목 {budget['operations']}개 = 기본 {budget['base_calls']}회, "
            f"추가 페이지 포함 권장 여유 {budget['recommended_calls']}회 · 관련 대지는 주소확인 후 합산"
        )
        try:
            usage = api_quota_service().snapshot().get("BUILDING_HUB")
            remaining = int(usage.daily_remaining) if usage and usage.daily_remaining >= 0 else -1
        except Exception:
            remaining = -1
        if remaining >= 0:
            budget_text += f" · 이 PC 로컬 안전예산 잔여 {remaining:,}회"
            if budget["recommended_calls"] > remaining:
                QMessageBox.warning(
                    self, "건축HUB 안전예산 부족",
                    budget_text + "\n\n선택 항목 또는 대상 지점을 줄이거나 다음 초기화 후 조회하세요.",
                )
                return
        if budget["recommended_calls"] >= 100:
            answer = QMessageBox.question(
                self,
                "건축HUB 호출량 확인",
                budget_text + "\n\n공공데이터포털 호출량을 사용합니다. 계속 조회하시겠습니까?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if answer != QMessageBox.Yes:
                return
        self.building_status_label.setText(budget_text)

        unresolved_direct = any(
            not (str(getattr(p, "sigungu_code", "") or "").strip()
                 and str(getattr(p, "bjdong_code", "") or "").strip()
                 and str(getattr(p, "bun", "") or "").strip())
            for p in target_points
        )
        if unresolved_direct and not juso_key:
            QMessageBox.warning(
                self,
                "주소 변환 키 필요",
                "처음 입력한 주소를 건축HUB 자료조회코드로 변환하려면 JUSO_API_KEY가 필요합니다. "
                "입력 주소를 건축HUB 조회용 위치정보로 확인하기 위해 주소검색 연결정보가 필요합니다. "
                "주소검색 확인이 끝난 뒤 건축HUB를 호출합니다. "
                "한 번 정상 조회되어 코드가 저장된 주소는 이후 PUBLIC_DATA_API_KEY만으로 다시 조회할 수 있습니다.",
            )
            return
        self._building_target_ids = {int(p.point_id) for p in target_points}
        self.building_worker = BuildingRegisterWorker(
            target_points,
            public_data_key=public_data_key,
            juso_key=juso_key,
            operations=operations,
            parent=self,
            max_workers=2,
            operation_workers=2,
        )
        self.building_worker.progress.connect(self.on_building_progress)
        self.building_worker.finished_ok.connect(self.on_building_finished)
        self.building_worker.cancelled.connect(self.on_building_cancelled)
        self.building_worker.error.connect(self.on_building_error)
        self.building_worker.finished.connect(self._cleanup_building_worker)
        self._set_building_busy(True, len(target_points))
        bind_qthread(self.building_worker, "building_hub", total=len(target_points))
        self.building_worker.start()

    @staticmethod
    def _failed_building_status(status: str) -> bool:
        value = str(status or "")
        return (
            any(token in value for token in ("실패", "오류", "주소불일치", "API키없음", "파라미터부족"))
            or value in {"주소파라미터미확인", "요청오류", "사용자중지"}
        )

    def _retry_candidate_building_ids(self) -> set[int]:
        return {
            int(row.point_id) for row in self.shared_state.building_registers
            if self._failed_building_status(row.status) or assess_refresh_candidate(row)["candidate"]
        }

    def _update_retry_button(self) -> None:
        candidates = self._retry_candidate_building_ids()
        self.btn_retry_failed.setEnabled(bool(candidates) and not self.is_query_running())
        self.btn_retry_failed.setToolTip(
            f"실패·불완전·신선도 기준 경과 지점 {len(candidates)}건을 사용자가 선택해 다시 조회합니다."
            if candidates else "현재 재조회 후보가 없습니다."
        )

    def retry_failed_buildings(self) -> None:
        if self.is_query_running():
            return
        candidate_ids = self._retry_candidate_building_ids()
        if not candidate_ids:
            QMessageBox.information(self, "재조회 대상 없음", "실패·불완전·오래된 건축HUB 재조회 후보가 없습니다.")
            return
        shared = {int(point.point_id): point for point in self.shared_state.points}
        shared.update(self._direct_query_points)
        targets = [shared[point_id] for point_id in sorted(candidate_ids) if point_id in shared]
        if not targets:
            QMessageBox.warning(self, "재조회 불가", "재조회 후보와 연결된 현재 조회 대상을 찾지 못했습니다.")
            return
        self._start_building_query(targets, direct_mode=all(int(p.point_id) <= 0 for p in targets))

    def query_buildings(self) -> None:
        """상단 버튼: 통합 지점 전체 조회(기존 동작 호환)."""
        points = list(self.shared_state.points)
        if not points:
            QMessageBox.warning(
                self,
                "통합 지점 없음",
                "전체 조회할 통합 지점이 없습니다. 왼쪽 '직접 주소'는 건축물 독립 조회용으로 사용할 수 있으며, 자동으로 조사지점에 추가되지 않습니다.",
            )
            return
        self._start_building_query(points)

    def query_selected_point(self) -> None:
        points = self._selected_points_from_combo()
        if self.filter_point_combo.currentText() == "전체 지점":
            QMessageBox.information(self, "지점 선택", "통합 지점 목록에서 한 지점을 선택하거나 상단 '전체 지점 조회'를 사용하세요.")
            return
        self._start_building_query(points)

    def query_direct_address(self) -> None:
        address = self._normalize_direct_address(self.direct_address_edit.text())
        if not address:
            QMessageBox.warning(self, "주소 입력 필요", "조회할 도로명주소 또는 지번주소를 입력하세요.")
            self.direct_address_edit.setFocus()
            return
        if len(address) < 5 or not re.search(r"[가-힣]", address):
            QMessageBox.warning(self, "주소 확인", "시·도/시·군·구/도로명 또는 법정동과 건물번호·지번이 포함된 정확한 주소를 입력하세요.")
            return
        point = self._direct_point_for_address(address)
        self._start_building_query([point], direct_mode=True)

    def cancel_building_query(self) -> None:
        if self.is_query_running():
            self.btn_cancel_building.setEnabled(False)
            self.building_status_label.setText("현재 지점 조회가 끝나는 즉시 중지합니다…")
            self.building_worker.request_cancel()

    def on_building_progress(self, done: int, total: int, point_name: str, status: str) -> None:
        self.building_progress.setRange(0, max(1, total))
        self.building_progress.setValue(done)
        self.building_progress.setFormat(f"{done}/{total}")
        self.building_status_label.setText(f"{point_name}: {status}")
        self.page_header.set_status(f"조회 중 {done}/{max(1, total)}", "warning")

    def _merge_building_rows(self, rows: list, replace_ids: set[int]) -> None:
        kept = [r for r in self.shared_state.building_registers if int(r.point_id) not in replace_ids]
        self.shared_state.building_registers = kept + list(rows)
        self.shared_state.building_registers.sort(key=lambda r: int(r.point_id))

        # 통합 지점 조회 결과는 해당 지점에 대장 파라미터를 보강한다.
        # 직접조회(음수 ID)는 독립 조회용 임시 객체에만 보강하며 shared_state.points에는 넣지 않는다.
        points_by_id = {int(p.point_id): p for p in self.shared_state.points}
        points_by_id.update(self._direct_query_points)
        for row in rows:
            point = points_by_id.get(int(row.point_id))
            if point is None:
                continue
            if str(getattr(row, "status", "") or "") == "주소불일치":
                continue
            point.sigungu_code = row.sigungu_code or point.sigungu_code
            point.bjdong_code = row.bjdong_code or point.bjdong_code
            point.plat_gb_cd = row.plat_gb_cd or point.plat_gb_cd
            point.bun = row.bun or point.bun
            point.ji = row.ji or point.ji
            if row.road_plat_plc:
                point.road_address = row.road_plat_plc
            if row.plat_plc:
                point.jibun_address = row.plat_plc
        self._refresh_filter_point_combo()
        self.refresh_building_table()

    def on_building_finished(self, rows: list) -> None:
        self._merge_building_rows(rows, set(self._building_target_ids))
        ok = sum(1 for r in rows if r.status == "조회성공")
        empty = sum(1 for r in rows if r.status == "조회결과없음")
        failed = len(rows) - ok - empty
        self.activity_log.add("건축HUB 자료조회", f"{len(rows)}건 처리, 결과 {ok}건, 결과없음 {empty}건, 확인필요 {failed}건")
        self.page_header.set_status(f"조회 완료 · 결과 {ok}건", "success" if failed == 0 else "warning")
        self.building_status_label.setVisible(True)
        self.building_status_label.setText(f"대상 {len(rows)}건 · 결과 {ok}건 · 결과없음 {empty}건 · 확인필요 {failed}건")
        event = self._record_building_usage(
            "completed", len(rows), f"대상 {len(rows)}건 / 선택항목 {len(self._selected_building_operations())}개"
        )
        self.building_status_label.setText(
            self.building_status_label.text() +
            f" · 실제호출 {event['actual_requests']} · 캐시 {event['cache_hits']}"
        )
        self._update_retry_button()
        QMessageBox.information(self, "건축HUB 조회 완료", f"조회가 완료되었습니다. 최종 조사결과 {ok}건을 표에 반영했습니다.")

    def on_building_cancelled(self, rows: list) -> None:
        completed_ids = {int(r.point_id) for r in rows}
        if rows:
            self._merge_building_rows(rows, completed_ids)
        self.activity_log.add("건축HUB 자료조회 중지", f"완료 결과 {len(rows)}건까지 보존")
        event = self._record_building_usage("cancelled", len(rows), "사용자 중지")
        QMessageBox.information(
            self, "조회 중지",
            f"건축HUB 자료조회를 중지했습니다. 완료된 {len(rows)}건은 보존했습니다.\n"
            f"실제 API 요청 {event['actual_requests']}건 · 캐시 {event['cache_hits']}건",
        )

    def on_building_error(self, detail: str) -> None:
        self.activity_log.add("건축HUB 자료조회 오류", detail.splitlines()[-1] if detail else "알 수 없는 오류")
        event = self._record_building_usage("error", 0, str(detail or "건축HUB 오류")[-240:])
        QMessageBox.critical(
            self, "건축HUB 자료조회 오류",
            (detail or "알 수 없는 오류")[-1600:] +
            f"\n\n실제 API 요청 {event['actual_requests']}건 · 재시도 {event['retries']}건",
        )

    def _cleanup_building_worker(self) -> None:
        worker = self.building_worker
        self.building_worker = None
        self._building_target_ids = set()
        self._set_building_busy(False)
        if worker is not None:
            worker.deleteLater()

    def refresh_building_table(self, *_args) -> None:
        self._refresh_filter_point_combo()
        columns = self._reset_building_table_headers()
        selected_operations = self._selected_building_operations()
        self._table_updating = True
        self.table.setUpdatesEnabled(False)
        try:
            self.table.setRowCount(0)
            for register in self.shared_state.building_registers:
                row = self.table.rowCount()
                self.table.insertRow(row)
                display_id = register.point_id if int(register.point_id) > 0 else "직접조회"
                values = [display_id, register.input_address]
                values.extend(self._operation_value(register, key) for key in selected_operations)
                values.extend([register.status, register.memo])
                for col, value in enumerate(values):
                    header = columns[col]
                    item = self._table_item(value, editable=(header == "메모"), center=(header in {"지점ID", "조회상태"}))
                    item.setToolTip(str(value))
                    self.table.setItem(row, col, item)
        finally:
            self._table_updating = False
            self.table.setUpdatesEnabled(True)
        self._apply_building_table_widths()
        self.result_view.set_records(self.shared_state.building_registers, selected_operations)
        self._update_add_point_button()
        self._update_retry_button()

    def on_building_table_changed(self, item: QTableWidgetItem) -> None:
        if self._table_updating or item is None:
            return
        row = item.row()
        col = item.column()
        if row < 0 or row >= len(self.shared_state.building_registers):
            return
        header = self.table.horizontalHeaderItem(col).text() if self.table.horizontalHeaderItem(col) else ""
        if header == "메모":
            self.shared_state.building_registers[row].memo = item.text().strip()

    def reset_building_results(self) -> None:
        if self.is_query_running():
            QMessageBox.information(self, "조회 진행 중", "조회가 끝나거나 중지된 뒤 결과를 초기화하세요.")
            return
        if not self.shared_state.building_registers:
            self.result_view.clear()
            self.page_header.set_status("조회 결과 0", "neutral")
            return
        answer = QMessageBox.question(
            self,
            "건축HUB 결과 초기화",
            "현재 건축HUB 조사결과를 모두 삭제하시겠습니까?\n\n"
            "주소·좌표 탭에서 만든 통합 지점과 API 캐시는 유지됩니다. ",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        self.shared_state.building_registers.clear()
        self._direct_query_points.clear()
        self.direct_address_edit.clear()
        self._refresh_filter_point_combo()
        self.refresh_building_table()
        self.page_header.set_status("조회 결과 0", "neutral")
        self.activity_log.add("건축HUB 결과 초기화", "건축HUB 독립 조회결과 삭제 · 통합 지점 유지")

    def _save_csv_path(self, suffix: str) -> Path | None:
        default = app_base_dir() / f"{APP_FILE_BASENAME}_{suffix}_{now_file_stamp()}.csv"
        path, _ = QFileDialog.getSaveFileName(self, "CSV 내보내기", str(default), "CSV Files (*.csv)")
        return Path(path) if path else None

    def export_buildings_csv(self) -> None:
        path = self._save_csv_path("건축HUB_조사결과")
        if not path:
            return
        columns = self._selected_building_columns()
        selected_operations = self._selected_building_operations()
        with path.open("w", newline="", encoding="utf-8-sig") as handle:
            writer = csv.writer(handle)
            writer.writerow(columns)
            for register in self.shared_state.building_registers:
                display_id = register.point_id if int(register.point_id) > 0 else "직접조회"
                values = [display_id, register.input_address]
                values.extend(self._operation_value(register, key) for key in selected_operations)
                values.extend([register.status, register.memo])
                writer.writerow(values)
        open_folder(path)
