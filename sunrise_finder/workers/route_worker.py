# -*- coding: utf-8 -*-
"""다중 공급자 전체/선택팀 경로검색 백그라운드 Worker."""
from __future__ import annotations

from copy import deepcopy
from threading import Event
from typing import Iterable, List, Sequence

from PySide6.QtCore import QThread, Signal

from ..models import MapMarker
from ..services.route_service import RouteService
from ..services.api_usage_tracker import begin_usage_snapshot, finish_usage_snapshot
from ..services.worker_error import worker_error_message


class RouteBuildWorker(QThread):
    finished_ok = Signal(object, object, object, object)  # routes, logs, summaries, optimized markers
    progress = Signal(int, int, str, str)  # current, total, team, status
    error = Signal(str)
    cancelled = Signal(object, object, object, object)  # partial routes, logs, summaries, markers

    def __init__(
        self,
        markers: Iterable[MapMarker],
        route_option: str,
        team_count: int,
        route_keys: dict,
        optimize_order: bool,
        selected_teams: Sequence[str] | None = None,
        optimize_assignment_via_api: bool = False,
        analysis_mode: str = "fast",
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.markers: List[MapMarker] = deepcopy(list(markers))
        self.route_option = route_option
        self.team_count = team_count
        self.route_keys = dict(route_keys or {})
        self.optimize_order = optimize_order
        self.selected_teams = list(selected_teams or [])
        self.optimize_assignment_via_api = bool(optimize_assignment_via_api)
        self.analysis_mode = str(analysis_mode or "fast")
        self.usage_delta: dict[str, dict[str, int]] = {}
        self._cancel_event = Event()

    def request_cancel(self) -> None:
        self._cancel_event.set()

    def run(self) -> None:
        before_usage = begin_usage_snapshot()
        try:
            routes, logs, summaries = RouteService.build_team_routes_with_summary(
                self.markers,
                self.route_option,
                self.team_count,
                route_keys=self.route_keys,
                request_route_api=True,
                optimize_order=self.optimize_order,
                progress_callback=lambda current, total, team, status: self.progress.emit(current, total, team, status),
                cancel_check=self._cancel_event.is_set,
                selected_teams=self.selected_teams,
                optimize_assignment_via_api=self.optimize_assignment_via_api,
                analysis_mode=self.analysis_mode,
            )
            self.usage_delta = finish_usage_snapshot(before_usage)
            if self._cancel_event.is_set():
                self.cancelled.emit(routes, logs, summaries, self.markers)
            else:
                self.finished_ok.emit(routes, logs, summaries, self.markers)
        except Exception as exc:
            self.usage_delta = finish_usage_snapshot(before_usage)
            self.error.emit(worker_error_message(exc, feature="route_analysis"))
