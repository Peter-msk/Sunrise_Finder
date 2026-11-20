# -*- coding: utf-8 -*-
"""지도 마커 생성 서비스."""
from __future__ import annotations

from typing import Iterable, List

from ..models import MapMarker, SearchResult, SurveyPoint


class MapMarkerService:
    @staticmethod
    def points_from_results(results: Iterable[SearchResult]) -> List[SurveyPoint]:
        points: List[SurveyPoint] = []
        for result in results:
            if result.x and result.y:
                points.append(SurveyPoint.from_search_result(result))
        return points

    @staticmethod
    def markers_from_points(points: Iterable[SurveyPoint]) -> List[MapMarker]:
        return [MapMarker.from_point(point) for point in points if point.x and point.y]
