# -*- coding: utf-8 -*-
"""30년 이상 구주소 추적 서비스."""
from __future__ import annotations

import csv
import re
from pathlib import Path
from typing import Any, Dict, List, Tuple

try:
    from openpyxl import load_workbook
except Exception:  # pragma: no cover
    load_workbook = None

from ..utils.paths import candidate_dirs
from ..utils.text import build_search_key, extract_structural_tokens, normalize_address_text, normalize_space

def compact_header(value: str) -> str:
    return re.sub(r"[^0-9A-Za-z가-힣]", "", str(value or "")).lower()


def read_text_safely(path: Path) -> str:
    """보조자료 TXT 파일을 여러 국내 인코딩 후보로 안전하게 읽는다."""
    for enc in ("utf-8-sig", "utf-8", "cp949", "euc-kr"):
        try:
            return path.read_text(encoding=enc)
        except Exception:
            continue
    return ""


class HistoricalAddressResolver:
    """30년 이상 구주소 추적용 보조 해석기.

    이 클래스는 특정 구주소를 하드코딩하지 않는다. 사용자가 EXE/PY와 같은 폴더에 둔
    행정구역 변경이력 또는 법정동코드 자료를 읽어 후보와 검토 근거를 생성한다.
    좌표를 자동 확정할 수 없으면 수동검토 사유를 남기는 것이 목적이다.
    """

    ADMIN_HISTORY_FILE_NAMES = [
        "행정구역변경이력.csv",
        "행정구역_변경이력.csv",
        "행정구역변경이력.xlsx",
        "법정동변경이력.csv",
        "법정동_변경이력.csv",
        "admin_history.csv",
        "admin_history.xlsx",
        "legal_dong_history.csv",
        "legal_dong_history.xlsx",
    ]

    LEGAL_DONG_FILE_NAMES = [
        "법정동코드 전체자료.txt",
        "법정동코드_전체자료.txt",
        "법정동코드.csv",
        "법정동코드.xlsx",
        "legal_dong_code.csv",
        "legal_dong_code.xlsx",
        "bjd_code.csv",
        "bjd_code.xlsx",
    ]

    OLD_KEYS = ["변경전주소", "변경전", "old_full_name", "oldname", "old_address", "이전주소"]
    NEW_KEYS = ["변경후주소", "변경후", "new_full_name", "newname", "new_address", "현행주소"]
    DATE_KEYS = ["변경일", "change_date", "date", "시행일"]
    TYPE_KEYS = ["변경유형", "change_type", "type", "사유"]
    SOURCE_KEYS = ["출처", "source", "근거", "자료출처"]
    CONF_KEYS = ["신뢰도", "confidence", "확정여부"]

    CODE_KEYS = ["법정동코드", "지역코드", "code", "bjd_code"]
    NAME_KEYS = ["법정동명", "법정동", "주소", "name", "full_name"]
    ABOLISH_KEYS = ["폐지구분", "폐지여부", "exist", "abolished"]
    CREATED_KEYS = ["생성일", "created", "create_date"]
    CLOSED_KEYS = ["폐지일", "closed", "abolish_date"]
    UPDATED_KEYS = ["최종작업일", "updated", "update_date"]

    def __init__(self) -> None:
        self.admin_records = self._load_admin_history_records()
        self.legal_records = self._load_legal_dong_records()

    def _find_existing_files(self, names: List[str]) -> List[Path]:
        found: List[Path] = []
        for folder in candidate_dirs():
            for name in names:
                path = folder / name
                if path.exists() and path.is_file() and path not in found:
                    found.append(path)
        return found

    def _pick(self, row: Dict[str, Any], keys: List[str]) -> str:
        normalized = {compact_header(k): v for k, v in row.items()}
        for key in keys:
            v = normalized.get(compact_header(key))
            if v not in (None, ""):
                return normalize_space(str(v))
        return ""

    def _read_table_file(self, path: Path) -> List[Dict[str, Any]]:
        rows: List[Dict[str, Any]] = []
        suffix = path.suffix.lower()
        try:
            if suffix in {".xlsx", ".xlsm"}:
                if load_workbook is None:
                    return []
                wb = load_workbook(path, data_only=True)
                ws = wb.active
                headers = [normalize_space(str(c.value or "")) for c in ws[1]]
                for values in ws.iter_rows(min_row=2, values_only=True):
                    if not any(v not in (None, "") for v in values):
                        continue
                    rows.append({headers[i]: values[i] if i < len(values) else "" for i in range(len(headers))})
                return rows

            if suffix == ".csv":
                for enc in ("utf-8-sig", "utf-8", "cp949", "euc-kr"):
                    try:
                        with path.open("r", encoding=enc, newline="") as f:
                            sample = f.read(4096)
                            f.seek(0)
                            dialect = csv.Sniffer().sniff(sample) if sample.strip() else csv.excel
                            reader = csv.DictReader(f, dialect=dialect)
                            rows = [dict(r) for r in reader]
                        return rows
                    except Exception:
                        continue
                return []

            # TXT: 탭 또는 콤마 구분 헤더형 파일 우선 지원
            text = read_text_safely(path)
            lines = [ln for ln in text.splitlines() if ln.strip()]
            if not lines:
                return []
            delimiter = "\t" if "\t" in lines[0] else ","
            headers = [normalize_space(x) for x in lines[0].split(delimiter)]
            for line in lines[1:]:
                values = [normalize_space(x) for x in line.split(delimiter)]
                if not any(values):
                    continue
                rows.append({headers[i]: values[i] if i < len(values) else "" for i in range(len(headers))})
        except Exception:
            return []
        return rows

    def _load_admin_history_records(self) -> List[Dict[str, str]]:
        records: List[Dict[str, str]] = []
        for path in self._find_existing_files(self.ADMIN_HISTORY_FILE_NAMES):
            for row in self._read_table_file(path):
                old_name = self._pick(row, self.OLD_KEYS)
                new_name = self._pick(row, self.NEW_KEYS)
                if not old_name or not new_name:
                    continue
                records.append({
                    "old": old_name,
                    "new": new_name,
                    "date": self._pick(row, self.DATE_KEYS),
                    "type": self._pick(row, self.TYPE_KEYS),
                    "source": self._pick(row, self.SOURCE_KEYS) or path.name,
                    "confidence": self._pick(row, self.CONF_KEYS) or "보조자료",
                    "file": path.name,
                })
        return records

    def _load_legal_dong_records(self) -> List[Dict[str, str]]:
        records: List[Dict[str, str]] = []
        for path in self._find_existing_files(self.LEGAL_DONG_FILE_NAMES):
            for row in self._read_table_file(path):
                name = self._pick(row, self.NAME_KEYS)
                if not name:
                    continue
                records.append({
                    "code": self._pick(row, self.CODE_KEYS),
                    "name": name,
                    "abolished": self._pick(row, self.ABOLISH_KEYS),
                    "created": self._pick(row, self.CREATED_KEYS),
                    "closed": self._pick(row, self.CLOSED_KEYS),
                    "updated": self._pick(row, self.UPDATED_KEYS),
                    "file": path.name,
                })
        return records

    def keyword_variants(self, address: str) -> List[str]:
        tokens = extract_structural_tokens(address)
        variants: List[str] = []
        lot = ""
        if tokens.get("bun"):
            lot = tokens["bun"] + (("-" + tokens["ji"]) if tokens.get("ji") and tokens["ji"] != "0" else "")
        parts = [tokens.get("sigungu", ""), tokens.get("emd", ""), tokens.get("li", ""), lot]
        candidates = [
            normalize_address_text(address),
            normalize_space(" ".join(x for x in parts if x)),
            normalize_space(" ".join(x for x in [tokens.get("emd", ""), tokens.get("li", ""), lot] if x)),
            normalize_space(" ".join(x for x in [tokens.get("li", ""), lot] if x)),
        ]
        seen = set()
        for c in candidates:
            k = build_search_key(c)
            if c and len(c) >= 4 and k not in seen:
                seen.add(k)
                variants.append(c)
        return variants

    def analyze(self, address: str, row_id: int) -> Tuple[List[str], List[List[Any]], List[List[Any]], List[List[Any]], Dict[str, str]]:
        normalized = normalize_address_text(address)
        tokens = extract_structural_tokens(normalized)
        token_summary = ", ".join(f"{k}={v}" for k, v in tokens.items() if v) or "분해불가"
        generated_candidates: List[str] = []
        trace_rows: List[List[Any]] = []
        legal_rows: List[List[Any]] = []
        parcel_rows: List[List[Any]] = []
        evidence_sources: List[str] = []
        admin_history_summaries: List[str] = []
        abolished_mark = "확인안됨"

        # 행정구역 변경이력 기반 후보 생성
        for rec in self.admin_records:
            old_name = rec.get("old", "")
            new_name = rec.get("new", "")
            if not old_name or not new_name:
                continue
            candidate = ""
            match_memo = ""
            if old_name in normalized:
                candidate = normalize_space(normalized.replace(old_name, new_name))
                match_memo = "변경전주소 문자열 포함"
            else:
                old_tokens = extract_structural_tokens(old_name)
                # 읍면동+리 단위가 일치하는 보조 매칭. 최종 확정은 금지하고 후보만 생성한다.
                if tokens.get("emd") and tokens.get("li") and old_tokens.get("emd") == tokens.get("emd") and old_tokens.get("li") == tokens.get("li"):
                    lot = tokens.get("bun", "") + (("-" + tokens.get("ji", "")) if tokens.get("ji") and tokens.get("ji") != "0" else "")
                    candidate = normalize_space(" ".join(x for x in [new_name, lot] if x))
                    match_memo = "읍면동+리 구조 일치"
            if candidate:
                if candidate not in generated_candidates:
                    generated_candidates.append(candidate)
                evidence = rec.get("source") or rec.get("file") or "행정구역 변경이력"
                evidence_sources.append(evidence)
                summary = f"{old_name} → {new_name}"
                admin_history_summaries.append(summary)
                trace_rows.append([
                    row_id,
                    address,
                    "행정구역변경이력 후보생성",
                    token_summary,
                    candidate,
                    evidence,
                    rec.get("date", ""),
                    rec.get("type", ""),
                    rec.get("confidence", ""),
                    "후보검증필요",
                    "지번 이력은 별도 확인 필요",
                    match_memo,
                ])

        # 법정동코드 전체자료에서 폐지/현존 단서 조회
        for rec in self.legal_records:
            name = rec.get("name", "")
            if not name:
                continue
            matched = False
            reason = ""
            if name and name in normalized:
                matched = True
                reason = "법정동명 전체 포함"
            else:
                rec_tokens = extract_structural_tokens(name)
                if tokens.get("emd") and tokens.get("li") and rec_tokens.get("emd") == tokens.get("emd") and rec_tokens.get("li") == tokens.get("li"):
                    matched = True
                    reason = "읍면동+리 일치"
            if not matched:
                continue
            abolish_text = rec.get("abolished", "")
            if abolish_text and any(x in abolish_text for x in ["1", "폐지", "Y", "y", "true", "True"]):
                abolished_mark = "폐지법정동_가능성"
            elif abolish_text:
                abolished_mark = "현존/폐지값확인필요"
            evidence_sources.append(rec.get("file", "법정동코드"))
            legal_rows.append([
                row_id,
                address,
                rec.get("code", ""),
                name,
                abolish_text,
                rec.get("created", ""),
                rec.get("closed", ""),
                rec.get("updated", ""),
                reason,
                "법정동코드 자료는 현행주소 1:1 연결을 보장하지 않으므로 지번 이력 검토 필요",
            ])

        # 지번 이력 검토 대상 자동 표시
        if tokens.get("bun"):
            parcel_rows.append([
                row_id,
                address,
                normalized,
                "지번분할·합병·등록전환 검토",
                "토지대장, 폐쇄지적도, 연속지적도, 토지이동내역, 고시도면",
                "30년 이상 구주소는 행정구역명이 맞아도 지번이 분할·합병되었을 수 있음",
            ])

        if not trace_rows:
            trace_rows.append([
                row_id,
                address,
                "구주소추적 시작",
                token_summary,
                "",
                "사용자 입력 + 보조자료 탐색",
                "",
                "",
                "",
                "아니오",
                "행정구역 변경이력에서 직접 후보를 만들지 못함",
                "도로명주소 API 키워드 확장 및 법정동코드 자료 확인 필요",
            ])

        metadata = {
            "old_address_judgement": "30년이상구주소_추적모드",
            "admin_history": "; ".join(dict.fromkeys(admin_history_summaries))[:500],
            "abolished_legal_dong": abolished_mark,
            "current_candidate_count": str(len(generated_candidates)),
            "parcel_history_review_required": "예" if parcel_rows else "확인필요",
            "auto_confirmable": "후보검증후판단",
            "evidence_source": "; ".join(dict.fromkeys(evidence_sources))[:500],
            "manual_review_reason": "지번 분할·합병 및 폐지 법정동 연결 여부 확인 필요",
        }
        return generated_candidates, trace_rows, legal_rows, parcel_rows, metadata


