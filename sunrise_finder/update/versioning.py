# -*- coding: utf-8 -*-
"""버전 비교 유틸리티.

외부 패키지 의존을 줄이기 위해 단순 숫자 세그먼트 기반 비교를 사용한다.
예: v1.0.10 > 1.0.2
"""
from __future__ import annotations

import re


def normalize_version(value: str) -> tuple[int, ...]:
    text = str(value or "").strip().lower()
    text = text.lstrip("v")
    parts = re.findall(r"\d+", text)
    if not parts:
        return (0,)
    nums = [int(p) for p in parts[:4]]
    while len(nums) < 3:
        nums.append(0)
    return tuple(nums)


def is_newer_version(latest: str, current: str) -> bool:
    return normalize_version(latest) > normalize_version(current)
