# -*- coding: utf-8 -*-
"""엑셀/CSV 입출력."""
from __future__ import annotations

import csv
from pathlib import Path
from typing import Any, Iterable, List, Tuple

try:
    from openpyxl import Workbook, load_workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
except Exception:  # pragma: no cover
    Workbook = None
    load_workbook = None
    Alignment = Font = PatternFill = None
    get_column_letter = None

from ..constants import (
    API_LOG_COLUMNS,
    CANDIDATE_COLUMNS,
    DEDUP_COLUMNS,
    HISTORICAL_TRACE_COLUMNS,
    LEGAL_DONG_COLUMNS,
    PARCEL_REVIEW_COLUMNS,
    PROVIDER_CANDIDATE_COLUMNS,
    RESULT_COLUMNS,
    USER_RESULT_COLUMNS,
    STATUS_FAIL_PREFIX,
)
from ..models import BatchState, SearchResult
from ..utils.text import normalize_space

def autosize_worksheet(ws) -> None:
    for col_idx, column_cells in enumerate(ws.columns, start=1):
        max_len = 0
        for cell in column_cells:
            try:
                max_len = max(max_len, len(str(cell.value or "")))
            except Exception:
                pass
        ws.column_dimensions[get_column_letter(col_idx)].width = min(max(max_len + 2, 10), 60)


def style_header(ws) -> None:
    fill = PatternFill("solid", fgColor="FFF2CC")
    font = Font(bold=True)
    for cell in ws[1]:
        cell.fill = fill
        cell.font = font
        cell.alignment = Alignment(horizontal="center", vertical="center")
    ws.freeze_panes = "A2"


def write_sheet(wb, title: str, headers: List[str], rows: Iterable[List[Any]]) -> None:
    ws = wb.create_sheet(title)
    ws.append(headers)
    for row in rows:
        ws.append(row)
    style_header(ws)
    autosize_worksheet(ws)


def save_batch_state_to_excel(path: Path, state: BatchState, only_failed: bool = False, only_candidates_issue: bool = False) -> None:
    if Workbook is None:
        raise RuntimeError("openpyxl 패키지가 없습니다. pip install openpyxl")
    wb = Workbook()
    default = wb.active
    wb.remove(default)

    results = state.results
    if only_failed:
        results = [r for r in results if str(r.status).startswith(STATUS_FAIL_PREFIX)]
    if only_candidates_issue:
        results = [r for r in results if "후보다수" in r.status or int(r.candidate_count or 0) > 1]

    write_sheet(wb, "검색결과", RESULT_COLUMNS, [r.to_row() for r in results])
    failed = [r.to_row() for r in state.results if str(r.status).startswith(STATUS_FAIL_PREFIX) or str(r.status).startswith("미처리")]
    write_sheet(wb, "실패목록", RESULT_COLUMNS, failed)
    write_sheet(wb, "후보주소목록", CANDIDATE_COLUMNS, [c.to_row() for c in state.candidates])
    write_sheet(wb, "다중API후보목록", PROVIDER_CANDIDATE_COLUMNS, [c.to_row() for c in state.provider_candidates])
    write_sheet(wb, "API응답로그", API_LOG_COLUMNS, [l.to_row() for l in state.api_logs])
    write_sheet(wb, "중복병합정보", DEDUP_COLUMNS, state.dedup_rows)
    write_sheet(wb, "구주소추적로그", HISTORICAL_TRACE_COLUMNS, state.historical_trace_rows)
    write_sheet(wb, "법정동이력후보", LEGAL_DONG_COLUMNS, state.legal_dong_rows)
    write_sheet(wb, "지번이력검토대상", PARCEL_REVIEW_COLUMNS, state.parcel_review_rows)
    wb.save(path)


def save_results_to_csv(path: Path, results: List[SearchResult]) -> None:
    """사용자용 CSV 저장.

    주소↔좌표 변환에 필요한 최소 컬럼만 저장한다. 내부 검색엔진/후보/검증 로그는
    엑셀 상세 저장 기능에서만 보존한다.
    """
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(USER_RESULT_COLUMNS)
        for result in results:
            writer.writerow(result.to_user_row())


