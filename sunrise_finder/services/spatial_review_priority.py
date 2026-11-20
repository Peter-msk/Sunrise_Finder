# -*- coding: utf-8 -*-
"""Transparent EIA review ordering; never makes a legal or final finding."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class SpatialReviewPriority:
    rank: int
    label: str
    review_status: str
    rationale: str


class SpatialReviewPriorityService:
    """Order spatial findings for human review using the existing relation text.

    The rule is deliberately descriptive: direct boundary relations come first,
    buffer relations second, and any unrecognized/other relation remains a
    reference item. Every row still requires a user's final review.
    """

    DIRECT_RELATIONS = frozenset({
        "사업구간 직접 교차",
        "사업구간 내부 교차",
        "사업구간 내부 포함",
    })
    BUFFER_RELATIONS = frozenset({
        "사업구간 외부 버퍼 포함",
        "사업구간 외부 버퍼 교차",
        "버퍼 내부 포함",
        "버퍼 경계 교차",
    })

    @staticmethod
    def assess(result: Any) -> SpatialReviewPriority:
        relation = " ".join(str(getattr(result, "relation", "") or "").split())
        if relation in SpatialReviewPriorityService.DIRECT_RELATIONS:
            return SpatialReviewPriority(
                1, "1순위 · 직접 관계", "사용자 확인 필요",
                "사업구간과 직접 관계가 표시되어 먼저 확인하도록 정렬했습니다.",
            )
        if relation in SpatialReviewPriorityService.BUFFER_RELATIONS:
            return SpatialReviewPriority(
                2, "2순위 · 영향권 관계", "사용자 확인 필요",
                "사업구간 외부 버퍼 또는 버퍼 교차 관계로 표시되어 검토 대상으로 분류했습니다.",
            )
        return SpatialReviewPriority(
            3, "3순위 · 참고", "사용자 확인 필요",
            "직접 관계 또는 버퍼 관계로 분류되지 않아 참고 항목으로 둡니다.",
        )


__all__ = ["SpatialReviewPriority", "SpatialReviewPriorityService"]
