# -*- coding: utf-8 -*-
"""워크플로 전반에서 재사용하는 정보계층·상태 표시 위젯."""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout

HEADER_QSS = r"""
QFrame#workflowPageHeader { background: #FFFFFF; border: 1px solid #C4D6E8; border-radius: 10px; }
QLabel#workflowStepPill { background: #063B66; color: #FFFFFF; border-radius: 8px; padding: 5px 7px; font-size: 9.5pt; font-weight: 900; }
QLabel#workflowPageTitle { color: #063B66; font-size: 11.2pt; font-weight: 900; }
QLabel#workflowPageSubtitle { color: #536B80; font-size: 9.1pt; font-weight: 650; }
QLabel#workflowStatusBadge { background: #EAF2FB; color: #063B66; border: 1px solid #B8CEE2; border-radius: 9px; padding: 4px 8px; font-weight: 850; }
QLabel#workflowStatusBadge[statusTone="success"] { background: #E7F7ED; color: #087A3C; border-color: #A8DDBB; }
QLabel#workflowStatusBadge[statusTone="warning"] { background: #FFF4DE; color: #9A5700; border-color: #F3C678; }
QLabel#workflowStatusBadge[statusTone="danger"] { background: #FDEBEB; color: #B42318; border-color: #F2B8B5; }
"""

NOTICE_QSS = r"""
QFrame#workflowNotice { background: #F0F6FC; border: 1px solid #C7DBEE; border-radius: 8px; color: #284861; }
QFrame#workflowNotice[noticeTone="warning"] { background: #FFF7E8; border-color: #EFCB86; color: #744600; }
"""


class ElidingLabel(QLabel):
    """한 줄 정보는 폭에 맞춰 말줄임하고 전체 내용은 툴팁으로 보존한다."""

    def __init__(self, text: str = "", parent=None):
        super().__init__(parent)
        self._full_text = str(text or "")
        self.setToolTip(self._full_text)
        self.setWordWrap(False)
        self._update_elision()

    def set_full_text(self, text: str) -> None:
        self._full_text = str(text or "")
        self.setToolTip(self._full_text)
        self._update_elision()

    def _update_elision(self) -> None:
        width = max(80, self.width() - 2)
        super().setText(self.fontMetrics().elidedText(self._full_text, Qt.ElideRight, width))

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt override
        self._update_elision()
        super().resizeEvent(event)

    def sizeHint(self) -> QSize:  # noqa: N802 - Qt override
        return QSize(280, self.fontMetrics().height() + 4)

    def minimumSizeHint(self) -> QSize:  # noqa: N802 - Qt override
        return QSize(80, self.fontMetrics().height() + 4)


class WorkflowPageHeader(QFrame):
    """각 업무 탭의 목적·현재 단계를 동일한 시각언어로 보여준다."""

    def __init__(self, step: str, title: str, subtitle: str, badge: str = "", parent=None):
        super().__init__(parent)
        self.setObjectName("workflowPageHeader")
        self.setFrameShape(QFrame.NoFrame)
        self.setStyleSheet(HEADER_QSS)

        self.step_label = QLabel(step)
        self.step_label.setObjectName("workflowStepPill")
        self.step_label.setAlignment(Qt.AlignCenter)
        self.step_label.setMinimumWidth(46)

        self.title_label = QLabel(title)
        self.title_label.setObjectName("workflowPageTitle")
        self.subtitle_label = ElidingLabel(subtitle)
        self.subtitle_label.setObjectName("workflowPageSubtitle")

        text_layout = QVBoxLayout()
        text_layout.setContentsMargins(0, 0, 0, 0)
        text_layout.setSpacing(1)
        text_layout.addWidget(self.title_label)
        text_layout.addWidget(self.subtitle_label)

        self.badge_label = QLabel(badge)
        self.badge_label.setObjectName("workflowStatusBadge")
        self.badge_label.setAlignment(Qt.AlignCenter)
        self.badge_label.setVisible(bool(badge))

        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 5, 8, 5)
        layout.setSpacing(7)
        layout.addWidget(self.step_label, 0, Qt.AlignVCenter)
        layout.addLayout(text_layout, 1)
        layout.addWidget(self.badge_label, 0, Qt.AlignVCenter)

    def set_status(self, text: str, tone: str = "neutral") -> None:
        self.badge_label.setText(str(text or ""))
        self.badge_label.setProperty("statusTone", tone)
        self.badge_label.setVisible(bool(text))
        self.badge_label.style().unpolish(self.badge_label)
        self.badge_label.style().polish(self.badge_label)


class WorkflowNotice(QFrame):
    """길고 무거운 도움말 대신 핵심 행동을 한 줄로 전달하는 안내 바."""

    def __init__(self, text: str, tone: str = "info", parent=None):
        super().__init__(parent)
        self.setObjectName("workflowNotice")
        self.setProperty("noticeTone", tone)
        self.setStyleSheet(NOTICE_QSS)
        label = ElidingLabel(text)
        label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 4, 8, 4)
        layout.addWidget(label, 1)
