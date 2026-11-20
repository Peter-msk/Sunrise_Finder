# -*- coding: utf-8 -*-
"""Project-wide fingerprints and category-level change summaries."""
from __future__ import annotations

from dataclasses import asdict, dataclass, is_dataclass
from datetime import datetime
import hashlib
import json
import math
from typing import Any, Iterable

from ..models import FieldSurveyState, ProjectBaselineSnapshot


CATEGORY_LABELS = {
    "business_boundaries": "사업구간",
    "survey_points": "조사지점",
    "buffers": "버퍼",
    "spatial_results": "공간분석 결과",
    "building_hub": "건축HUB 자료",
    "photos": "사진 증거",
    "routes_and_assignments": "팀 배정·경로",
}


def _normalize(value: Any) -> Any:
    if is_dataclass(value):
        return _normalize(asdict(value))
    if isinstance(value, dict):
        return {str(key): _normalize(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_normalize(item) for item in value]
    if isinstance(value, set):
        return sorted((_normalize(item) for item in value), key=_json_text)
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def _json_text(value: Any) -> str:
    return json.dumps(_normalize(value), ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _digest(value: Any) -> str:
    return hashlib.sha256(_json_text(value).encode("utf-8")).hexdigest()


def _parsed_json(value: str) -> Any:
    try:
        return json.loads(value or "{}")
    except (TypeError, json.JSONDecodeError):
        return str(value or "")


def _spatial_profile_record(profile: Any) -> dict[str, Any]:
    if is_dataclass(profile):
        payload = asdict(profile)
    elif isinstance(profile, dict):
        payload = dict(profile)
    else:
        payload = {}
    payload["selected_layer_codes"] = sorted(
        str(code) for code in (payload.get("selected_layer_codes") or [])
    )
    return payload


def _indexed_records(rows: Iterable[tuple[str, Any]]) -> dict[str, str]:
    grouped: dict[str, list[tuple[str, Any]]] = {}
    for key, value in rows:
        grouped.setdefault(str(key), []).append((_digest(value), value))
    indexed: dict[str, str] = {}
    for key, values in grouped.items():
        values.sort(key=lambda row: (row[0], _json_text(row[1])))
        for index, (fingerprint, _value) in enumerate(values, start=1):
            item_key = key if len(values) == 1 else f"{key}#{index}"
            indexed[item_key] = fingerprint
    return indexed


def _records(state: FieldSurveyState) -> dict[str, dict[str, str]]:
    boundaries = [
        (f"layer:{row.layer_id}", {
            "name": row.name, "source_format": row.source_format,
            "coordinate_system_used": row.coordinate_system_used,
            "feature_count": row.feature_count, "vertex_count": row.vertex_count,
            "features": row.features,
        })
        for row in state.overlays if row.analysis_role == "project_boundary"
    ]
    points = [(f"point:{row.point_id}", row) for row in state.points]
    buffers = [
        (f"source:{row.source_layer_id or row.layer_id}", {
            "source_layer_id": row.source_layer_id,
            "buffer_distance_m": row.buffer_distance_m,
            "features": row.features,
        })
        for row in state.overlays if row.analysis_role == "buffer"
    ]
    spatial_results = [(f"result:{row.result_id}", row) for row in state.spatial_results]
    selected_layers = [(f"layer:{row.code}", row) for row in state.vworld_layers]
    analysis_modes = sorted({
        str(row.properties.get("analysis_mode", ""))
        for row in state.spatial_results
        if isinstance(row.properties, dict) and row.properties.get("analysis_mode")
    })
    spatial_results.append(("workspace:analysis_selection", {
        "selected_layers": sorted(
            (row for _key, row in selected_layers),
            key=lambda row: (str(row.code), _json_text(row)),
        ),
        "analysis_modes": analysis_modes,
        "spatial_analysis_profile": _spatial_profile_record(
            getattr(state, "spatial_analysis_profile", None)
        ),
    }))
    hubs = []
    for row in state.building_registers:
        register_payload = asdict(row)
        register_payload.pop("operation_counts_json", None)
        register_payload.pop("hub_raw_data_json", None)
        hubs.append((f"point:{row.point_id}", {
            "record": register_payload,
            "operation_counts": _parsed_json(row.operation_counts_json),
            "response_data": _parsed_json(row.hub_raw_data_json),
        }))
    photos = []
    for row in state.photos:
        photo_payload = asdict(row)
        # A cross-PC relink changes the local path, not the field evidence.
        photo_payload.pop("file_path", None)
        # An empty optional type means the same as the field being absent in
        # baselines created before manual photo classification was introduced.
        if not str(photo_payload.get("evidence_type") or "").strip():
            photo_payload.pop("evidence_type", None)
        photos.append((f"photo:{row.photo_id}", photo_payload))
    route_rows: list[tuple[str, Any]] = []
    route_rows.extend((f"route:{row.route_id}", row) for row in state.routes)
    for row in state.markers:
        marker_payload = asdict(row)
        # Default false is equivalent to the field being absent in older baselines.
        if not bool(marker_payload.get("fixed_team_assignment", False)):
            marker_payload.pop("fixed_team_assignment", None)
        if not bool(marker_payload.get("fixed_route_endpoint", False)):
            marker_payload.pop("fixed_route_endpoint", None)
        if not bool(marker_payload.get("route_priority", False)):
            marker_payload.pop("route_priority", None)
        route_rows.append((f"marker:{row.point_id}", marker_payload))
    route_rows.extend((f"team:{row.team}", row) for row in state.team_summaries)
    constraint_profile = asdict(state.route_constraints) if is_dataclass(state.route_constraints) else state.route_constraints
    if isinstance(constraint_profile, dict):
        constraint_profile = dict(constraint_profile)
        # Zero defaults are equivalent to absent fields in baselines from before
        # the configurable survey-time model was introduced.
        for key in ("survey_minutes_per_point", "max_total_work_minutes", "workday_start", "workday_end"):
            if not constraint_profile.get(key):
                constraint_profile.pop(key, None)
    route_rows.append(("constraints:profile", constraint_profile))
    for row in state.route_constraint_findings:
        finding_payload = asdict(row)
        if not str(finding_payload.get("detail") or "").strip():
            finding_payload.pop("detail", None)
        route_rows.append((f"constraint_finding:{row.team}:{row.constraint}:{row.phase}", finding_payload))

    return {
        "business_boundaries": _indexed_records(boundaries),
        "survey_points": _indexed_records(points),
        "buffers": _indexed_records(buffers),
        "spatial_results": _indexed_records(spatial_results),
        "building_hub": _indexed_records(hubs),
        "photos": _indexed_records(photos),
        "routes_and_assignments": _indexed_records(route_rows),
    }


def _category_fingerprints(items: dict[str, dict[str, str]]) -> dict[str, str]:
    return {category: _digest(values) for category, values in items.items()}


def _project_fingerprint(category_fingerprints: dict[str, str]) -> str:
    return _digest(category_fingerprints)


@dataclass(frozen=True)
class ProjectBaselineCategoryDelta:
    category_id: str
    label: str
    baseline_count: int
    current_count: int
    added: int
    removed: int
    modified: int

    @property
    def changed(self) -> bool:
        return bool(self.added or self.removed or self.modified)


@dataclass(frozen=True)
class ProjectBaselineComparison:
    baseline_id: str
    baseline_name: str
    category_deltas: tuple[ProjectBaselineCategoryDelta, ...]

    @property
    def changed(self) -> bool:
        return any(row.changed for row in self.category_deltas)


class ProjectBaselineService:
    """Capture and compare business-relevant parts of a field-survey project."""

    @staticmethod
    def create_snapshot(name: str, state: FieldSurveyState) -> ProjectBaselineSnapshot:
        items = _records(state)
        category_fingerprints = _category_fingerprints(items)
        fingerprint = _project_fingerprint(category_fingerprints)
        created = datetime.now()
        return ProjectBaselineSnapshot(
            baseline_id=f"PJB-{created.strftime('%Y%m%d%H%M%S%f')}-{fingerprint[:8]}",
            name=str(name or "프로젝트 기준본").strip() or "프로젝트 기준본",
            created_at=created.strftime("%Y-%m-%d %H:%M:%S"),
            category_counts={key: len(value) for key, value in items.items()},
            category_fingerprints=category_fingerprints,
            item_fingerprints=items,
            fingerprint=fingerprint,
        )

    @staticmethod
    def compare(snapshot: ProjectBaselineSnapshot, current_state: FieldSurveyState) -> ProjectBaselineComparison:
        before = snapshot.item_fingerprints or {}
        current = _records(current_state)
        deltas: list[ProjectBaselineCategoryDelta] = []
        for category_id, label in CATEGORY_LABELS.items():
            old_items = before.get(category_id, {})
            new_items = current.get(category_id, {})
            old_keys = set(old_items)
            new_keys = set(new_items)
            changed_keys = old_keys & new_keys
            deltas.append(ProjectBaselineCategoryDelta(
                category_id=category_id,
                label=label,
                baseline_count=len(old_items),
                current_count=len(new_items),
                added=len(new_keys - old_keys),
                removed=len(old_keys - new_keys),
                modified=sum(old_items[key] != new_items[key] for key in changed_keys),
            ))
        return ProjectBaselineComparison(snapshot.baseline_id, snapshot.name, tuple(deltas))


__all__ = [
    "CATEGORY_LABELS", "ProjectBaselineCategoryDelta", "ProjectBaselineComparison",
    "ProjectBaselineService",
]
