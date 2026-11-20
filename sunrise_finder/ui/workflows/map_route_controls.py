# -*- coding: utf-8 -*-
"""지도·경로 탭의 경로 설정/작업순서 제어 패널."""
from __future__ import annotations

from PySide6.QtWidgets import QGridLayout, QGroupBox, QLabel


def build_route_control_box(tab, btn_assign, btn_export_csv) -> QGroupBox:
    box = QGroupBox("경로 설정 · 작업 순서")
    box.setObjectName("panelBox")
    grid = QGridLayout(box)
    grid.setContentsMargins(5, 5, 5, 5)
    grid.setHorizontalSpacing(6)
    grid.setVerticalSpacing(5)

    def field_label(text: str) -> QLabel:
        label = QLabel(text)
        label.setProperty("uiRole", "fieldLabel")
        return label

    grid.addWidget(tab.provider_chain_label, 0, 0, 1, 6)
    grid.addWidget(field_label("팀수"), 1, 0)
    grid.addWidget(tab.team_count_label, 1, 1)
    grid.addWidget(field_label("경로옵션"), 1, 2)
    grid.addWidget(tab.route_option_combo, 1, 3, 1, 3)
    grid.addWidget(field_label("분석모드"), 2, 0)
    grid.addWidget(tab.route_analysis_mode_combo, 2, 1, 1, 2)
    grid.addWidget(tab.expected_calls_label, 2, 3, 1, 3)
    grid.addWidget(tab.route_constraint_check, 3, 0)
    grid.addWidget(field_label("지점 상한"), 3, 1)
    grid.addWidget(tab.route_constraint_max_points, 3, 2)
    grid.addWidget(field_label("거리/이동시간"), 3, 3)
    limit_row = QGridLayout()
    limit_row.setContentsMargins(0, 0, 0, 0)
    limit_row.setHorizontalSpacing(4)
    limit_row.addWidget(tab.route_constraint_max_distance, 0, 0)
    limit_row.addWidget(tab.route_constraint_max_duration, 0, 1)
    grid.addLayout(limit_row, 3, 4, 1, 2)

    grid.addWidget(field_label("지점당 평균 조사"), 4, 0)
    grid.addWidget(tab.route_constraint_survey_minutes_per_point, 4, 1)
    grid.addWidget(field_label("팀 총시간 한도"), 4, 2)
    grid.addWidget(tab.route_constraint_max_total_work_duration, 4, 3)
    grid.addWidget(tab.route_constraint_time_formula, 4, 4, 1, 2)

    grid.addWidget(tab.route_constraint_work_window_check, 5, 0)
    grid.addWidget(field_label("시작"), 5, 1)
    grid.addWidget(tab.route_constraint_workday_start, 5, 2)
    grid.addWidget(field_label("종료"), 5, 3)
    grid.addWidget(tab.route_constraint_workday_end, 5, 4)
    grid.addWidget(field_label("당일 종료 기준"), 5, 5)

    primary = QGridLayout()
    primary.setContentsMargins(0, 0, 0, 0)
    primary.setHorizontalSpacing(6)
    for col, button in enumerate((btn_assign, tab.btn_plan, tab.btn_plan_selected, tab.btn_compare)):
        primary.addWidget(button, 0, col)
        primary.setColumnStretch(col, 1)
    grid.addLayout(primary, 6, 0, 1, 6)

    utility = QGridLayout()
    utility.setContentsMargins(0, 0, 0, 0)
    utility.setHorizontalSpacing(6)
    utility.addWidget(field_label("표시팀"), 0, 0)
    utility.addWidget(tab.route_team_combo, 0, 1)
    utility.addWidget(tab.btn_route_focus_clear, 0, 2)
    utility.addWidget(tab.btn_route_cancel, 0, 3)
    utility.addWidget(btn_export_csv, 0, 4)
    utility.addWidget(tab.btn_route_reset, 0, 5)
    utility.setColumnStretch(1, 1)
    for col in range(2, 6):
        utility.setColumnStretch(col, 1)
    grid.addLayout(utility, 7, 0, 1, 6)

    for col in (1, 3, 4, 5):
        grid.setColumnStretch(col, 1)
    return box
