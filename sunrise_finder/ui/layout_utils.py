# -*- coding: utf-8 -*-
"""Sunrise Finder UI 레이아웃/버튼 표준 유틸리티."""
from __future__ import annotations

from collections.abc import Iterable

from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QPushButton, QSizePolicy, QWidget

BUTTON_HEIGHT = 29
BUTTON_MIN_WIDTH = 84
BUTTON_MAX_WIDTH = 190
BUTTON_ROW_SPACING = 5
BUTTON_GROUP_SPACING = 6

# 버튼 문구 길이에 따른 표준 폭 계단. 같은 그룹/행에서는 가장 긴 문구 기준으로 맞춘다.
WIDTH_TIERS = (84, 100, 116, 132, 154, 174, 190)

ROLE_BY_PURPOSE = {
    "search": "lookup",
    "route": "route",
    "export": "export",
    "project": "project",
    "update": "update",
    "neutral": "neutral",
    "danger": "danger",
    "primary": "primary",
}


def _text_width_hint(text: str) -> int:
    """한글 버튼 문구 기준 폭 힌트.

    실제 폰트 렌더링은 플랫폼별로 다르므로, 텍스트 길이를 폭 계단으로 환산한다.
    2~4자 버튼이 불필요하게 커지지 않되, 10자 이상 버튼은 잘리지 않도록 한다.
    """
    normalized = (text or "").replace("·", "").replace("/", "")
    # 한글은 평균 15~16px, 영문/숫자는 약간 좁게 본다. 최소 여백 포함.
    units = 0
    for ch in normalized:
        if ch.isspace():
            units += 4
        elif ord(ch) < 128:
            units += 9
        else:
            units += 15
    return min(BUTTON_MAX_WIDTH, max(BUTTON_MIN_WIDTH, units + 26))


def standard_button_width(texts: Iterable[str], minimum: int = BUTTON_MIN_WIDTH, maximum: int = BUTTON_MAX_WIDTH) -> int:
    need = max([_text_width_hint(t) for t in texts] or [minimum])
    for width in WIDTH_TIERS:
        if need <= width:
            return max(minimum, min(width, maximum))
    return maximum


def style_button(button: QPushButton, role: str = "neutral", width: int | None = None, expanding: bool = False) -> QPushButton:
    """버튼 역할·폭·높이를 표준화한다."""
    button.setProperty("buttonRole", ROLE_BY_PURPOSE.get(role, role))
    button.setMinimumHeight(BUTTON_HEIGHT)
    button.setMaximumHeight(BUTTON_HEIGHT)
    if width is None:
        width = standard_button_width([button.text()])
    if expanding:
        button.setMinimumWidth(min(width, BUTTON_MIN_WIDTH))
        button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
    else:
        button.setMinimumWidth(width)
        button.setMaximumWidth(width)
        button.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
    return button


def style_button_group(buttons: Iterable[QPushButton], role: str = "neutral", width: int | None = None, expanding: bool = False) -> list[QPushButton]:
    buttons = list(buttons)
    group_width = width or standard_button_width([b.text() for b in buttons])
    for button in buttons:
        style_button(button, role=role, width=group_width, expanding=expanding)
    return buttons


def style_mixed_button_group(button_roles: Iterable[tuple[QPushButton, str]], width: int | None = None, expanding: bool = False) -> list[QPushButton]:
    pairs = list(button_roles)
    group_width = width or standard_button_width([b.text() for b, _role in pairs])
    for button, role in pairs:
        style_button(button, role=role, width=group_width, expanding=expanding)
    return [button for button, _role in pairs]



def centered_cell_widget(widget: QWidget, margins: tuple[int, int, int, int] = (2, 0, 2, 0)) -> QWidget:
    """표 셀 위젯을 중앙 정렬하고 셀 경계 안에 고정한다."""
    host = QWidget()
    layout = QHBoxLayout(host)
    layout.setContentsMargins(*margins)
    layout.addStretch(1)
    layout.addWidget(widget)
    layout.addStretch(1)
    return host

def apply_toolbar_spacing(layout: QHBoxLayout) -> None:
    layout.setSpacing(BUTTON_ROW_SPACING)
    layout.setContentsMargins(0, 1, 0, 1)


def apply_button_grid_spacing(layout: QGridLayout) -> None:
    layout.setHorizontalSpacing(BUTTON_GROUP_SPACING)
    layout.setVerticalSpacing(6)
    layout.setContentsMargins(5, 6, 5, 5)


def style_hero_button(button: QPushButton, role: str = "primary", width: int | None = None, height: int = 38, expanding: bool = True) -> QPushButton:
    """이미지형 대시보드에서 쓰는 큰 실행 버튼."""
    style_button(button, role=role, width=width or standard_button_width([button.text()], minimum=132, maximum=190), expanding=expanding)
    button.setMinimumHeight(height)
    button.setMaximumHeight(height)
    button.setProperty("buttonSize", "hero")
    return button
