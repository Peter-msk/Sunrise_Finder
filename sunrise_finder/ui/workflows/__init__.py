# -*- coding: utf-8 -*-
"""Sunrise Finder 워크플로 UI 패키지.

패키지 import 자체가 모든 PySide6 화면을 즉시 import하지 않도록 lazy export를 사용한다.
이렇게 하면 순수 service/contract 회귀시험이 UI runtime 의존성 없이 보조 모듈을 import할 수 있고,
실제 화면 클래스는 요청될 때만 로드된다.
"""
from __future__ import annotations

from importlib import import_module

__all__ = [
    "AddressCoordinateHubTab", "MapRouteTab", "SpatialAnalysisTab", "BuildingRegisterTab",
    "ProjectWorkspaceTab", "SettingsTab",
]

_LAZY_EXPORTS = {
    "AddressCoordinateHubTab": (".address_coordinate_hub", "AddressCoordinateHubTab"),
    "MapRouteTab": (".map_route", "MapRouteTab"),
    "SpatialAnalysisTab": (".spatial_analysis", "SpatialAnalysisTab"),
    "BuildingRegisterTab": (".building_register", "BuildingRegisterTab"),
    "ProjectWorkspaceTab": (".project_workspace", "ProjectWorkspaceTab"),
    "SettingsTab": (".settings", "SettingsTab"),
}


def __getattr__(name: str):
    target = _LAZY_EXPORTS.get(name)
    if target is None:
        raise AttributeError(name)
    module_name, attr_name = target
    value = getattr(import_module(module_name, __name__), attr_name)
    globals()[name] = value
    return value
