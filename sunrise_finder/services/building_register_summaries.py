# -*- coding: utf-8 -*-
"""건축HUB 업무별 사용자용 요약문 생성."""
from __future__ import annotations

from typing import Any, Callable, Dict, List, Sequence

Pick = Callable[..., str]


def summarize_housing_price(rows: Sequence[Dict[str, Any]], pick: Pick) -> str:
    parts: List[str] = []
    for row in rows[:10]:
        price = pick(row, "hsprc", "housePrice", "pblntfPc", "주택가격")
        base_date = pick(row, "stdDay", "기준일자")
        creation_date = pick(row, "crtnDay", "생성일자")
        building = pick(row, "bldNm", "건물명")
        if price:
            try:
                price = f"{int(float(str(price).replace(',', ''))):,}원"
            except Exception:
                price = str(price) if str(price).endswith("원") else f"{price}원"
        date_label = base_date or creation_date
        label = " / ".join(value for value in (building, price, date_label) if value)
        if label:
            parts.append(label)
    suffix = f" 외 {len(rows)-10}건" if len(rows) > 10 else ""
    return "; ".join(parts) + suffix


def summarize_sewage(rows: Sequence[Dict[str, Any]], pick: Pick) -> str:
    parts: List[str] = []
    for row in rows[:5]:
        kind = pick(
            row, "modeCdNm", "wclfModeCdNm", "wclfKindCdNm",
            "wclfCdNm", "오수정화시설형식", "오수정화시설종류",
        )
        persons = pick(row, "capaPsper", "wclfCap", "wclfCapa", "용량(인용)")
        volume = pick(row, "capaLube", "cap", "용량(루베)")
        etc = pick(row, "etcMode", "etcWclf", "기타오수정화시설")
        values = [kind]
        if persons:
            values.append(f"{persons}인")
        if volume:
            values.append(f"{volume}㎥")
        if etc:
            values.append(etc)
        label = " / ".join(value for value in values if value)
        if label:
            parts.append(label)
    suffix = f" 외 {len(rows)-5}건" if len(rows) > 5 else ""
    return "; ".join(parts) + suffix