def create_input_template(path: Path) -> None:
    """주소·경위도·TM 좌표를 명확히 구분한 CSV/엑셀 입력양식을 만든다.

    우선순위는 입력주소 → 경도/위도(WGS84) → TM(X)/TM(Y)이다. 한 행에는
    한 가지 입력방식만 채우는 것을 권장한다.
    """
    path = Path(path)
    headers = ["지점명", "입력주소", "경도(WGS84)", "위도(WGS84)", "TM(X)", "TM(Y)"]
    examples = [
        ["주소-1", "원주시 부론면 법천리 713-6", "", "", "", ""],
        ["경위도-1", "", 126.9780, 37.5665, "", ""],
        ["TM-1", "", "", "", 198144.298, 552792.396],
    ]
    if path.suffix.lower() == ".csv":
        with path.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(headers)
            writer.writerows(examples)
        return
    if Workbook is None:
        raise RuntimeError("openpyxl 패키지가 없습니다. pip install openpyxl")
    if path.suffix.lower() not in {".xlsx", ".xlsm"}:
        path = path.with_suffix(".xlsx")
    wb = Workbook()
    ws = wb.active
    ws.title = "입력양식"
    ws.append(headers)
    for row in examples:
        ws.append(row)
    style_header(ws)
    widths = {"A": 16, "B": 48, "C": 18, "D": 18, "E": 18, "F": 18}
    for col, width in widths.items():
        ws.column_dimensions[col].width = width
    ws.freeze_panes = "A2"
    wb.save(path)


