# -*- coding: utf-8 -*-
"""Persistent spatial-analysis baseline snapshots and comparison."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import hashlib
import json
from typing import Iterable

from ..models import SpatialAnalysisResult, SpatialBaselineSnapshot, VWorldLayerSelection


def _result_key(row: SpatialAnalysisResult) -> str:
    # result_id already includes layer/mode/name/geometry digest and is the most
    # stable identity available in the current analysis contract.
    return str(row.result_id or "").strip()


def _fingerprint(keys: Iterable[str]) -> str:
    payload = json.dumps(sorted({str(key) for key in keys if str(key)}), ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _result_signature(row: SpatialAnalysisResult) -> str:
    geometry_json = json.dumps(row.geometry or {}, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    geometry_digest = hashlib.sha256(geometry_json.encode("utf-8")).hexdigest()[:16]
    return "|".join([
        _result_key(row),
        str(row.source_layer_id or ""),
        str(row.vworld_layer_code or ""),
        str(row.feature_name or ""),
        str(row.relation or ""),
        f"{float(row.distance_m or 0.0):.3f}",
        f"{float(row.intersection_area_sqm or 0.0):.3f}",
        geometry_digest,
    ])


def _results_fingerprint(rows: Iterable[SpatialAnalysisResult]) -> str:
    return _fingerprint(_result_signature(row) for row in rows)


@dataclass(frozen=True)
class SpatialBaselineComparison:
    baseline_id: str
    baseline_name: str
    baseline_count: int
    current_count: int
    unchanged: int
    added_ids: tuple[str, ...]
    removed_ids: tuple[str, ...]
    fingerprint_changed: bool

    @property
    def added(self) -> int:
        return len(self.added_ids)

    @property
    def removed(self) -> int:
        return len(self.removed_ids)

    @property
    def changed(self) -> bool:
        return bool(self.added_ids or self.removed_ids or self.fingerprint_changed)


class SpatialBaselineService:
    @staticmethod
    def create_snapshot(
        *,
        name: str,
        source_layer_id: str,
        analysis_mode: str,
        buffer_distance_m: float,
        layers: Iterable[VWorldLayerSelection],
        results: Iterable[SpatialAnalysisResult],
    ) -> SpatialBaselineSnapshot:
        result_rows = list(results)
        result_ids = tuple(sorted({_result_key(row) for row in result_rows if _result_key(row)}))
        layer_codes = tuple(sorted({str(row.code or "").strip() for row in layers if str(row.code or "").strip()}))
        created_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        digest = _results_fingerprint(result_rows)
        baseline_id = f"SPB-{datetime.now().strftime('%Y%m%d%H%M%S')}-{digest[:8]}"
        return SpatialBaselineSnapshot(
            baseline_id=baseline_id,
            name=str(name or "공간분석 기준본").strip() or "공간분석 기준본",
            created_at=created_at,
            source_layer_id=str(source_layer_id or ""),
            analysis_mode=str(analysis_mode or ""),
            buffer_distance_m=float(buffer_distance_m or 0.0),
            layer_codes=list(layer_codes),
            result_ids=list(result_ids),
            result_count=len(result_ids),
            fingerprint=digest,
        )

    @staticmethod
    def compare(snapshot: SpatialBaselineSnapshot, current_results: Iterable[SpatialAnalysisResult]) -> SpatialBaselineComparison:
        before = {str(value or "").strip() for value in snapshot.result_ids if str(value or "").strip()}
        current_rows = list(current_results)
        current = {_result_key(row) for row in current_rows if _result_key(row)}
        added = tuple(sorted(current - before))
        removed = tuple(sorted(before - current))
        unchanged = len(before & current)
        current_fp = _results_fingerprint(current_rows)
        return SpatialBaselineComparison(
            baseline_id=snapshot.baseline_id,
            baseline_name=snapshot.name,
            baseline_count=len(before),
            current_count=len(current),
            unchanged=unchanged,
            added_ids=added,
            removed_ids=removed,
            fingerprint_changed=current_fp != str(snapshot.fingerprint or ""),
        )

    @staticmethod
    def latest(snapshots: Iterable[SpatialBaselineSnapshot]) -> SpatialBaselineSnapshot | None:
        rows = list(snapshots)
        return rows[-1] if rows else None


__all__ = ["SpatialBaselineComparison", "SpatialBaselineService"]
