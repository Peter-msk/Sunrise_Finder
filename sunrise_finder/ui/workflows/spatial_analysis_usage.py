# -*- coding: utf-8 -*-
"""공간분석 워크플로의 API 사용량 기록 보조."""
from __future__ import annotations

from sunrise_finder.services.api_usage_tracker import append_usage_event, make_usage_event
from sunrise_finder.services.spatial_analysis_service import ANALYSIS_MODE_BOTH


class SpatialAnalysisUsageMixin:
    """완료·중지·실패를 포함한 WFS 사용량을 프로젝트 상태에 기록한다."""

    def _record_spatial_usage(
        self,
        status: str,
        result_count: int = 0,
        layer_count: int = 0,
        detail: str = "",
    ) -> dict:
        worker = getattr(self, "worker", None)
        usage_delta = getattr(worker, "usage_delta", {}) if worker is not None else {}
        enabled = [item for item in self.shared_state.vworld_layers if item.analysis_enabled]
        event = make_usage_event(
            "spatial_analysis",
            usage_delta,
            expected_calls=len(enabled),
            mode=str(self.analysis_mode.currentData() or ANALYSIS_MODE_BOTH),
            detail=(detail or f"결과 {result_count}건 / 결과레이어 {layer_count}개") + f" / 상태 {status}",
        )
        event["status"] = str(status or "unknown")
        event["result_count"] = int(result_count or 0)
        event["layer_count"] = int(layer_count or 0)
        append_usage_event(self.shared_state, event)
        return event
