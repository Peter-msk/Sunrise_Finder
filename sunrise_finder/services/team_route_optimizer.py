# -*- coding: utf-8 -*-
"""현장조사 지점 팀 배분 및 경유지 순서 최적화 서비스.

v1.0.0부터 단순 round-robin 배정 대신 좌표 기반 클러스터링과
nearest-neighbor + 2-opt 휴리스틱을 적용한다. 이 단계의 목적은 TMAP에
요청하기 전 조사 지점을 업무적으로 타당한 팀/방문순서로 정리하는 것이다.
"""
from __future__ import annotations

import math
from typing import Dict, Iterable, List, Sequence

from ..models import MapMarker


class TeamRouteOptimizer:
    MAX_TEAM_COUNT = 30

    @staticmethod
    def team_name(index: int) -> str:
        try:
            idx = int(index)
        except Exception:
            idx = 1
        return f"{max(1, idx)}팀"

    @staticmethod
    def team_names(team_count: int | str = 1) -> list[str]:
        count = TeamRouteOptimizer.clamp_team_count(team_count)
        return [TeamRouteOptimizer.team_name(idx) for idx in range(1, count + 1)]

    @staticmethod
    def fixed_assignment_conflicts(markers: Iterable[MapMarker], team_count: int = 1) -> list[MapMarker]:
        """활성 고정 팀·출발·복귀 지점 중 선택한 팀 수 밖에 있는 마커를 반환한다."""
        allowed = set(TeamRouteOptimizer.team_names(team_count))
        return [
            marker for marker in markers
            if (
                bool(getattr(marker, "fixed_team_assignment", False))
                or bool(getattr(marker, "fixed_route_endpoint", False))
            )
            and bool(getattr(marker, "visible", True))
            and str(getattr(marker, "role", "미지정")) != "제외"
            and str(marker.team) not in allowed
        ]

    @staticmethod
    def fixed_endpoint_conflicts(markers: Iterable[MapMarker]) -> list[MapMarker]:
        """Return active endpoint locks with an invalid role or duplicate locked role per team."""
        active = TeamRouteOptimizer._active(markers)
        conflicts = [
            marker for marker in active
            if bool(getattr(marker, "fixed_route_endpoint", False))
            and marker.role not in {"시점", "종점"}
        ]
        locked_by_team: Dict[str, list[MapMarker]] = {}
        for marker in active:
            if bool(getattr(marker, "fixed_route_endpoint", False)) and marker.role in {"시점", "종점"}:
                locked_by_team.setdefault(str(marker.team), []).append(marker)
        for locked in locked_by_team.values():
            for role in ("시점", "종점"):
                same_role = [marker for marker in locked if marker.role == role]
                if len(same_role) > 1:
                    conflicts.extend(same_role)
        seen: set[int] = set()
        return [marker for marker in conflicts if not (id(marker) in seen or seen.add(id(marker)))]

    @staticmethod
    def clamp_team_count(team_count: int | str = 1) -> int:
        try:
            value = int(team_count or 1)
        except Exception:
            value = 1
        return max(1, min(value, TeamRouteOptimizer.MAX_TEAM_COUNT))

    @staticmethod
    def _xy(marker: MapMarker) -> tuple[float, float] | None:
        try:
            if marker.x in (None, "") or marker.y in (None, ""):
                return None
            return float(marker.x), float(marker.y)
        except Exception:
            return None

    @staticmethod
    def _distance(a: MapMarker, b: MapMarker) -> float:
        ax, ay = TeamRouteOptimizer._xy(a) or (0.0, 0.0)
        bx, by = TeamRouteOptimizer._xy(b) or (0.0, 0.0)
        # 국내 소규모 현장조사 클러스터링 용도: 경위도 근사거리(m)
        lat_scale = 111_320.0
        lon_scale = 111_320.0 * math.cos(math.radians((ay + by) / 2.0))
        dx = (ax - bx) * lon_scale
        dy = (ay - by) * lat_scale
        return math.hypot(dx, dy)

    @staticmethod
    def _distance_xy(a: tuple[float, float], b: tuple[float, float]) -> float:
        ax, ay = a
        bx, by = b
        lat_scale = 111_320.0
        lon_scale = 111_320.0 * math.cos(math.radians((ay + by) / 2.0))
        return math.hypot((ax - bx) * lon_scale, (ay - by) * lat_scale)

    @staticmethod
    def _active(markers: Iterable[MapMarker]) -> List[MapMarker]:
        return [m for m in markers if m.visible and m.role != "제외"]

    @staticmethod
    def assign_round_robin(markers: List[MapMarker], team_count: int = 1) -> List[MapMarker]:
        """기존 호환용 단순 배정."""
        team_count = TeamRouteOptimizer.clamp_team_count(team_count)
        if TeamRouteOptimizer.fixed_assignment_conflicts(markers, team_count):
            return markers
        movable = [
            m for m in markers
            if not bool(getattr(m, "fixed_team_assignment", False))
            and not bool(getattr(m, "fixed_route_endpoint", False))
        ]
        for idx, marker in enumerate(movable):
            marker.team = f"{(idx % team_count) + 1}팀"
        return markers

    @staticmethod
    def _seed_markers(markers: Sequence[MapMarker], team_count: int) -> List[MapMarker]:
        valid = [m for m in markers if TeamRouteOptimizer._xy(m)]
        if not valid:
            return []
        seeds = [min(valid, key=lambda m: (TeamRouteOptimizer._xy(m)[0], TeamRouteOptimizer._xy(m)[1]))]
        while len(seeds) < team_count and len(seeds) < len(valid):
            candidates = [m for m in valid if m not in seeds]
            next_seed = max(candidates, key=lambda m: min(TeamRouteOptimizer._distance(m, s) for s in seeds))
            seeds.append(next_seed)
        return seeds

    @staticmethod
    def assign_clustered(markers: List[MapMarker], team_count: int = 1, preserve_start_end: bool = True) -> List[MapMarker]:
        """좌표 기반 사용자 지정 팀 수 자동 배정.

        - 시점/종점으로 이미 지정된 마커는 preserve_start_end=True일 때 기존 팀을 유지한다.
        - 나머지 마커는 좌표 기반 클러스터링으로 가까운 팀에 배정한다.
        - 좌표가 없는 마커는 마지막에 round-robin 방식으로 보정 배정한다.
        """
        team_count = TeamRouteOptimizer.clamp_team_count(team_count)
        allowed_teams = TeamRouteOptimizer.team_names(team_count)
        if TeamRouteOptimizer.fixed_assignment_conflicts(markers, team_count):
            return markers
        if team_count == 1:
            for m in markers:
                if (
                    m.visible and m.role != "제외"
                    and not bool(getattr(m, "fixed_team_assignment", False))
                    and not bool(getattr(m, "fixed_route_endpoint", False))
                ):
                    m.team = "1팀"
            return markers

        active = TeamRouteOptimizer._active(markers)
        valid = [m for m in active if TeamRouteOptimizer._xy(m)]
        invalid = [m for m in active if not TeamRouteOptimizer._xy(m)]
        if not valid:
            return TeamRouteOptimizer.assign_round_robin(markers, team_count)

        pinned = [
            m for m in active
            if bool(getattr(m, "fixed_team_assignment", False))
            or bool(getattr(m, "fixed_route_endpoint", False))
            or (preserve_start_end and m.role in {"시점", "종점"} and m.team in allowed_teams)
        ]
        pinned_ids = {id(m) for m in pinned}
        fixed_by_team: Dict[str, List[MapMarker]] = {
            team: [m for m in pinned if m.team == team and TeamRouteOptimizer._xy(m)]
            for team in allowed_teams
        }

        assignable = [m for m in valid if id(m) not in pinned_ids]
        seed_source = assignable or valid
        seeds = TeamRouteOptimizer._seed_markers(seed_source, team_count)
        centroids: Dict[str, tuple[float, float]] = {}
        for idx, team in enumerate(allowed_teams):
            fixed = fixed_by_team.get(team) or []
            if fixed:
                xs = [TeamRouteOptimizer._xy(m)[0] for m in fixed]
                ys = [TeamRouteOptimizer._xy(m)[1] for m in fixed]
                centroids[team] = (sum(xs) / len(xs), sum(ys) / len(ys))
            elif idx < len(seeds):
                centroids[team] = TeamRouteOptimizer._xy(seeds[idx]) or (0.0, 0.0)
            else:
                centroids[team] = TeamRouteOptimizer._xy(valid[idx % len(valid)]) or (0.0, 0.0)

        for _ in range(8):
            groups: Dict[str, List[MapMarker]] = {team: list(fixed_by_team.get(team) or []) for team in allowed_teams}
            for marker in assignable:
                xy = TeamRouteOptimizer._xy(marker)
                team = min(allowed_teams, key=lambda t: TeamRouteOptimizer._distance_xy(xy, centroids[t]))
                marker.team = team
                groups[team].append(marker)
            for team, members in groups.items():
                valid_members = [m for m in members if TeamRouteOptimizer._xy(m)]
                if valid_members:
                    xs = [TeamRouteOptimizer._xy(m)[0] for m in valid_members]
                    ys = [TeamRouteOptimizer._xy(m)[1] for m in valid_members]
                    centroids[team] = (sum(xs) / len(xs), sum(ys) / len(ys))

        # 경미한 불균형 완화: 고정 시점/종점은 움직이지 않고 일반 경유지만 이동한다.
        groups = {team: [m for m in active if m.team == team] for team in allowed_teams}
        target_max = math.ceil(len(active) / team_count) if active else 0
        for _ in range(20):
            over = [t for t in allowed_teams if len(groups[t]) > target_max]
            under = [t for t in allowed_teams if len(groups[t]) < max(1, math.floor(len(active) / team_count))]
            if not over or not under:
                break
            moved = False
            for src in over:
                movable = [m for m in groups[src] if id(m) not in pinned_ids]
                if not movable:
                    continue
                dst = min(under, key=lambda t: len(groups[t]))
                candidate = min(movable, key=lambda m: TeamRouteOptimizer._distance_xy(TeamRouteOptimizer._xy(m) or centroids[src], centroids[dst]))
                groups[src].remove(candidate)
                groups[dst].append(candidate)
                candidate.team = dst
                moved = True
                break
            if not moved:
                break

        for idx, marker in enumerate(invalid):
            if id(marker) not in pinned_ids:
                marker.team = allowed_teams[idx % team_count]
        return markers

    @staticmethod
    def _nearest_sequence_for_team(members: List[MapMarker]) -> List[MapMarker]:
        """한 팀 안의 방문 순서를 좌표 기준 최근접 순서로 정리한다."""
        valid = [m for m in members if TeamRouteOptimizer._xy(m)]
        invalid = [m for m in members if not TeamRouteOptimizer._xy(m)]
        if len(valid) <= 2:
            return valid + invalid
        # 서쪽/남쪽에 가까운 지점을 시작 후보로 잡아 현장 이동 방향이 자연스럽게 보이게 한다.
        start = min(valid, key=lambda m: (TeamRouteOptimizer._xy(m)[0], TeamRouteOptimizer._xy(m)[1]))
        ordered = [start]
        remaining = [m for m in valid if m is not start]
        current = start
        while remaining:
            nxt = min(remaining, key=lambda m: TeamRouteOptimizer._distance(current, m))
            ordered.append(nxt)
            remaining.remove(nxt)
            current = nxt
        return ordered + invalid

    @staticmethod
    def _apply_route_roles(ordered: List[MapMarker]) -> bool:
        """Assign route roles while keeping explicitly locked departure/return points."""
        if not ordered:
            return True
        locked_starts = [
            m for m in ordered
            if bool(getattr(m, "fixed_route_endpoint", False)) and m.role == "시점"
        ]
        locked_ends = [
            m for m in ordered
            if bool(getattr(m, "fixed_route_endpoint", False)) and m.role == "종점"
        ]
        if len(locked_starts) > 1 or len(locked_ends) > 1:
            return False
        if len(ordered) == 1:
            marker = ordered[0]
            if not bool(getattr(marker, "fixed_route_endpoint", False)):
                marker.role = "시점"
            marker.waypoint_order = 0
            return True

        endpoint_pool = [m for m in ordered if not bool(getattr(m, "route_priority", False))]
        if len(endpoint_pool) < 2:
            endpoint_pool = ordered
        start = locked_starts[0] if locked_starts else endpoint_pool[0]
        end = locked_ends[0] if locked_ends else next(
            (m for m in reversed(endpoint_pool) if m is not start), None
        )
        if end is None or start is end:
            return False
        middle = [marker for marker in ordered if marker is not start and marker is not end]
        middle.sort(key=lambda marker: not bool(getattr(marker, "route_priority", False)))
        for marker in ordered:
            if marker is start:
                marker.role = "시점"
                marker.waypoint_order = 0
            elif marker is end:
                marker.role = "종점"
                marker.waypoint_order = 0
        for index, marker in enumerate(middle, start=1):
            marker.role = "경유지"
            marker.waypoint_order = index
        return True

    @staticmethod
    def assign_balanced_route_roles(markers: List[MapMarker], team_count: int = 1) -> List[MapMarker]:
        """팀 수 선택형 자동분배 + 시점/경유지/종점 자동 지정.

        사용자가 "팀 배정"을 누르면 입력한 팀 수에 맞춰 표시 대상 마커를
        최대한 균등하게 배정하고, 각 팀 내부에서 첫 지점을 시점, 마지막 지점을
        종점, 중간 지점을 경유지로 지정한다. 제외/숨김 마커는 건드리지 않는다.
        """
        team_count = TeamRouteOptimizer.clamp_team_count(team_count)
        allowed = TeamRouteOptimizer.team_names(team_count)
        if TeamRouteOptimizer.fixed_assignment_conflicts(markers, team_count):
            return markers
        active = [m for m in markers if m.visible and m.role != "제외"]
        if not active:
            return markers

        # 좌표 기반 클러스터링을 하되, 기존 시점/종점 고정은 사용자가 자동분배를 명시했으므로 해제한다.
        if TeamRouteOptimizer.fixed_endpoint_conflicts(markers):
            return markers
        TeamRouteOptimizer.assign_clustered(markers, team_count, preserve_start_end=False)

        # 좌표 클러스터링 후에도 팀별 개수를 한 번 더 균등 보정한다.
        groups = {team: [m for m in active if m.team == team] for team in allowed}
        target_min = len(active) // team_count
        for _ in range(max(30, len(active) * 3)):
            counts = [len(groups[t]) for t in allowed]
            if not counts or max(counts) - min(counts) <= 1:
                break
            under = [t for t in allowed if len(groups[t]) < target_min or len(groups[t]) == min(counts)]
            donor_floor = target_min if target_min > 0 else 1
            over = [t for t in allowed if len(groups[t]) > donor_floor and len(groups[t]) == max(counts)]
            if not over or not under:
                break
            src = max(over, key=lambda t: len(groups[t]))
            dst = min(under, key=lambda t: len(groups[t]))
            if src == dst or not groups[src]:
                break
            dst_members = groups[dst]
            movable = [
                m for m in groups[src]
                if not bool(getattr(m, "fixed_team_assignment", False))
                and not bool(getattr(m, "fixed_route_endpoint", False))
            ]
            if not movable:
                break
            if dst_members:
                dst_centroid = (
                    sum((TeamRouteOptimizer._xy(m) or (0, 0))[0] for m in dst_members) / len(dst_members),
                    sum((TeamRouteOptimizer._xy(m) or (0, 0))[1] for m in dst_members) / len(dst_members),
                )
                candidate = min(movable, key=lambda m: TeamRouteOptimizer._distance_xy(TeamRouteOptimizer._xy(m) or (0, 0), dst_centroid))
            else:
                candidate = movable[-1]
            groups[src].remove(candidate)
            groups[dst].append(candidate)
            candidate.team = dst

        for team in allowed:
            members = [m for m in active if m.team == team]
            ordered = TeamRouteOptimizer._nearest_sequence_for_team(members)
            if not ordered:
                continue
            TeamRouteOptimizer._apply_route_roles(ordered)
        return markers


    @staticmethod
    def assign_unbalanced_clustered(markers: List[MapMarker], team_count: int = 1) -> List[MapMarker]:
        """지점수 균등 제약 없이 공간적으로 가까운 지점을 같은 팀에 배정한다.

        팀별 지점 수를 맞추지 않는다. TMAP 도로비용으로 후보 편성을 비교하기 위한
        공간 후보안이며, 실제 최종 선택은 RouteService의 API 평가 단계에서 수행한다.
        """
        team_count = TeamRouteOptimizer.clamp_team_count(team_count)
        if TeamRouteOptimizer.fixed_assignment_conflicts(markers, team_count):
            return markers
        active = TeamRouteOptimizer._active(markers)
        valid = [m for m in active if TeamRouteOptimizer._xy(m)]
        invalid = [m for m in active if not TeamRouteOptimizer._xy(m)]
        teams = TeamRouteOptimizer.team_names(team_count)
        if not active:
            return markers
        fixed = [
            m for m in active
            if bool(getattr(m, "fixed_team_assignment", False))
            or bool(getattr(m, "fixed_route_endpoint", False))
        ]
        assignable_valid = [
            m for m in valid
            if not bool(getattr(m, "fixed_team_assignment", False))
            and not bool(getattr(m, "fixed_route_endpoint", False))
        ]
        assignable_invalid = [
            m for m in invalid
            if not bool(getattr(m, "fixed_team_assignment", False))
            and not bool(getattr(m, "fixed_route_endpoint", False))
        ]
        if team_count == 1 or not valid:
            for idx, marker in enumerate([
                m for m in active
                if not bool(getattr(m, "fixed_team_assignment", False))
                and not bool(getattr(m, "fixed_route_endpoint", False))
            ]):
                marker.team = teams[idx % len(teams)]
            return markers
        if not assignable_valid and not assignable_invalid:
            return markers
        if not assignable_valid:
            for idx, marker in enumerate(assignable_invalid):
                marker.team = teams[idx % len(teams)]
            return markers

        seeds = TeamRouteOptimizer._seed_markers(assignable_valid, team_count)
        centroids: Dict[str, tuple[float, float]] = {}
        for idx, team in enumerate(teams):
            anchors = [m for m in fixed if m.team == team and TeamRouteOptimizer._xy(m)]
            if anchors:
                centroids[team] = (
                    sum(TeamRouteOptimizer._xy(m)[0] for m in anchors) / len(anchors),
                    sum(TeamRouteOptimizer._xy(m)[1] for m in anchors) / len(anchors),
                )
            else:
                seed = seeds[idx] if idx < len(seeds) else assignable_valid[idx % len(assignable_valid)]
                centroids[team] = TeamRouteOptimizer._xy(seed) or (0.0, 0.0)

        for _ in range(12):
            groups: Dict[str, List[MapMarker]] = {
                team: [m for m in fixed if m.team == team and TeamRouteOptimizer._xy(m)]
                for team in teams
            }
            for marker in assignable_valid:
                xy = TeamRouteOptimizer._xy(marker) or (0.0, 0.0)
                team = min(teams, key=lambda t: TeamRouteOptimizer._distance_xy(xy, centroids[t]))
                marker.team = team
                groups[team].append(marker)
            changed = False
            for team, members in groups.items():
                if not members:
                    continue
                xs = [(TeamRouteOptimizer._xy(m) or (0.0, 0.0))[0] for m in members]
                ys = [(TeamRouteOptimizer._xy(m) or (0.0, 0.0))[1] for m in members]
                new_center = (sum(xs) / len(xs), sum(ys) / len(ys))
                if TeamRouteOptimizer._distance_xy(new_center, centroids[team]) > 0.1:
                    changed = True
                centroids[team] = new_center
            if not changed:
                break

        for idx, marker in enumerate(assignable_invalid):
            marker.team = teams[idx % len(teams)]
        return markers

    @staticmethod
    def assign_angular_gap_clusters(markers: List[MapMarker], team_count: int = 1) -> List[MapMarker]:
        """중심점 기준 각도순으로 정렬한 뒤 큰 공간 간격에서 팀을 나눈 후보안.

        팀별 지점 수를 강제로 같게 만들지 않으므로 지리적으로 분리된 군집이 있으면
        자연스럽게 서로 다른 팀으로 분리된다.
        """
        team_count = TeamRouteOptimizer.clamp_team_count(team_count)
        if TeamRouteOptimizer.fixed_assignment_conflicts(markers, team_count):
            return markers
        active = TeamRouteOptimizer._active(markers)
        valid = [
            m for m in active if TeamRouteOptimizer._xy(m)
            and not bool(getattr(m, "fixed_team_assignment", False))
            and not bool(getattr(m, "fixed_route_endpoint", False))
        ]
        invalid = [
            m for m in active if not TeamRouteOptimizer._xy(m)
            and not bool(getattr(m, "fixed_team_assignment", False))
            and not bool(getattr(m, "fixed_route_endpoint", False))
        ]
        teams = TeamRouteOptimizer.team_names(team_count)
        if not active:
            return markers
        movable_active = [
            m for m in active
            if not bool(getattr(m, "fixed_team_assignment", False))
            and not bool(getattr(m, "fixed_route_endpoint", False))
        ]
        if team_count == 1 or len(valid) <= 1:
            for marker in movable_active:
                marker.team = teams[0]
            return markers

        cx = sum((TeamRouteOptimizer._xy(m) or (0.0, 0.0))[0] for m in valid) / len(valid)
        cy = sum((TeamRouteOptimizer._xy(m) or (0.0, 0.0))[1] for m in valid) / len(valid)
        ordered = sorted(valid, key=lambda m: math.atan2((TeamRouteOptimizer._xy(m) or (0.0, 0.0))[1] - cy, (TeamRouteOptimizer._xy(m) or (0.0, 0.0))[0] - cx))
        n = len(ordered)
        if team_count >= n:
            for idx, marker in enumerate(ordered):
                marker.team = teams[idx]
            return markers

        # 원형 순서에서 인접 지점 사이의 실제 거리와 각도 차이를 함께 고려한다.
        gaps: list[tuple[float, int]] = []
        for idx, current in enumerate(ordered):
            nxt = ordered[(idx + 1) % n]
            a1 = math.atan2((TeamRouteOptimizer._xy(current) or (0.0, 0.0))[1] - cy, (TeamRouteOptimizer._xy(current) or (0.0, 0.0))[0] - cx)
            a2 = math.atan2((TeamRouteOptimizer._xy(nxt) or (0.0, 0.0))[1] - cy, (TeamRouteOptimizer._xy(nxt) or (0.0, 0.0))[0] - cx)
            angle_gap = (a2 - a1) % (2.0 * math.pi)
            distance_gap = TeamRouteOptimizer._distance(current, nxt)
            gaps.append((distance_gap * (1.0 + angle_gap), idx))
        cut_after = {idx for _score, idx in sorted(gaps, reverse=True)[: team_count]}
        # 가장 큰 간격 직후부터 시작하면 첫/마지막 그룹이 합쳐지는 문제를 피할 수 있다.
        start_after = max(gaps, key=lambda item: item[0])[1]
        rotated = ordered[start_after + 1 :] + ordered[: start_after + 1]
        groups: list[list[MapMarker]] = [[]]
        original_index = {id(marker): idx for idx, marker in enumerate(ordered)}
        for marker in rotated:
            groups[-1].append(marker)
            idx = original_index[id(marker)]
            if idx in cut_after and len(groups) < team_count:
                groups.append([])
        groups = [g for g in groups if g]
        while len(groups) < team_count:
            largest = max(range(len(groups)), key=lambda i: len(groups[i]))
            group = groups.pop(largest)
            split = max(1, len(group) // 2)
            groups.insert(largest, group[:split])
            groups.insert(largest + 1, group[split:])
        for team, group in zip(teams, groups[:team_count]):
            for marker in group:
                marker.team = team
        for idx, marker in enumerate(invalid):
            marker.team = teams[idx % len(teams)]
        return markers

    @staticmethod
    def apply_roles_for_existing_teams(markers: List[MapMarker], teams: Sequence[str] | None = None) -> List[MapMarker]:
        """현재 팀 편성을 유지하면서 팀별 시점·경유지·종점을 다시 지정한다."""
        if TeamRouteOptimizer.fixed_endpoint_conflicts(markers):
            return markers
        allowed = list(teams or sorted({m.team for m in TeamRouteOptimizer._active(markers) if m.team}))
        for team in allowed:
            members = [m for m in TeamRouteOptimizer._active(markers) if m.team == team]
            ordered = TeamRouteOptimizer._nearest_sequence_for_team(members)
            if not ordered:
                continue
            TeamRouteOptimizer._apply_route_roles(ordered)
        return markers

    @staticmethod
    def sequence_candidates_for_team(markers: Iterable[MapMarker], team: str, max_candidates: int = 4) -> list[list[MapMarker]]:
        """TMAP API로 비교할 팀별 방문순서 후보를 생성한다.

        후보 자체는 좌표 휴리스틱으로 제한 생성하고, 최종 후보 선택은 TMAP 응답의
        이동시간/이동거리로 수행한다. 모든 순열을 호출하지 않아 API 호출량을 억제한다.
        """
        members = [m for m in markers if m.visible and m.role != "제외" and m.team == team and TeamRouteOptimizer._xy(m)]
        if len(members) < 2:
            return [members] if members else []

        candidates: list[list[MapMarker]] = []
        start, waypoints, end = TeamRouteOptimizer.ordered_markers_for_team(members, team)
        if start and end:
            ordered_wp = TeamRouteOptimizer.optimize_waypoint_order(start, list(waypoints), end)
            candidates.append([start] + ordered_wp + [end])

        nearest = TeamRouteOptimizer._nearest_sequence_for_team(members)
        if nearest:
            candidates.append(nearest)
            candidates.append(list(reversed(nearest)))

        # 최장축의 양 끝점을 시점/종점 후보로 두고 그 사이를 최근접으로 방문한다.
        far_a, far_b = members[0], members[-1]
        far_dist = -1.0
        for i, a in enumerate(members):
            for b in members[i + 1 :]:
                d = TeamRouteOptimizer._distance(a, b)
                if d > far_dist:
                    far_dist, far_a, far_b = d, a, b
        remaining = [m for m in members if m is not far_a and m is not far_b]
        seq = [far_a]
        current = far_a
        while remaining:
            nxt = min(remaining, key=lambda m: TeamRouteOptimizer._distance(current, m) + 0.12 * TeamRouteOptimizer._distance(m, far_b))
            seq.append(nxt)
            remaining.remove(nxt)
            current = nxt
        seq.append(far_b)
        candidates.append(seq)
        candidates.append(list(reversed(seq)))

        unique: list[list[MapMarker]] = []
        seen: set[tuple[str, ...]] = set()
        for candidate in candidates:
            if len(candidate) > 2 and any(bool(getattr(marker, "route_priority", False)) for marker in candidate[1:-1]):
                candidate = [candidate[0], *TeamRouteOptimizer.optimize_waypoint_order(
                    candidate[0], candidate[1:-1], candidate[-1],
                ), candidate[-1]]
            key = tuple(str(m.point_id) for m in candidate)
            if len(key) < 2 or key in seen:
                continue
            seen.add(key)
            unique.append(candidate)
            if len(unique) >= max(1, int(max_candidates)):
                break
        return unique

    @staticmethod
    def ordered_markers_for_team(markers: Iterable[MapMarker], team: str) -> tuple[MapMarker | None, List[MapMarker], MapMarker | None]:
        selected = [m for m in markers if m.visible and m.team == team and m.role != "제외"]
        start = next((m for m in selected if m.role == "시점"), None)
        end = next((m for m in selected if m.role == "종점"), None)
        waypoints = [m for m in selected if m.role == "경유지"]
        waypoints.sort(key=lambda m: (
            not bool(getattr(m, "route_priority", False)),
            int(getattr(m, "waypoint_order", 0) or 0) <= 0,
            int(getattr(m, "waypoint_order", 0) or 0), str(m.point_id),
        ))
        return start, waypoints, end

    @staticmethod
    def optimize_waypoint_order(start: MapMarker | None, waypoints: List[MapMarker], end: MapMarker | None) -> List[MapMarker]:
        """경유지 방문 순서를 근사 최적화한다.

        시작점과 종점은 유지하고, 경유지에 대해서만 nearest-neighbor 초기해와
        2-opt 개선을 적용한다. TMAP 도로망 호출 전의 사전 정렬 단계이다.
        """
        if any(bool(getattr(marker, "route_priority", False)) for marker in waypoints):
            priority = [marker for marker in waypoints if bool(getattr(marker, "route_priority", False))]
            regular = [marker for marker in waypoints if not bool(getattr(marker, "route_priority", False))]
            priority_order = TeamRouteOptimizer._optimize_waypoint_subset(start, priority, end)
            regular_start = priority_order[-1] if priority_order else start
            return priority_order + TeamRouteOptimizer._optimize_waypoint_subset(regular_start, regular, end)
        return TeamRouteOptimizer._optimize_waypoint_subset(start, waypoints, end)

    @staticmethod
    def _optimize_waypoint_subset(start: MapMarker | None, waypoints: List[MapMarker], end: MapMarker | None) -> List[MapMarker]:
        """Optimize one order-preserving priority band with nearest-neighbor + 2-opt."""
        if len(waypoints) <= 1 or not start or not end:
            return list(waypoints)
        remaining = [m for m in waypoints if TeamRouteOptimizer._xy(m)]
        invalid = [m for m in waypoints if not TeamRouteOptimizer._xy(m)]
        if not remaining:
            return list(waypoints)

        ordered: List[MapMarker] = []
        current = start
        while remaining:
            # 가까운 지점을 우선하되, 종점과 너무 멀어지는 후보에는 약한 패널티를 준다.
            nxt = min(remaining, key=lambda m: TeamRouteOptimizer._distance(current, m) + 0.15 * TeamRouteOptimizer._distance(m, end))
            ordered.append(nxt)
            remaining.remove(nxt)
            current = nxt

        best = ordered[:]
        best_dist = TeamRouteOptimizer.sequence_distance(start, best, end)
        improved = True
        while improved and len(best) >= 3:
            improved = False
            for i in range(len(best) - 1):
                for j in range(i + 2, len(best) + 1):
                    candidate = best[:i] + list(reversed(best[i:j])) + best[j:]
                    dist = TeamRouteOptimizer.sequence_distance(start, candidate, end)
                    if dist + 0.01 < best_dist:
                        best = candidate
                        best_dist = dist
                        improved = True
        return best + invalid

    @staticmethod
    def sequence_distance(start: MapMarker | None, waypoints: Sequence[MapMarker], end: MapMarker | None) -> float:
        sequence: List[MapMarker] = []
        if start:
            sequence.append(start)
        sequence.extend(waypoints)
        if end:
            sequence.append(end)
        total = 0.0
        for a, b in zip(sequence, sequence[1:]):
            total += TeamRouteOptimizer._distance(a, b)
        return total
