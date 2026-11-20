# -*- coding: utf-8 -*-
"""현장조사 경로 서비스.

카카오모빌리티→네이버(준비)→TMAP 경로 조회, 전체/선택팀 분석,
공통 경로 응답 기반 팀 편성 후보 및 방문순서 비교를 담당한다.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import time
from typing import Callable, Iterable, List, Sequence

from .route_provider_service import RouteProviderChainClient, normalize_route_keys, primary_max_waypoints, primary_quota_provider
from ..models import ApiLog, MapMarker, RoutePlan, TeamRouteSummary
from .team_route_optimizer import TeamRouteOptimizer
from .api_quota_service import api_quota_service
from .route_efficiency import (
    ROUTE_MODE_FAST, ROUTE_MODE_MANUAL,
    normalize_route_mode, expected_route_calls, route_fingerprint,
    route_plan_memory_cache,
)


ROUTE_OPTIONS = ["고속도로 우선", "무료도로 우선", "최단거리 우선", "최소시간 우선"]
OPTIMIZATION_METHOD = "좌표기반 클러스터링 + 최근접/2-opt 경유지 정렬"
API_OPTIMIZATION_METHOD_TIME = "다중 공급자 후보경로 비교(최소시간)"
API_OPTIMIZATION_METHOD_DISTANCE = "다중 공급자 후보경로 비교(최소이동거리)"


class RouteService:
    """지도 마커의 시점/경유지/종점/팀 정보를 자동 공급자 경로계획으로 변환한다."""

    SUCCESS_STATUSES = {"경로조회성공", "경로요약성공", "부분성공"}

    @staticmethod
    def estimate_api_calls(
        markers: Iterable[MapMarker],
        teams: Sequence[str],
        analysis_mode: str,
        route_keys: dict | None = None,
    ) -> int:
        return expected_route_calls(
            markers, teams, normalize_route_mode(analysis_mode),
            max_waypoints=primary_max_waypoints(route_keys),
        )

    @staticmethod
    def _valid_xy(marker: MapMarker) -> bool:
        try:
            float(marker.x)
            float(marker.y)
            return True
        except Exception:
            return False

    @staticmethod
    def _marker_payload(marker: MapMarker) -> dict:
        return {"name": marker.name or str(marker.point_id), "x": marker.x, "y": marker.y, "point_id": marker.point_id}

    @staticmethod
    def _team_sort_key(team: str):
        digits = "".join(ch for ch in str(team or "") if ch.isdigit())
        return int(digits or 9999), str(team or "")

    @staticmethod
    def _objective_name(route_option: str) -> str:
        return "distance" if "거리" in str(route_option or "") else "duration"

    @staticmethod
    def _plan_score(plan: RoutePlan, route_option: str) -> tuple[float, float, float]:
        """성공 여부와 선택한 목적함수에 따라 작은 값이 우수한 점수를 반환한다."""
        success_rank = 0.0 if plan.status in {"경로조회성공", "경로요약성공"} else (1.0 if plan.status == "부분성공" else 1000.0)
        try:
            distance = float(plan.total_distance_m or 0)
        except Exception:
            distance = 0.0
        try:
            duration = float(plan.total_duration_sec or 0)
        except Exception:
            duration = 0.0
        if success_rank >= 1000.0:
            distance = distance if distance > 0 else 1e15
            duration = duration if duration > 0 else 1e15
        if RouteService._objective_name(route_option) == "distance":
            return success_rank, distance if distance > 0 else 1e15, duration if duration > 0 else 1e15
        return success_rank, duration if duration > 0 else 1e15, distance if distance > 0 else 1e15

    @staticmethod
    def _make_route_summary(team: str, markers: Iterable[MapMarker], plan: RoutePlan) -> TeamRouteSummary:
        active = [m for m in markers if m.visible and m.team == team and m.role != "제외"]
        return TeamRouteSummary(
            team=team,
            marker_count=len(active),
            start=plan.start,
            end=plan.end,
            waypoint_count=len(plan.waypoints),
            total_distance_m=plan.total_distance_m,
            total_duration_sec=plan.total_duration_sec,
            toll_cost=plan.toll_cost,
            status=plan.status,
            optimization_method=plan.optimization_method,
            memo=plan.memo,
        )

    @staticmethod
    def _aggregate_segment_result(target: RoutePlan, result: dict, segment_no: int) -> None:
        summary = result.get("summary", {}) or {}

        def add_number(current: str, value) -> str:
            try:
                a = float(current or 0)
            except Exception:
                a = 0.0
            try:
                b = float(value or 0)
            except Exception:
                b = 0.0
            total = a + b
            return str(int(total)) if abs(total - int(total)) < 0.0001 else f"{total:.2f}"

        target.total_distance_m = add_number(target.total_distance_m, summary.get("total_distance_m"))
        target.total_duration_sec = add_number(target.total_duration_sec, summary.get("total_duration_sec"))
        target.toll_cost = add_number(target.toll_cost, summary.get("toll_cost"))
        path = result.get("geometry", []) or []
        if target.path_coordinates and path:
            target.path_coordinates.extend(path[1:] if target.path_coordinates[-1] == path[0] else path)
        else:
            target.path_coordinates.extend(path)
        for segment in result.get("segments", []) or []:
            if isinstance(segment, dict) and segment.get("path"):
                item = dict(segment)
                item["segment_no"] = segment_no
                target.path_segments.append(item)
        target.segment_count = max(target.segment_count, segment_no)

    @staticmethod
    def _route_segments(sequence: Sequence[MapMarker], max_waypoints: int = 5) -> List[tuple[MapMarker, List[MapMarker], MapMarker]]:
        """현재 기본 공급자의 경유지 상한을 고려해 연속 구간으로 분할한다."""
        if len(sequence) < 2:
            return []
        segments: List[tuple[MapMarker, List[MapMarker], MapMarker]] = []
        idx = 0
        last = len(sequence) - 1
        while idx < last:
            remaining_edges = last - idx
            max_edges = max(1, int(max_waypoints or 5) + 1)
            end_idx = last if remaining_edges <= max_edges else idx + max_edges
            start = sequence[idx]
            end = sequence[end_idx]
            waypoints = list(sequence[idx + 1:end_idx])
            segments.append((start, waypoints, end))
            idx = end_idx
        return segments

    @staticmethod
    def _apply_sequence_roles(markers: Iterable[MapMarker], team: str, sequence: Sequence[MapMarker]) -> None:
        members = [m for m in markers if m.visible and m.role != "제외" and m.team == team]
        for marker in members:
            marker.role = "경유지"
        if sequence:
            sequence[0].role = "시점"
            if len(sequence) > 1:
                sequence[-1].role = "종점"

    @staticmethod
    def build_route_plan(
        markers: Iterable[MapMarker],
        team: str = "1팀",
        route_option: str = "최소시간 우선",
        tmap_key: str = "",
        request_tmap: bool = True,
        route_keys: dict | None = None,
        request_route_api: bool | None = None,
        optimize_order: bool = True,
        sequence_override: Sequence[MapMarker] | None = None,
    ) -> tuple[RoutePlan, List[ApiLog]]:
        markers_list = list(markers)
        route_keys = normalize_route_keys(route_keys, tmap_key=tmap_key)
        do_request = bool(request_tmap if request_route_api is None else request_route_api)
        selected = [m for m in markers_list if m.visible and m.team == team and m.role != "제외"]
        if sequence_override is not None:
            sequence = [m for m in sequence_override if m in selected and RouteService._valid_xy(m)]
            start = sequence[0] if sequence else None
            end = sequence[-1] if len(sequence) > 1 else None
            waypoints = sequence[1:-1] if len(sequence) > 2 else []
            if start and end and any(bool(getattr(marker, "route_priority", False)) for marker in waypoints):
                waypoints = TeamRouteOptimizer.optimize_waypoint_order(start, waypoints, end)
                sequence = [start, *waypoints, end]
        else:
            start = next((m for m in selected if m.role == "시점"), None)
            end = next((m for m in selected if m.role == "종점"), None)
            raw_waypoints = [m for m in selected if m.role == "경유지"]
            has_manual_order = any(int(getattr(m, "waypoint_order", 0) or 0) > 0 for m in raw_waypoints)
            if has_manual_order:
                waypoints = sorted(raw_waypoints, key=lambda m: (
                    not bool(getattr(m, "route_priority", False)),
                    int(getattr(m, "waypoint_order", 0) or 0) <= 0,
                    int(getattr(m, "waypoint_order", 0) or 0), str(m.point_id),
                ))
            else:
                waypoints = TeamRouteOptimizer.optimize_waypoint_order(start, raw_waypoints, end) if optimize_order else raw_waypoints
            sequence = ([start] if start else []) + list(waypoints) + ([end] if end else [])

        route_id = f"{team}_{route_option}".replace(" ", "_")
        plan = RoutePlan(
            route_id=route_id,
            team=team,
            route_option=route_option,
            start=start.name if start else "",
            waypoints=[m.name for m in waypoints],
            end=end.name if end else "",
            status="경로요청대기" if start and end else "시점/종점필요",
            optimization_method=("사용자 지정 경유 순서" if sequence_override is None and 'has_manual_order' in locals() and has_manual_order
                                 else OPTIMIZATION_METHOD if optimize_order and sequence_override is None
                                 else "사용자/후보 지정 순서"),
            waypoint_count=len(waypoints),
            memo="",
        )
        logs: List[ApiLog] = []

        if not (start and end):
            return plan, logs
        if not (RouteService._valid_xy(start) and RouteService._valid_xy(end)):
            plan.status = "좌표오류"
            return plan, logs

        valid_waypoints = [m for m in waypoints if RouteService._valid_xy(m)]
        plan.waypoints = [m.name for m in valid_waypoints]
        plan.waypoint_count = len(valid_waypoints)

        if not do_request:
            plan.status = "경로요청대기"
            return plan, logs
        if not any([route_keys.get("KAKAO_REST_API_KEY"), route_keys.get("TMAP_APP_KEY"), route_keys.get("NAVER_ROUTE_ENABLED") and route_keys.get("NAVER_MAPS_API_KEY_ID") and route_keys.get("NAVER_MAPS_API_KEY")]):
            plan.status = "경로API키없음"
            return plan, logs

        sequence = [start] + valid_waypoints + [end]
        cache_key = route_fingerprint(team, sequence, route_option, route_keys)
        cached = route_plan_memory_cache().get(cache_key)
        if cached is not None:
            cached_plan, cached_logs = cached
            api_quota_service().record_cache_hit(primary_quota_provider(route_keys), "route_plan_5min")
            cached_logs.append(ApiLog(
                row_id=0, step="경로 5분 메모리 캐시", api_name=cached_plan.provider or "경로 API",
                request_summary=f"{team} / {route_option}", response_status="CACHE_HIT",
                result_count=1, selected_candidate="기존 경로 재사용",
                memo="동일 좌표·순서·옵션의 5분 이내 결과라 외부 API를 호출하지 않았습니다.",
            ))
            return cached_plan, cached_logs

        client = RouteProviderChainClient(route_keys)
        segments = RouteService._route_segments(sequence, max_waypoints=primary_max_waypoints(route_keys))
        if not segments:
            plan.status = "경로요청실패"
            return plan, logs

        def _fetch(seg_no: int, seg_start: MapMarker, seg_waypoints: List[MapMarker], seg_end: MapMarker):
            return seg_no, client.route_car(
                RouteService._marker_payload(seg_start),
                RouteService._marker_payload(seg_end),
                [RouteService._marker_payload(m) for m in seg_waypoints],
                route_option=route_option,
                row_id=seg_no,
            )

        ok_segments = 0
        results_by_seg: dict[int, tuple] = {}
        max_workers = min(2, len(segments))
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futures = [
                pool.submit(_fetch, seg_no, seg_start, seg_waypoints, seg_end)
                for seg_no, (seg_start, seg_waypoints, seg_end) in enumerate(segments, start=1)
            ]
            for future in futures:
                seg_no, (result, api_logs) = future.result()
                results_by_seg[seg_no] = (result, api_logs)

        used_providers: list[str] = []
        for seg_no in sorted(results_by_seg):
            result, api_logs = results_by_seg[seg_no]
            logs.extend(api_logs)
            if not result:
                continue
            ok_segments += 1
            provider_name = str(result.get("provider") or "경로 API").strip()
            if provider_name and provider_name not in used_providers:
                used_providers.append(provider_name)
            RouteService._aggregate_segment_result(plan, result, seg_no)

        if used_providers:
            plan.provider = " + ".join(used_providers)
        plan.segment_count = len(segments)
        if ok_segments == len(segments):
            plan.status = "경로조회성공" if plan.path_coordinates else "경로요약성공"
        elif ok_segments > 0:
            plan.status = "부분성공"
        else:
            plan.status = "경로요청실패"
        plan.memo = ""
        if plan.status in RouteService.SUCCESS_STATUSES:
            route_plan_memory_cache().put(cache_key, plan, logs)
        return plan, logs

    @staticmethod
    def _estimated_segment_calls(markers: Iterable[MapMarker], team: str, route_keys: dict | None = None) -> int:
        """한 번의 팀 경로계획에 필요한 기본 공급자 최소 물리 호출 수를 추정한다."""
        count = sum(
            1 for marker in markers
            if marker.visible and marker.role != "제외" and marker.team == team
            and RouteService._valid_xy(marker)
        )
        if count < 2:
            return 0
        max_waypoints = primary_max_waypoints(route_keys)
        max_edges = max_waypoints + 1
        return max(1, (count - 1 + max_edges - 1) // max_edges)

    @staticmethod
    def _route_quota_mode(estimated_base_calls: int = 1, route_keys: dict | None = None) -> tuple[int, bool, bool]:
        """잔여량과 예상 세그먼트 수로 후보수·팀편성평가·재시도를 결정한다.

        단순 잔여 건수만 보지 않고 실제 팀 수와 경유지 분할로 예상되는 최소 호출량을
        기준으로 계산해, 대형 프로젝트가 중간에 무료 한도를 소진하는 일을 줄인다.
        """
        try:
            row = api_quota_service().snapshot().get(primary_quota_provider(route_keys))
            remaining = int(row.daily_remaining) if row and row.daily_remaining >= 0 else 1000
        except Exception:
            remaining = 1000
        base = max(1, int(estimated_base_calls or 1))
        if remaining >= base * 7 + 10:
            return 3, True, True
        if remaining >= base * 4 + 5:
            return 3, False, True
        if remaining >= base * 3 + 3:
            return 2, False, True
        if remaining >= base * 2 + 2:
            return 1, False, True
        return 1, False, False

    @staticmethod
    def _best_team_route_via_api(
        markers: List[MapMarker],
        team: str,
        route_option: str,
        route_keys: dict,
        request_route_api: bool,
        analysis_mode: str = ROUTE_MODE_FAST,
        cancel_check: Callable[[], bool] | None = None,
    ) -> tuple[RoutePlan, List[ApiLog]]:
        """분석 모드별로 최종 경로 호출량을 제한한다.

        빠른 분석은 로컬 순서 계산 후 1회, 사용자 지정은 현재 순서로 1회,
        정밀 비교만 로컬 상위 후보 최대 2개를 실제 도로 API로 비교한다.
        """
        mode = normalize_route_mode(analysis_mode)
        if mode in {ROUTE_MODE_FAST, ROUTE_MODE_MANUAL} or not request_route_api:
            plan, logs = RouteService.build_route_plan(
                markers, team, route_option, route_keys=route_keys,
                request_route_api=request_route_api,
                optimize_order=(mode == ROUTE_MODE_FAST),
            )
            if mode == ROUTE_MODE_FAST:
                plan.optimization_method = "로컬 최근접/2-opt + 팀당 최종 API 1회"
            elif mode == ROUTE_MODE_MANUAL:
                plan.optimization_method = "사용자 지정 시점·경유 순서 + 팀당 최종 API 1회"
            return plan, logs

        candidates = TeamRouteOptimizer.sequence_candidates_for_team(markers, team, max_candidates=2)
        if not candidates:
            return RouteService.build_route_plan(
                markers, team, route_option, route_keys=route_keys,
                request_route_api=request_route_api, optimize_order=True,
            )

        best_plan: RoutePlan | None = None
        best_sequence: list[MapMarker] | None = None
        logs: List[ApiLog] = []
        for idx, sequence in enumerate(candidates[:2], start=1):
            if cancel_check and cancel_check():
                break
            plan, candidate_logs = RouteService.build_route_plan(
                markers, team, route_option, route_keys=route_keys,
                request_route_api=request_route_api, optimize_order=False,
                sequence_override=sequence,
            )
            logs.extend(candidate_logs)
            logs.append(ApiLog(
                row_id=idx,
                step="정밀 경로 후보 비교",
                api_name=plan.provider or "경로 API",
                request_summary=f"{team} 후보 {idx}/{min(2, len(candidates))}: " + " → ".join(m.name for m in sequence),
                response_status=plan.status,
                result_count=1 if plan.status in RouteService.SUCCESS_STATUSES else 0,
                selected_candidate=f"거리={plan.total_distance_m}, 시간={plan.total_duration_sec}",
                memo="정밀 비교 모드에서만 상위 2개 로컬 후보를 API로 확인합니다.",
            ))
            if best_plan is None or RouteService._plan_score(plan, route_option) < RouteService._plan_score(best_plan, route_option):
                best_plan = plan
                best_sequence = list(sequence)

        if best_plan is None:
            return RouteService.build_route_plan(
                markers, team, route_option, route_keys=route_keys,
                request_route_api=request_route_api, optimize_order=True,
            )
        if best_sequence:
            RouteService._apply_sequence_roles(markers, team, best_sequence)
        best_plan.optimization_method = "로컬 상위 2개 후보 정밀 API 비교"
        return best_plan, logs

    @staticmethod
    def _assignment_candidates(markers: List[MapMarker], team_count: int) -> list[tuple[str, List[MapMarker]]]:
        candidates: list[tuple[str, List[MapMarker]]] = []

        current = deepcopy(markers)
        TeamRouteOptimizer.apply_roles_for_existing_teams(current, TeamRouteOptimizer.team_names(team_count))
        candidates.append(("현재 편성", current))

        spatial = deepcopy(markers)
        TeamRouteOptimizer.assign_unbalanced_clustered(spatial, team_count)
        TeamRouteOptimizer.apply_roles_for_existing_teams(spatial, TeamRouteOptimizer.team_names(team_count))
        candidates.append(("공간 군집 편성", spatial))

        angular = deepcopy(markers)
        TeamRouteOptimizer.assign_angular_gap_clusters(angular, team_count)
        TeamRouteOptimizer.apply_roles_for_existing_teams(angular, TeamRouteOptimizer.team_names(team_count))
        candidates.append(("공간 단절 편성", angular))
        return candidates

    @staticmethod
    def _optimize_assignment_via_api(
        markers: List[MapMarker],
        route_option: str,
        team_count: int,
        route_keys: dict,
        progress_callback: Callable[[int, int, str, str], None] | None = None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> tuple[str, List[ApiLog]]:
        """여러 팀 편성 후보를 실제 경로 API 비용으로 비교해 최적 후보를 원본에 반영한다.

        모든 가능한 배정을 전수 탐색하지 않는다. API 호출량을 통제하기 위해 서로 다른
        공간 후보안만 생성하고, 각 후보안의 팀별 경로 API 총 이동시간/거리를 합산한다.
        팀별 지점 수 균등 패널티는 적용하지 않는다.
        """
        if (
            TeamRouteOptimizer.fixed_assignment_conflicts(markers, team_count)
            or TeamRouteOptimizer.fixed_endpoint_conflicts(markers)
        ):
            return "현재 편성", []
        if team_count <= 1:
            return "현재 편성", []

        candidates = RouteService._assignment_candidates(markers, team_count)
        teams = TeamRouteOptimizer.team_names(team_count)
        best_name = candidates[0][0]
        best_markers = candidates[0][1]
        best_score: tuple[float, float, float] | None = None
        logs: List[ApiLog] = []

        total_steps = len(candidates)
        for candidate_idx, (candidate_name, candidate_markers) in enumerate(candidates, start=1):
            if cancel_check and cancel_check():
                break
            if progress_callback:
                progress_callback(candidate_idx, total_steps, "팀편성", f"{candidate_name} API 평가")
            total_primary = 0.0
            total_secondary = 0.0
            failures = 0.0
            for team in teams:
                sequence_candidates = TeamRouteOptimizer.sequence_candidates_for_team(candidate_markers, team, max_candidates=1)
                sequence = sequence_candidates[0] if sequence_candidates else None
                plan, candidate_logs = RouteService.build_route_plan(
                    candidate_markers, team, route_option, route_keys=route_keys,
                    request_route_api=True, optimize_order=False, sequence_override=sequence,
                )
                logs.extend(candidate_logs)
                score = RouteService._plan_score(plan, route_option)
                failures += score[0]
                total_primary += score[1]
                total_secondary += score[2]
                if cancel_check and cancel_check():
                    break
            aggregate = (failures, total_primary, total_secondary)
            logs.append(ApiLog(
                row_id=candidate_idx,
                step="경로 API 팀편성 후보 평가",
                api_name="자동 공급자",
                request_summary=f"{candidate_name} / {team_count}개 팀",
                response_status="평가완료" if failures < 1000 else "평가실패",
                result_count=team_count if failures < 1000 else 0,
                selected_candidate=f"목적값={total_primary:.2f}, 보조값={total_secondary:.2f}",
                memo="팀별 지점수 균등 패널티 없이 실제 경로 API 비용 합계를 비교합니다.",
            ))
            if best_score is None or aggregate < best_score:
                best_score = aggregate
                best_name = candidate_name
                best_markers = candidate_markers

        chosen_by_id = {str(m.point_id): m for m in best_markers}
        for marker in markers:
            chosen = chosen_by_id.get(str(marker.point_id))
            if chosen is not None:
                marker.team = chosen.team
                marker.role = chosen.role
        return best_name, logs

    @staticmethod
    def build_team_routes_with_summary(
        markers: Iterable[MapMarker],
        route_option: str = "최소시간 우선",
        team_count: int = 1,
        tmap_key: str = "",
        request_tmap: bool = True,
        route_keys: dict | None = None,
        request_route_api: bool | None = None,
        optimize_order: bool = True,
        progress_callback: Callable[[int, int, str, str], None] | None = None,
        cancel_check: Callable[[], bool] | None = None,
        selected_teams: Sequence[str] | None = None,
        optimize_assignment_via_api: bool = False,
        analysis_mode: str = ROUTE_MODE_FAST,
    ) -> tuple[List[RoutePlan], List[ApiLog], List[TeamRouteSummary]]:
        """전체팀 또는 선택팀을 순차 분석한다.

        P0 정책에 따라 팀 편성은 로컬에서 계산한다. 빠른/사용자 지정 모드는 팀당 최종
        경로 한 번만 호출하고, 정밀 비교 모드는 로컬 상위 후보 최대 두 개만 API로 비교한다.
        """
        markers_list = list(markers)
        route_keys = normalize_route_keys(route_keys, tmap_key=tmap_key)
        do_request = bool(request_tmap if request_route_api is None else request_route_api)
        analysis_mode = normalize_route_mode(analysis_mode)
        configured_teams = TeamRouteOptimizer.team_names(team_count)
        marker_teams = {
            str(m.team) for m in markers_list
            if m.visible and m.role != "제외" and str(m.team or "").strip()
        }
        active_teams = sorted(marker_teams, key=RouteService._team_sort_key)
        if selected_teams:
            requested = {str(t) for t in selected_teams}
            team_names = [t for t in active_teams if t in requested]
        else:
            team_names = active_teams or configured_teams[:1]

        routes: List[RoutePlan] = []
        logs: List[ApiLog] = []
        summaries: List[TeamRouteSummary] = []
        full_run = not selected_teams or set(team_names) == set(active_teams)
        assignment_name = "로컬 편성"
        # P0: 팀 편성 후보를 도로 API로 평가하지 않는다. 기존 인자는 하위호환용으로만 받는다.
        if optimize_assignment_via_api:
            logs.append(ApiLog(
                row_id=0, step="API 효율 최적화", api_name="경로 서비스",
                request_summary="팀 편성 후보 API 평가", response_status="LOCAL_ONLY",
                result_count=0, selected_candidate="로컬 공간 편성",
                memo="P0 정책에 따라 팀 편성은 로컬에서만 계산하고 도로 API 후보평가는 생략합니다.",
            ))
        optimize_assignment_via_api = False
        estimated_base_calls = sum(
            RouteService._estimated_segment_calls(markers_list, team, route_keys) for team in team_names
        )
        quota_candidate_limit, quota_allows_assignment, _quota_allows_retry = RouteService._route_quota_mode(
            estimated_base_calls, route_keys
        )
        if (
            full_run and optimize_assignment_via_api and optimize_order and do_request
            and not quota_allows_assignment and len(team_names) > 1
        ):
            logs.append(ApiLog(
                row_id=0, step="경로 API 무료한도 보호", api_name="자동 공급자",
                request_summary=f"예상 최소 호출 {estimated_base_calls}건 / 후보 상한 {quota_candidate_limit}",
                response_status="ASSIGNMENT_SKIPPED", result_count=0, selected_candidate="",
                memo="잔여 안전예산 대비 호출량이 커 팀편성 API 비교를 생략하고 로컬 공간편성을 사용합니다.",
            ))
        if (
            full_run and optimize_assignment_via_api and optimize_order and do_request
            and quota_allows_assignment and len(team_names) > 1
        ):
            assignment_name, assignment_logs = RouteService._optimize_assignment_via_api(
                markers_list, route_option, len(team_names), route_keys,
                progress_callback=progress_callback, cancel_check=cancel_check,
            )
            logs.extend(assignment_logs)
            marker_teams = {
                str(m.team) for m in markers_list
                if m.visible and m.role != "제외" and str(m.team or "").strip()
            }
            active_teams = sorted(marker_teams, key=RouteService._team_sort_key)
            team_names = active_teams

        total = len(team_names)
        for position, team in enumerate(team_names, start=1):
            if cancel_check and cancel_check():
                break
            if progress_callback:
                progress_callback(position, total, team, "분석 시작")

            final_plan: RoutePlan | None = None
            team_logs: List[ApiLog] = []
            if cancel_check and cancel_check():
                break
            final_plan, team_logs = RouteService._best_team_route_via_api(
                markers_list, team, route_option, route_keys, do_request,
                analysis_mode=analysis_mode,
                cancel_check=cancel_check,
            )

            if final_plan is None:
                if cancel_check and cancel_check():
                    break
                final_plan = RoutePlan(route_id=f"{team}_{route_option}", team=team, route_option=route_option, status="경로요청실패")

            routes.append(final_plan)
            logs.extend(team_logs)
            summaries.append(RouteService._make_route_summary(team, markers_list, final_plan))
            if progress_callback:
                progress_callback(position, total, team, final_plan.status)
            if position < total and do_request:
                time.sleep(0.18)

        return routes, logs, summaries

    @staticmethod
    def build_team_routes(
        markers: Iterable[MapMarker],
        route_option: str = "최소시간 우선",
        team_count: int = 1,
        tmap_key: str = "",
        request_tmap: bool = True,
        route_keys: dict | None = None,
        request_route_api: bool | None = None,
    ) -> tuple[List[RoutePlan], List[ApiLog]]:
        routes, logs, _summaries = RouteService.build_team_routes_with_summary(
            markers, route_option, team_count, tmap_key=tmap_key, request_tmap=request_tmap,
            route_keys=route_keys, request_route_api=request_route_api,
            analysis_mode=ROUTE_MODE_FAST,
        )
        return routes, logs
