# -*- coding: utf-8 -*-
"""지도·경로 워크플로의 API 사용량 기록 보조."""
from __future__ import annotations

from sunrise_finder.services.api_usage_tracker import append_usage_event, make_usage_event


class MapRouteUsageMixin:
    """완료·중지·오류를 포함한 경로 API 사용량을 프로젝트 상태에 기록한다."""

    def _record_route_usage(self, status: str, team_count: int = 0, detail: str = "") -> dict:
        worker = getattr(self, "route_worker", None)
        usage_delta = getattr(worker, "usage_delta", {}) if worker is not None else {}
        mode = self._route_analysis_mode()
        run_label = "선택팀" if getattr(self, "_route_run_mode", "all") == "selected" else "전체팀"
        event = make_usage_event(
            "route",
            usage_delta,
            expected_calls=self._current_expected_calls(),
            mode=mode,
            detail=(detail or f"{run_label} {team_count}개 팀") + f" / 상태 {status}",
        )
        event["status"] = str(status or "unknown")
        event["team_count"] = int(team_count or 0)
        append_usage_event(self.shared_state, event)
        return event
