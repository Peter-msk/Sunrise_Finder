# -*- coding: utf-8 -*-
"""Environment-review oriented VWorld layer presets for Sunrise Finder.

Presets are intentionally composed only from layer codes already present in the
bundled official VWorld catalog. They do not change the analysis algorithm; they
only select WMS/WFS layers consistently.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from ..constants import SPATIAL_ANALYSIS_COLUMNS, SPATIAL_ANALYSIS_REVIEW_NOTICE
from ..models import SpatialAnalysisProfile
from .vworld_layer_catalog import VWORLD_LAYER_CATALOG, VWorldLayerDefinition, layer_by_code

PRESET_BUFFER_START_DISTANCE_M = 1000.0
PRESET_ANALYSIS_MODE = "both"
PRESET_MAP_STYLE_POLICY = "번들 VWorld 카탈로그의 레이어별 style_code 사용"
PRESET_REPORT_FORMAT = "HTML 분석조건 안내 + CSV 조건 열"
ANALYSIS_MODE_LABELS = {
    "internal": "사업구간 내부",
    "external": "사업구간 외부 버퍼",
    "both": "내부+외부 버퍼",
}


@dataclass(frozen=True)
class SpatialLayerPreset:
    preset_id: str
    name: str
    description: str
    layer_codes: tuple[str, ...]
    analysis_mode: str = PRESET_ANALYSIS_MODE
    buffer_distance_m: float = PRESET_BUFFER_START_DISTANCE_M
    result_fields: tuple[str, ...] = tuple(SPATIAL_ANALYSIS_COLUMNS)
    map_style_policy: str = PRESET_MAP_STYLE_POLICY
    report_format: str = PRESET_REPORT_FORMAT
    review_notice: str = SPATIAL_ANALYSIS_REVIEW_NOTICE


def _category_codes(*categories: str) -> tuple[str, ...]:
    wanted = {str(value) for value in categories}
    return tuple(item.code for item in VWORLD_LAYER_CATALOG if item.category in wanted)


# The first preset is a curated compact set whose codes already carry
# environment-review keywords in the current catalog. The remaining presets map
# 1:1 to official catalog categories, so they can be audited without hidden rules.
EIA_CORE_CODES: tuple[str, ...] = (
    "lt_c_ud801",   # 개발제한구역
    "lt_c_uq114",   # 자연환경보전지역
    "lt_c_um710",   # 상수원보호
    "lt_c_um901",   # 습지보호지역
    "lt_c_uf901",   # 백두대간보호지역
    "lt_c_uf151",   # 산림보호구역
    "lt_c_uo101",   # 교육환경보호구역
    "lt_c_um000",   # 가축사육제한구역
    "lt_c_upisuq158",  # 도시계획(환경기초시설)
    "lt_c_tfismpa",  # 해양보호구역
)

SPATIAL_PRESETS: tuple[SpatialLayerPreset, ...] = (
    SpatialLayerPreset(
        "eia_core",
        "EIA 핵심 보호·규제",
        "기존 VWorld 카탈로그의 환경·보호 키워드가 지정된 핵심 레이어를 함께 선택합니다.",
        EIA_CORE_CODES,
    ),
    SpatialLayerPreset(
        "environment",
        "환경보호 전체",
        "VWorld '환경보호' 분류 전체 레이어",
        _category_codes("환경보호"),
    ),
    SpatialLayerPreset(
        "water",
        "수자원 전체",
        "VWorld '수자원' 분류 전체 레이어",
        _category_codes("수자원"),
    ),
    SpatialLayerPreset(
        "nature",
        "자연 전체",
        "VWorld '자연' 분류 전체 레이어",
        _category_codes("자연"),
    ),
    SpatialLayerPreset(
        "heritage",
        "국가유산 전체",
        "VWorld '국가유산' 분류 전체 레이어",
        _category_codes("국가유산"),
    ),
    SpatialLayerPreset(
        "marine",
        "해양·수산·어촌 전체",
        "VWorld '해양·수산·어촌' 분류 전체 레이어",
        _category_codes("해양·수산·어촌"),
    ),
)

_PRESET_INDEX = {item.preset_id: item for item in SPATIAL_PRESETS}


def preset_by_id(preset_id: str) -> SpatialLayerPreset | None:
    return _PRESET_INDEX.get(str(preset_id or "").strip())


def valid_preset_definitions(preset: SpatialLayerPreset | str) -> tuple[VWorldLayerDefinition, ...]:
    item = preset_by_id(preset) if isinstance(preset, str) else preset
    if item is None:
        return ()
    rows: list[VWorldLayerDefinition] = []
    seen: set[str] = set()
    for code in item.layer_codes:
        definition = layer_by_code(code)
        if definition is None or definition.code in seen:
            continue
        seen.add(definition.code)
        rows.append(definition)
    return tuple(rows)


def preset_codes(preset_id: str) -> frozenset[str]:
    return frozenset(item.code for item in valid_preset_definitions(preset_id))


def preset_summary(preset_id: str) -> dict[str, int | str | float]:
    item = preset_by_id(preset_id)
    rows = valid_preset_definitions(preset_id)
    return {
        "preset_id": str(preset_id or ""),
        "name": item.name if item else "",
        "layers": len(rows),
        "wms": sum(1 for row in rows if row.supports_wms),
        "wfs": sum(1 for row in rows if row.supports_wfs),
        "analysis_mode": item.analysis_mode if item else "",
        "buffer_distance_m": float(item.buffer_distance_m) if item else 0.0,
        "map_style_policy": item.map_style_policy if item else "",
        "report_format": item.report_format if item else "",
    }


def spatial_profile_for_preset(preset_id: str) -> SpatialAnalysisProfile | None:
    item = preset_by_id(preset_id)
    if item is None:
        return None
    definitions = valid_preset_definitions(item)
    return SpatialAnalysisProfile(
        preset_id=item.preset_id,
        preset_name=item.name,
        analysis_mode=item.analysis_mode,
        buffer_distance_m=float(item.buffer_distance_m),
        selected_layer_codes=[definition.code for definition in definitions],
        result_fields=list(item.result_fields),
        map_style_codes={definition.code: definition.style_code for definition in definitions},
        map_style_policy=item.map_style_policy,
        report_format=item.report_format,
        review_notice=item.review_notice,
    )


def spatial_profile_csv_values(
    profile: SpatialAnalysisProfile | None,
    layer_code: str,
) -> tuple[str, str, str, str, str]:
    if profile is None or not profile.analysis_mode or profile.preset_id == "unrecorded":
        return "분석조건 미기록", "미기록", "", "", ""
    buffer_value = f"{float(profile.buffer_distance_m):g}" if profile.buffer_distance_m > 0 else ""
    feature_limit = str(int(profile.max_features_per_layer)) if profile.max_features_per_layer > 0 else ""
    style_code = str(profile.map_style_codes.get(str(layer_code or ""), ""))
    return (
        profile.preset_name or "사용자 설정",
        ANALYSIS_MODE_LABELS.get(profile.analysis_mode, profile.analysis_mode),
        buffer_value,
        feature_limit,
        style_code,
    )


__all__ = [
    "SpatialLayerPreset", "SPATIAL_PRESETS", "EIA_CORE_CODES",
    "PRESET_BUFFER_START_DISTANCE_M", "PRESET_ANALYSIS_MODE", "PRESET_MAP_STYLE_POLICY",
    "ANALYSIS_MODE_LABELS", "spatial_profile_csv_values",
    "preset_by_id", "preset_codes", "preset_summary", "spatial_profile_for_preset",
    "valid_preset_definitions",
]
