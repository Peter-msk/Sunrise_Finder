# -*- coding: utf-8 -*-
"""건축HUB 워크플로의 API 사용량 기록 보조.

UI 위젯과 독립적인 계약만 둔다. 네트워크/사용량 회귀시험이 PySide6 없이도
호출량 계산과 프로젝트 상태 기록을 검증할 수 있도록 분리한다.
"""
from __future__ import annotations

from sunrise_finder.services.api_usage_tracker import append_usage_event, make_usage_event


class BuildingRegisterUsageMixin:
    """완료·중지·오류를 포함한 건축HUB API 사용량을 프로젝트 상태에 기록한다."""

    def _record_building_usage(self, status: str, row_count: int = 0, detail: str = "") -> dict:
        worker = getattr(self, "building_worker", None)
        usage_delta = getattr(worker, "usage_delta", {}) if worker is not None else {}
        selected_count = len(self._selected_building_operations())
        target_count = len(getattr(self, "_building_target_ids", set())) or int(row_count or 0)
        event = make_usage_event(
            "building_hub",
            usage_delta,
            expected_calls=target_count * selected_count,
            mode="selected_operations",
            detail=(detail or f"대상 {target_count}건 / 선택항목 {selected_count}개") + f" / 상태 {status}",
        )
        event["status"] = str(status or "unknown")
        event["row_count"] = int(row_count or 0)
        append_usage_event(self.shared_state, event)
        return event
