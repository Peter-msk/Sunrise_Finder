# -*- coding: utf-8 -*-
"""Sunrise Finder 기능 노출 정책.

실제 업무 우선순위에 포함되지 않은 기능은 UI·보고서·프로젝트 산출물에서
완전히 숨기고, 후속 구현을 위한 인터페이스만 별도 브랜치에서 관리한다.
"""

GOV24_LEDGER_ENABLED = False
KAKAO_MAP_LEGACY_FALLBACK_ENABLED = False
VWORLD_SPATIAL_REVIEW_ENABLED = True
VWORLD_VECTOR_ANALYSIS_ENABLED = True

__all__ = [
    "GOV24_LEDGER_ENABLED",
    "KAKAO_MAP_LEGACY_FALLBACK_ENABLED",
    "VWORLD_SPATIAL_REVIEW_ENABLED",
    "VWORLD_VECTOR_ANALYSIS_ENABLED",
]