def read_batch_input(path: Path) -> Tuple[List[Tuple[int, str, str]], List[str]]:
    """엑셀/CSV에서 지점명과 주소·경위도·TM 좌표를 추출한다.

    반환 rows는 ``(row_id, input_value, point_name)``이며, 좌표는 검색 엔진이
    자동 판독할 수 있도록 ``"X, Y"`` 문자열로 정규화한다.
    """
    rows: List[Tuple[int, str, str]] = []
    warnings: List[str] = []
    skipped = 0
    total_data_rows = 0

    def _first_existing(mapping: dict[str, int], names: list[str]) -> int | None:
        normalized = {str(k).replace(" ", "").lower(): v for k, v in mapping.items()}
        for name in names:
            key = name.replace(" ", "").lower()
            if key in normalized:
                return normalized[key]
        return None

    def _cell(row, idx):
        if idx is None or idx < 0 or idx >= len(row):
            return ""
        return row[idx]

    def _coordinate_value(address, lon, lat, tm_x, tm_y) -> str:
        value = normalize_space(str(address or ""))
        if value:
            return value
        if lon not in (None, "") and lat not in (None, ""):
            return f"{lon}, {lat}"
        if tm_x not in (None, "") and tm_y not in (None, ""):
            return f"{tm_x}, {tm_y}"
        return ""

    if path.suffix.lower() in {".xlsx", ".xlsm"}:
        if load_workbook is None:
            raise RuntimeError("openpyxl 패키지가 없습니다. pip install openpyxl")
        wb = load_workbook(path, data_only=True)
        ws = wb.active
        headers = [str(c.value or "").strip() for c in ws[1]]
        header_map = {h: idx for idx, h in enumerate(headers)}
        seq_idx = _first_existing(header_map, ["순번", "번호", "No", "NO"])
        name_idx = _first_existing(header_map, ["지점명", "지점", "마커명", "포인트명", "측정지점"])
        addr_idx = _first_existing(header_map, ["입력주소", "주소", "대상주소", "소재지", "지번주소", "도로명주소"])
        lon_idx = _first_existing(header_map, ["경도(WGS84)", "경도", "lon", "longitude", "WGS84경도"])
        lat_idx = _first_existing(header_map, ["위도(WGS84)", "위도", "lat", "latitude", "WGS84위도"])
        tm_x_idx = _first_existing(header_map, ["TM(X)", "TM_X", "TMX", "X좌표", "X"])
        tm_y_idx = _first_existing(header_map, ["TM(Y)", "TM_Y", "TMY", "Y좌표", "Y"])
        for ridx, row in enumerate(ws.iter_rows(min_row=2, values_only=True), start=1):
            if row is None or all(v in (None, "") for v in row):
                continue
            total_data_rows += 1
            seq = _cell(row, seq_idx) or ridx
            point_name = normalize_space(str(_cell(row, name_idx) or ""))
            value = _coordinate_value(
                _cell(row, addr_idx), _cell(row, lon_idx), _cell(row, lat_idx),
                _cell(row, tm_x_idx), _cell(row, tm_y_idx),
            )
            if value:
                try:
                    row_id = int(seq)
                except Exception:
                    row_id = ridx
                rows.append((row_id, value, point_name or f"지점 {row_id}"))
            else:
                skipped += 1
    else:
        raw = _read_text_with_encoding_fallback(path)
        reader = csv.DictReader(raw.splitlines())
        for idx, row in enumerate(reader, start=1):
            if not row or all((v or "").strip() == "" for v in row.values()):
                continue
            total_data_rows += 1
            lowered = {str(k).replace(" ", "").lower(): v for k, v in row.items()}

            def get_any(names: list[str]) -> str:
                for name in names:
                    key = name.replace(" ", "").lower()
                    if key in lowered:
                        return lowered.get(key) or ""
                return ""

            seq = get_any(["순번", "번호", "No", "NO"]) or idx
            point_name = normalize_space(get_any(["지점명", "지점", "마커명", "포인트명", "측정지점"]))
            value = _coordinate_value(
                get_any(["입력주소", "주소", "대상주소", "소재지", "지번주소", "도로명주소"]),
                get_any(["경도(WGS84)", "경도", "lon", "longitude", "WGS84경도"]),
                get_any(["위도(WGS84)", "위도", "lat", "latitude", "WGS84위도"]),
                get_any(["TM(X)", "TM_X", "TMX", "X좌표", "X"]),
                get_any(["TM(Y)", "TM_Y", "TMY", "Y좌표", "Y"]),
            )
            if value:
                try:
                    row_id = int(seq)
                except Exception:
                    row_id = idx
                rows.append((row_id, value, point_name or f"지점 {row_id}"))
            else:
                skipped += 1

    if skipped:
        warnings.append(f"주소/경위도/TM 좌표가 모두 비어 있어 {skipped}건을 건너뛰었습니다(전체 {total_data_rows}건 중).")

    ids = [r[0] for r in rows]
    if len(set(ids)) != len(ids):
        warnings.append("입력 파일의 '순번' 값에 중복이 있어 1부터 자동으로 다시 부여했습니다(원래 순서는 유지).")
        rows = [(i, value, point_name) for i, (_old_id, value, point_name) in enumerate(rows, start=1)]

    return rows, warnings

def _read_text_with_encoding_fallback(path: Path) -> str:
    """CSV 인코딩 자동 대응.

    한글 엑셀에서 'CSV(쉼표로 분리)'로 내보내면 기본 인코딩이 CP949/EUC-KR인
    경우가 매우 흔하다. UTF-8(BOM 포함)로 먼저 시도하고 실패하면 CP949로
    재시도해, 인코딩 문제로 배치 전체가 깨지는 것을 막는다.
    """
    raw_bytes = Path(path).read_bytes()
    for enc in ("utf-8-sig", "cp949", "euc-kr"):
        try:
            return raw_bytes.decode(enc)
        except UnicodeDecodeError:
            continue
    # 마지막 수단: 깨진 문자는 대체하고 진행(완전 실패보다는 부분 성공이 낫다)
    return raw_bytes.decode("utf-8", errors="replace")


