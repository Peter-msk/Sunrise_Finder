# -*- coding: utf-8 -*-
"""외부 API 실통신 진단 파사드.

공급자별 구현은 :mod:`sunrise_finder.services.api_diagnostics`로 분리하고,
기존 import 경로와 공개 클래스명은 유지한다.
"""
from __future__ import annotations

from typing import Callable, Optional

from ..integrations.api_registry import BUILDING_HUB_OPERATIONS
from ..security.sanitizer import safe_exception_message
from .api_diagnostics import (
    ApiCommunicationReport, ApiCommunicationResult, ApiDiagnosticsBase,
    BuildingDiagnosticsMixin, LocationDiagnosticsMixin, RouteDiagnosticsMixin,
)


class ApiCommunicationService(
    LocationDiagnosticsMixin,
    RouteDiagnosticsMixin,
    BuildingDiagnosticsMixin,
    ApiDiagnosticsBase,
):
    """등록된 키로 주소·지도·경로·건축HUB 실응답을 짧게 검증한다."""

    DEFAULT_ADDRESS = "서울특별시 송파구 올림픽로 300"
    DEFAULT_POI = "서울시청"

    def run_all(
        self,
        *,
        sample_address: str = DEFAULT_ADDRESS,
        sample_poi: str = DEFAULT_POI,
        progress_callback: Optional[Callable[[int, int, str], None]] = None,
        cancelled_callback: Optional[Callable[[], bool]] = None,
        deep_hub: bool = False,
        configured_only: bool = False,
    ) -> ApiCommunicationReport:
        started = self._now_iso()
        checks: list[tuple[str, Callable[[], ApiCommunicationResult], tuple[str, ...]]] = [
            ("VWorld 주소→좌표", lambda: self.check_vworld(sample_address), ("VWORLD_API_KEY",)),
            ("VWorld WMTS 일반지도", self.check_vworld_wmts, ("VWORLD_API_KEY",)),
            ("VWorld WMS 보호지구", self.check_vworld_wms, ("VWORLD_API_KEY",)),
            ("VWorld WFS 보호지구", self.check_vworld_wfs, ("VWORLD_API_KEY",)),
            ("JUSO 도로명주소", lambda: self.check_juso(sample_address), ("JUSO_API_KEY",)),
            ("Kakao REST 장소검색", lambda: self.check_kakao_rest(sample_poi), ("KAKAO_REST_API_KEY",)),
            ("Kakao JavaScript 지도 SDK", self.check_kakao_js, ("KAKAO_JS_KEY",)),
            ("카카오모빌리티 자동차경로", self.check_kakao_route, ("KAKAO_REST_API_KEY",)),
            ("TMAP POI", lambda: self.check_tmap_poi(sample_poi), ("TMAP_APP_KEY",)),
            ("TMAP 자동차경로", self.check_tmap_route, ("TMAP_APP_KEY",)),
        ]
        if deep_hub:
            for spec in BUILDING_HUB_OPERATIONS:
                checks.append((
                    f"건축HUB {spec.label}",
                    lambda key=spec.key: self.check_building_hub_operation(key),
                    ("PUBLIC_DATA_API_KEY",),
                ))
        else:
            checks.append(("건축HUB 표제부 승인 단독진단", self.check_building_hub_direct, ("PUBLIC_DATA_API_KEY",)))
        checks.append((
            "건축HUB 실제주소 연계", lambda: self.check_building_hub(sample_address),
            ("PUBLIC_DATA_API_KEY", "JUSO_API_KEY"),
        ))

        if configured_only:
            checks = [
                row for row in checks
                if all(self.keys.get(key_name, "") for key_name in row[2])
            ]

        results: list[ApiCommunicationResult] = []
        total = len(checks)
        for index, (label, check, _required_keys) in enumerate(checks, start=1):
            if cancelled_callback and cancelled_callback():
                results.append(ApiCommunicationResult(
                    "진단", label, False, "CANCELLED", detail="사용자가 진단을 중지했습니다."
                ))
                break
            if progress_callback:
                progress_callback(index - 1, total, label)
            try:
                results.append(check())
            except Exception as exc:
                results.append(ApiCommunicationResult(
                    "진단", label, False, "UNEXPECTED_ERROR", detail=safe_exception_message(exc)
                ))
            if progress_callback:
                progress_callback(index, total, label)

        return ApiCommunicationReport(
            started_at=started,
            finished_at=self._now_iso(),
            sample_address=sample_address,
            sample_poi=sample_poi,
            results=results,
            network_available=any(item.http_status > 0 for item in results),
        )


__all__ = ["ApiCommunicationResult", "ApiCommunicationReport", "ApiCommunicationService"]
