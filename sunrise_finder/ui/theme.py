# -*- coding: utf-8 -*-
"""Sunrise Finder 전역 UI 테마."""

def sunrise_finder_stylesheet(compact: bool = True) -> str:
    """SF 아이콘 색상 방향을 반영한 전역 UI 테마.

    핵심 팔레트:
    - 딥 네이비/지도 블루: 신뢰성, GIS/좌표, 공공업무 도구감
    - 선라이즈 오렌지/골드: Sunrise 브랜드 포인트, 주요 액션 강조
    - 밝은 배경: 엑셀·결과표 가독성 유지
    """
    base = r'''
    QMainWindow, QWidget {
        background-color: #F5F8FC;
        color: #172B4D;
        font-family: "Malgun Gothic", "맑은 고딕", Arial, sans-serif;
        font-size: 9pt;
    }
    QTabWidget::pane { border: 1px solid #C8D8E8; border-radius: 10px; background: #FFFFFF; top: -1px; }
    QTabBar::tab {
        background: #EAF2FB; color: #0B3760; border: 1px solid #C8D8E8; border-bottom: none;
        padding: 4px 11px; min-width: 92px; min-height: 23px;
        border-top-left-radius: 9px; border-top-right-radius: 9px; font-weight: 800;
    }
    QTabBar::tab:selected { background: #FFFFFF; color: #062B4F; border-top: 3px solid #FF8A00; }
    QTabBar::tab:hover { background: #FFF3E0; }
    QGroupBox {
        border: 1px solid #C2D4E6; border-radius: 8px; margin-top: 8px;
        padding: 6px 5px 5px 5px; background-color: #FFFFFF; font-weight: 800; color: #063B66;
    }
    QGroupBox::title {
        subcontrol-origin: margin; left: 8px; padding: 0 5px; color: #063B66;
        background-color: #F5F8FC; font-size: 10pt; font-weight: 900;
    }
    QLabel { color: #172B4D; }
    QLabel#sectionTitle { font-size: 10.8pt; font-weight: 900; color: #063B66; padding: 2px 0 4px 2px; }
    QLabel[uiRole="fieldLabel"] { font-weight: 800; min-width: 62px; color: #1D3D5C; }
    QLabel[uiRole="emptyHint"] { color: #60758A; font-weight: 700; padding: 10px; }
    QLineEdit, QPlainTextEdit, QTextBrowser, QComboBox, QListWidget {
        background-color: #FFFFFF; border: 1px solid #B7CBE0; border-radius: 6px;
        padding: 3px 6px; min-height: 19px; selection-background-color: #0B5A96; selection-color: white;
    }
    QLineEdit:focus, QPlainTextEdit:focus, QTextBrowser:focus, QComboBox:focus { border: 2px solid #0E6BA8; background-color: #FBFDFF; }
    QPushButton {
        background-color: #FFFFFF; color: #12324A; border: 1px solid #AFC6DB; border-radius: 7px;
        padding: 0 9px; margin: 0; min-height: 29px; font-weight: 850;
    }
    QPushButton:hover { background-color: #F1F7FD; border-color: #0E6BA8; }
    QPushButton:pressed { background-color: #E3EEF8; }
    QPushButton:disabled { background-color: #E2E8F0; border-color: #CBD5E1; color: #94A3B8; }
    QPushButton[buttonSize="hero"] { border-radius: 8px; font-size: 9.8pt; font-weight: 900; }
    QPushButton[buttonRole="primary"], QPushButton#sunrisePrimaryButton { background-color: #FF8A00; border-color: #E57400; color: #FFFFFF; }
    QPushButton[buttonRole="primary"]:hover, QPushButton#sunrisePrimaryButton:hover { background-color: #FF9F1C; }
    QPushButton[buttonRole="lookup"], QPushButton[buttonRole="route"], QPushButton[buttonRole="project"] { background-color: #063B66; border-color: #052E4F; color: #FFFFFF; }
    QPushButton[buttonRole="lookup"]:hover, QPushButton[buttonRole="route"]:hover, QPushButton[buttonRole="project"]:hover { background-color: #0A4F7A; }
    QPushButton[buttonRole="export"] { background-color: #05883F; border-color: #047136; color: #FFFFFF; }
    QPushButton[buttonRole="export"]:hover { background-color: #0E9F4E; }
    QPushButton[buttonRole="update"] { background-color: #FF8A00; border-color: #E57400; color: #FFFFFF; }
    QPushButton[buttonRole="update"]:hover { background-color: #FF9F1C; }
    QPushButton[buttonRole="danger"], QPushButton#sunriseDangerButton { background-color: #C81E1E; border-color: #9B1C1C; color: #FFFFFF; }
    QPushButton[buttonRole="danger"]:hover, QPushButton#sunriseDangerButton:hover { background-color: #E02424; }
    QCheckBox { spacing: 5px; color: #172B4D; font-weight: 700; }
    QCheckBox::indicator { width: 14px; height: 14px; border: 1px solid #7CA6C9; border-radius: 4px; background: #FFFFFF; }
    QCheckBox::indicator:checked { background-color: #063B66; border: 1px solid #063B66; }
    QProgressBar { border: 1px solid #B8CCE0; border-radius: 8px; background-color: #E8F1FA; text-align: center; color: #063B66; font-weight: 800; min-height: 19px; }
    QProgressBar::chunk { border-radius: 7px; background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #FF8A00, stop:1 #FFD166); }
    QTableWidget {
        background-color: #FFFFFF; alternate-background-color: #F7FAFD; gridline-color: #D7E2EE;
        border: 1px solid #B7CBE0; border-radius: 8px; selection-background-color: #0E6BA8; selection-color: white;
        padding: 0px; font-size: 8.9pt;
    }
    QTableWidget::item { padding: 2px 4px; }
    QHeaderView::section { background-color: #063B66; color: #FFFFFF; padding: 4px 4px; border: 1px solid #0A4F7A; font-weight: 900; }
    QTextBrowser[uiRole="noticeText"] { background-color: #FFFFFF; border: 1px solid #D6E2EE; border-radius: 7px; padding: 6px 8px; }
    QStatusBar { background: #063B66; color: #FFFFFF; font-weight: 800; min-height: 22px; }
    QSplitter::handle { background-color: #D4E0EC; margin: 1px; }
    QSplitter::handle:horizontal { width: 3px; }
    QSplitter::handle:vertical { height: 3px; }
    QMenu { background-color: #FFFFFF; border: 1px solid #C9D8E8; border-radius: 8px; padding: 4px; }
    QMenu::item { padding: 7px 24px 7px 16px; border-radius: 5px; }
    QMenu::item:selected { background-color: #FFF4E0; color: #063B66; }
    '''
    if compact:
        return base
    return base + r'''
    QWidget { font-size: 9.5pt; }
    QPushButton { min-height: 32px; padding: 0 11px; }
    QTableWidget::item { padding: 4px 5px; }
    QHeaderView::section { padding: 6px 5px; }
    QGroupBox { padding: 8px 7px 7px 7px; }
    QTabBar::tab { padding: 6px 13px; min-height: 26px; }
    '''

