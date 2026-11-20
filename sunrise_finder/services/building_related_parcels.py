# -*- coding: utf-8 -*-
"""도로명주소 검색 응답의 관련지번(relJibun) 확장 유틸리티."""
from __future__ import annotations

import re
from typing import Callable

from ..models import CandidateAddress

ParcelIdentity = tuple[str, str, str, str]


def parse_related_parcel_addresses(
    candidate: CandidateAddress,
    parcel_identity: Callable[[str], ParcelIdentity | None],
) -> list[str]:
    """JUSO ``relJibun``을 완전한 지번주소 목록으로 복원한다.

    같은 법정동의 뒤쪽 지번은 행정구역이 생략될 수 있고, 문자열 중간에
    다른 법정동이 나타날 수도 있으므로 현재 법정동 문맥을 유지한다.
    """
    raw = str(getattr(candidate, "rel_jibun", "") or "").strip()
    if not raw:
        return []
    raw = re.sub(r"\([^)]*\)", " ", raw).replace("　", " ")
    raw = re.sub(r"\s+", " ", raw).strip(" ,")
    if not raw:
        return []

    region_prefix = " ".join(
        value for value in (
            str(getattr(candidate, "si_nm", "") or "").strip(),
            str(getattr(candidate, "sgg_nm", "") or "").strip(),
        ) if value
    ).strip()
    primary = parcel_identity(candidate.jibun_addr)
    primary_match = re.search(
        r"([가-힣0-9·-]+(?:읍|면|동|리|가))\s+(?:산\s*)?\d",
        str(candidate.jibun_addr or ""),
    )
    current_dong = primary_match.group(1) if primary_match else ""
    if not region_prefix and primary_match:
        region_prefix = re.sub(
            r"\s+", " ", str(candidate.jibun_addr or "")[:primary_match.start()].strip()
        )

    addresses: list[str] = []
    seen: set[ParcelIdentity] = set()
    for part in re.split(r"\s*,\s*", raw):
        segment = re.sub(r"\s+", " ", part).strip()
        if not segment:
            continue
        match = re.search(
            r"(?:(?P<prefix>.*)\s+)?(?P<dong>[가-힣0-9·-]+(?:읍|면|동|리|가))\s+"
            r"(?P<lot>(?:산\s*)?\d+(?:\s*-\s*\d+)?)$",
            segment,
        )
        if match:
            current_dong = match.group("dong")
            supplied_prefix = re.sub(r"\s+", " ", str(match.group("prefix") or "")).strip()
            if supplied_prefix:
                region_prefix = supplied_prefix
            lot = match.group("lot")
        elif re.fullmatch(r"(?:산\s*)?\d+(?:\s*-\s*\d+)?", segment):
            lot = segment
        else:
            continue
        if not current_dong:
            continue
        lot = re.sub(r"\s*-\s*", "-", re.sub(r"산\s+", "산", lot)).strip()
        full = " ".join(value for value in (region_prefix, current_dong, lot) if value).strip()
        identity = parcel_identity(full)
        if identity is None or identity in seen or identity == primary:
            continue
        seen.add(identity)
        addresses.append(full)
    return addresses
