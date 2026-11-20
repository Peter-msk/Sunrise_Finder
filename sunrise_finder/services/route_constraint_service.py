# -*- coding: utf-8 -*-
"""Non-destructive route and field-work constraint assessment.

Constraints are opt-in and do not alter provider requests or route geometry.
Impossible point/time settings are blocked before routing; provider travel
metrics and transparent, user-configured survey-time estimates are assessed
after routing and preserved for review.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Iterable, Sequence

from ..models import MapMarker, RouteConstraintFinding, RouteConstraintProfile, RoutePlan


@dataclass(frozen=True)
class RouteConstraintViolation:
    team: str
    constraint: str
    actual: float
    limit: float
    unit: str
    phase: str = "사후 초과"
    detail: str = ""

    def message(self) -> str:
        if self.detail:
            return f"{self.team}: {self.detail}"
        if self.phase in {"예상", "사후 평가"}:
            value = f"{self.actual:g}{self.unit}"
            if self.limit > 0:
                return f"{self.team}: 예상 총 작업시간 {value} (한도 {self.limit:g}{self.unit} 이내)"
            return f"{self.team}: 예상 총 작업시간 {value}"
        return f"{self.team}: {self.constraint} {self.actual:g}{self.unit} > {self.limit:g}{self.unit}"

    def to_finding(self, route_id: str = "", created_at: str = "") -> RouteConstraintFinding:
        payload = {
            "route_id": str(route_id or ""), "team": self.team,
            "constraint": self.constraint, "actual": self.actual, "limit": self.limit,
            "unit": self.unit, "phase": self.phase, "detail": self.detail,
        }
        if created_at:
            payload["created_at"] = created_at
        return RouteConstraintFinding(**payload)


class RouteConstraintService:
    @staticmethod
    def replace_findings_for_teams(existing: Iterable[RouteConstraintFinding], teams: Iterable[str], findings: Iterable[RouteConstraintFinding]) -> list[RouteConstraintFinding]:
        """Replace the latest constraint assessment for evaluated teams only."""
        team_keys = {str(team) for team in teams}
        retained = [item for item in existing if str(item.team) not in team_keys]
        return retained + [item for item in findings if str(item.team) in team_keys]

    @staticmethod
    def _positive_number(value: object) -> float:
        try:
            number = float(value or 0)
        except (TypeError, ValueError, OverflowError):
            return 0.0
        return number if math.isfinite(number) and number > 0 else 0.0

    @staticmethod
    def _active_marker_counts(markers: Iterable[MapMarker]) -> dict[str, int]:
        counts: dict[str, int] = {}
        for marker in markers:
            if not marker.visible or marker.role == "제외":
                continue
            team = str(marker.team)
            counts[team] = counts.get(team, 0) + 1
        return counts

    @staticmethod
    def _parse_work_window(profile: RouteConstraintProfile) -> tuple[int | None, int | None, str]:
        start_text = str(getattr(profile, "workday_start", "") or "").strip()
        end_text = str(getattr(profile, "workday_end", "") or "").strip()
        if not start_text and not end_text:
            return None, None, ""
        if not start_text or not end_text:
            return None, None, "작업시간대를 사용하려면 시작시각과 종료시각을 모두 입력해야 합니다."

        def parse(value: str) -> int | None:
            if len(value) != 5 or value[2] != ":" or not value[:2].isdigit() or not value[3:].isdigit():
                return None
            hour, minute = int(value[:2]), int(value[3:])
            if hour > 23 or minute > 59:
                return None
            return hour * 60 + minute

        start_minute = parse(start_text)
        end_minute = parse(end_text)
        if start_minute is None or end_minute is None:
            return None, None, "작업시간대는 24시간제 HH:mm 형식이어야 합니다."
        if end_minute <= start_minute:
            return None, None, "당일 작업시간대 종료는 시작시각보다 늦어야 합니다."
        return start_minute, end_minute, ""

    @staticmethod
    def precheck(profile: RouteConstraintProfile, markers: Iterable[MapMarker], teams: Sequence[str]) -> list[RouteConstraintViolation]:
        if not profile.enabled:
            return []
        try:
            point_limit = int(profile.max_points_per_team or 0)
        except (TypeError, ValueError, OverflowError):
            point_limit = 0
        total_work_limit = RouteConstraintService._positive_number(profile.max_total_work_minutes)
        survey_rate = RouteConstraintService._positive_number(profile.survey_minutes_per_point)
        window_start, window_end, window_error = RouteConstraintService._parse_work_window(profile)
        window_requested = bool(str(getattr(profile, "workday_start", "") or "").strip()
                                or str(getattr(profile, "workday_end", "") or "").strip())
        counts = RouteConstraintService._active_marker_counts(markers)
        rows: list[RouteConstraintViolation] = []
        for team_value in teams:
            team = str(team_value)
            count = counts.get(team, 0)
            if point_limit > 0 and count > point_limit:
                rows.append(RouteConstraintViolation(team, "지점수", float(count), float(point_limit), "개", "사전 차단"))
            if window_error:
                rows.append(RouteConstraintViolation(
                    team, "작업시간대 설정", 0.0, 0.0, "분", "사전 차단", window_error,
                ))
                continue
            if total_work_limit <= 0 and not window_requested:
                continue
            if survey_rate <= 0:
                rows.append(RouteConstraintViolation(
                    team, "조사시간 설정", 0.0, total_work_limit, "분", "사전 차단",
                    "팀 총 작업시간 또는 시간대 제약을 적용하려면 지점당 평균 조사시간을 1분 이상 설정하세요.",
                ))
                continue
            survey_only_minutes = survey_rate * count
            if total_work_limit > 0 and survey_only_minutes > total_work_limit:
                rows.append(RouteConstraintViolation(
                    team, "조사시간(이동 제외)", survey_only_minutes, total_work_limit, "분", "사전 차단",
                    f"이동시간을 더하기 전 조사시간만 {survey_only_minutes:g}분으로 팀 총 작업시간 한도 {total_work_limit:g}분을 초과합니다.",
                ))
            if window_requested and window_start is not None and window_end is not None:
                available_minutes = float(window_end - window_start)
                if survey_only_minutes > available_minutes:
                    rows.append(RouteConstraintViolation(
                        team, "작업시간대(이동 제외)", survey_only_minutes, available_minutes, "분", "사전 차단",
                        f"이동시간을 더하기 전 조사시간만 {survey_only_minutes:g}분으로 작업시간대 한도 {available_minutes:g}분을 초과합니다.",
                    ))
        return rows

    @staticmethod
    def evaluate(
        profile: RouteConstraintProfile,
        plans: Iterable[RoutePlan],
        markers: Iterable[MapMarker] | None = None,
    ) -> list[RouteConstraintViolation]:
        if not profile.enabled:
            return []
        rows: list[RouteConstraintViolation] = []
        marker_counts = RouteConstraintService._active_marker_counts(markers) if markers is not None else None
        distance_limit = RouteConstraintService._positive_number(profile.max_distance_km)
        travel_limit = RouteConstraintService._positive_number(profile.max_duration_minutes)
        survey_rate = RouteConstraintService._positive_number(profile.survey_minutes_per_point)
        total_work_limit = RouteConstraintService._positive_number(profile.max_total_work_minutes)
        window_start, window_end, window_error = RouteConstraintService._parse_work_window(profile)
        window_requested = bool(str(getattr(profile, "workday_start", "") or "").strip()
                                or str(getattr(profile, "workday_end", "") or "").strip())

        for plan in plans:
            distance_km = RouteConstraintService._positive_or_zero(plan.total_distance_m, scale=1 / 1000.0)
            travel_minutes = RouteConstraintService._positive_or_zero(plan.total_duration_sec, scale=1 / 60.0)
            if distance_limit > 0 and distance_km > distance_limit:
                rows.append(RouteConstraintViolation(str(plan.team), "이동거리", distance_km, distance_limit, "km"))
            if travel_limit > 0 and travel_minutes > travel_limit:
                rows.append(RouteConstraintViolation(str(plan.team), "이동시간", travel_minutes, travel_limit, "분"))

            if survey_rate <= 0 and total_work_limit <= 0 and not window_requested:
                continue
            team = str(plan.team)
            if window_error:
                rows.append(RouteConstraintViolation(
                    team, "작업시간대 설정", 0.0, 0.0, "분", "미평가", window_error,
                ))
                continue
            if survey_rate <= 0:
                rows.append(RouteConstraintViolation(
                    team, "총 작업시간", 0.0, total_work_limit, "분", "미평가",
                    "지점당 평균 조사시간이 설정되지 않아 팀 총 작업시간을 평가하지 못했습니다.",
                ))
                continue
            if marker_counts is None or marker_counts.get(team, 0) <= 0:
                rows.append(RouteConstraintViolation(
                    team, "총 작업시간", 0.0, total_work_limit, "분", "미평가",
                    "활성 조사 지점 수를 확인할 수 없어 팀 총 작업시간을 산정하지 못했습니다.",
                ))
                continue
            if not RouteConstraintService._has_number(plan.total_duration_sec):
                rows.append(RouteConstraintViolation(
                    team, "총 작업시간", 0.0, total_work_limit, "분", "미평가",
                    "경로 API 이동시간이 없어 팀 총 작업시간을 산정하지 못했습니다.",
                ))
                continue
            estimated_total = travel_minutes + survey_rate * marker_counts[team]
            phase = "예상"
            if total_work_limit > 0:
                phase = "사후 초과" if estimated_total > total_work_limit else "사후 평가"
            rows.append(RouteConstraintViolation(
                team, "총 작업시간", estimated_total, total_work_limit, "분", phase,
            ))
            if window_requested and window_start is not None and window_end is not None:
                available_minutes = float(window_end - window_start)
                window_phase = "사후 초과" if estimated_total > available_minutes else "사후 평가"
                start_text = str(profile.workday_start).strip()
                end_text = str(profile.workday_end).strip()
                relation = "초과합니다" if estimated_total > available_minutes else "안에 있습니다"
                detail = (
                    f"예상 총 작업시간 {estimated_total:g}분이 당일 작업시간대 "
                    f"{start_text}~{end_text} ({available_minutes:g}분) {relation}."
                )
                rows.append(RouteConstraintViolation(
                    team, "작업시간대", estimated_total, available_minutes, "분", window_phase, detail,
                ))
        return rows

    @staticmethod
    def _has_number(value: object) -> bool:
        if value in (None, ""):
            return False
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            return False
        return math.isfinite(number) and number >= 0

    @staticmethod
    def _positive_or_zero(value: object, scale: float = 1.0) -> float:
        try:
            number = float(value or 0) * scale
        except (TypeError, ValueError, OverflowError):
            return 0.0
        return number if math.isfinite(number) and number > 0 else 0.0


__all__ = ["RouteConstraintService", "RouteConstraintViolation"]
