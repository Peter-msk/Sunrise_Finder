# -*- coding: utf-8 -*-
"""Menu/page-owned QSS contracts.

Global theme owns foundation primitives only.  Each page names its cards and
passes those stable identifiers to the scoped helpers below.  No page imports
another page's stylesheet.
"""
from __future__ import annotations

from .card_contracts import scoped_card_shell, scoped_group_shell


def address_page_stylesheet() -> str:
    return r'''
QTabWidget#workflowModeTabs::pane {
    border: 1px solid #C8D8E8;
    border-radius: 10px;
    background: #FFFFFF;
}
QTabWidget#workflowModeTabs QTabBar::tab {
    background: #F7FAFD;
    color: #0A345C;
    min-width: 124px;
    min-height: 22px;
    padding: 4px 12px;
    border: 1px solid #C8D8E8;
    font-size: 9.6pt;
    font-weight: 800;
}
QTabWidget#workflowModeTabs QTabBar::tab:selected {
    background: #063B66;
    color: #FFFFFF;
    border-top: 3px solid #FF8A00;
}
'''


def map_route_page_stylesheet() -> str:
    return scoped_card_shell(("mapCanvas", "referenceOverlay", "markerList", "routeList")) + r'''
QLabel#teamCountLabel {
    background-color: #E8F2FB;
    color: #063B66;
    border: 1px solid #B7CCE0;
    border-radius: 6px;
    padding: 3px 7px;
    font-weight: 800;
}
'''


def spatial_page_stylesheet() -> str:
    return scoped_card_shell(("mapCanvas", "analysisSequence", "analysisLayers", "vworldLayerSelector", "analysisResults"))


def photo_page_stylesheet() -> str:
    return scoped_card_shell(("photoActions", "photoList", "photoDetail"))


def building_page_stylesheet() -> str:
    return scoped_card_shell(("queryTarget", "operationSelector", "resultView"))


def settings_page_stylesheet() -> str:
    return scoped_card_shell(("basicSettings", "serviceConnections", "quickGuide", "updateNotice"))


def project_page_stylesheet() -> str:
    return (
        scoped_card_shell((
            "summary:project", "summary:path", "summary:saved", "summary:autosave", "summary:quality",
            "overview", "actions", "activity", "outputs",
        ))
        + scoped_group_shell(("file", "safety", "output", "transfer"))
        + r'''
QLabel#cardValue {
    color: #063B66;
    font-weight: 800;
    font-size: 9.6pt;
}
QLabel#nextActionLabel {
    color: #234E70;
    background: #F4F9FD;
    border: 1px solid #C7DCEA;
    border-radius: 7px;
    padding: 6px 9px;
    font-weight: 700;
}
'''
    )
