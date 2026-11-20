# -*- coding: utf-8 -*-
"""건축HUB 주소별 10종 결과를 읽기 쉬운 마스터-상세 화면으로 표시한다."""
from __future__ import annotations

from html import escape
import json
from typing import Any, Iterable

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QFrame, QGridLayout, QGroupBox, QLabel, QListWidget,
    QListWidgetItem, QScrollArea, QTextBrowser, QVBoxLayout, QWidget,
)

from sunrise_finder.clients.building_register import BuildingRegisterClient
from sunrise_finder.services.building_hub_freshness import assess_refresh_candidate


FIELD_LABELS: dict[str, str] = {
    "sourceParcel": "조회 대지",
    "platPlc": "대지위치", "roadPlatPlc": "도로명대지위치", "bldNm": "건물명",
    "mainPurpsCdNm": "주용도", "etcPurps": "기타용도", "totArea": "연면적(㎡)",
    "archArea": "건축면적(㎡)", "bcRat": "건폐율(%)", "vlRatEstmTotArea": "용적률 산정 연면적(㎡)",
    "vlRat": "용적률(%)", "strctCdNm": "구조", "roofCdNm": "지붕", "hhldCnt": "세대수",
    "fmlyCnt": "가구수", "hoCnt": "호수", "grndFlrCnt": "지상층수", "ugrndFlrCnt": "지하층수",
    "useAprDay": "사용승인일", "regstrGbCdNm": "대장구분", "regstrKindCdNm": "대장종류",
    "dongNm": "동명", "flrNoNm": "층", "hoNm": "호", "area": "면적(㎡)",
    "exposPubuseGbCdNm": "전유·공용 구분", "atchPlatPlc": "부속 대지위치",
    "atchSigunguCd": "부속 시군구코드", "atchBjdongCd": "부속 법정동코드",
    "atchBun": "부속 본번", "atchJi": "부속 부번",
    "modeCdNm": "정화시설 형식", "wclfModeCdNm": "정화시설 형식",
    "etcMode": "기타 형식", "etcWclf": "기타 형식",
    "unitGbCdNm": "용량 단위", "capaPsper": "용량(인용)", "capaLube": "용량(㎥)",
    "cap": "정화시설 용량", "stdDay": "기준일", "crtnDay": "생성일자",
    "hsprc": "주택가격", "housePrice": "주택가격", "pblntfPc": "공시가격",
    "bylotCnt": "외필지수", "jijiguGbCdNm": "지역지구구분",
    "jijiguCdNm": "지역·지구·구역", "reprYn": "대표 여부", "etcJijigu": "기타 지역지구",
    "mgmBldrgstPk": "건축물대장 관리키", "newPlatPlc": "도로명대지위치",
}

TECHNICAL_FIELDS = {
    "rnum", "sigunguCd", "bjdongCd", "platGbCd", "bun", "ji",
    "mgmBldrgstPk", "atchSigunguCd", "atchBjdongCd", "atchBun", "atchJi",
    "naRoadCd", "naBjdongCd", "naUgrndCd", "naMainBun", "naSubBun",
    "regstrGbCd", "regstrKindCd", "mainPurpsCd", "strctCd", "roofCd",
    "lastUpdtDt", "resultCode", "resultMsg", "numOfRows", "pageNo",
}

PREFERRED_FIELDS: dict[str, tuple[str, ...]] = {
    "basis": ("platPlc", "newPlatPlc", "roadPlatPlc", "bldNm", "regstrGbCdNm", "regstrKindCdNm"),
    "recap_title": ("platPlc", "newPlatPlc", "roadPlatPlc", "bldNm", "mainPurpsCdNm", "totArea", "hhldCnt", "hoCnt"),
    "title": ("platPlc", "newPlatPlc", "roadPlatPlc", "bldNm", "mainPurpsCdNm", "etcPurps", "totArea", "grndFlrCnt", "ugrndFlrCnt", "useAprDay"),
    "floor": ("dongNm", "flrNoNm", "mainPurpsCdNm", "etcPurps", "strctCdNm", "area"),
    "attached_jibun": ("atchPlatPlc", "atchSigunguCd", "atchBjdongCd", "atchBun", "atchJi"),
    "exclusive_public_area": ("dongNm", "hoNm", "exposPubuseGbCdNm", "mainPurpsCdNm", "area"),
    "sewage": ("newPlatPlc", "platPlc", "bldNm", "modeCdNm", "etcMode", "unitGbCdNm", "capaPsper", "capaLube"),
    "housing_price": ("newPlatPlc", "platPlc", "bldNm", "stdDay", "hsprc", "bylotCnt", "crtnDay"),
    "exclusive": ("dongNm", "flrNoNm", "hoNm", "mainPurpsCdNm", "area"),
    "region_zone": ("jijiguGbCdNm", "jijiguCdNm", "reprYn", "etcJijigu"),
}


def _safe_payload(register: Any) -> dict[str, Any]:
    try:
        value = json.loads(str(getattr(register, "hub_raw_data_json", "{}") or "{}"))
        return value if isinstance(value, dict) else {}
    except Exception:
        return {}



def _address_guard_meta(register: Any | None) -> dict[str, Any]:
    if register is None:
        return {}
    meta = _safe_payload(register).get("_meta")
    return meta if isinstance(meta, dict) else {}


def _address_guard_current(register: Any | None) -> bool:
    meta = _address_guard_meta(register)
    return bool(
        str(meta.get("address_guard_version", "")).startswith("R4_5")
        or str(meta.get("record_schema", "")).startswith("R4_5_2")
    )


def _address_guard_valid(register: Any | None) -> bool:
    meta = _address_guard_meta(register)
    return bool(_address_guard_current(register) and meta.get("validated") is True)


def _current_failure_status(register: Any | None) -> str:
    if register is None:
        return ""
    status = str(getattr(register, "status", "") or "").strip()
    # R4.5.1 failure placeholders did not contain metadata. Their explicit failure
    # status is nevertheless trustworthy and must not be mistaken for a legacy
    # successful result. This also fixes already-saved R4.5.1 projects immediately.
    if status in {
        "API키없음", "주소파라미터미확인", "조회실패", "사용자중지",
        "요청오류", "파라미터부족", "주소불일치",
    }:
        return status
    if not _address_guard_current(register):
        return ""
    meta = _address_guard_meta(register)
    if str(meta.get("validation_state", "")) == "pre_hub_failure":
        return str(meta.get("failure_status", "") or status or "조회실패")
    return ""


def _freshness_summary(register: Any | None) -> str:
    """사용자가 이해할 수 있는 건축HUB 조회시각·캐시 신선도 요약."""
    if register is None:
        return ""
    status = str(getattr(register, "freshness_status", "") or "").strip()
    queried_at = str(getattr(register, "queried_at", "") or "").strip()
    try:
        age = max(0, int(getattr(register, "oldest_cache_age_seconds", 0) or 0))
    except (TypeError, ValueError):
        age = 0
    age_text = ""
    if age >= 86400:
        age_text = f"최대 {age / 86400:.1f}일 전 캐시"
    elif age >= 3600:
        age_text = f"최대 {age // 3600}시간 전 캐시"
    elif age >= 60:
        age_text = f"최대 {age // 60}분 전 캐시"
    elif age > 0:
        age_text = "1분 이내 캐시"
    parts = [value for value in (status, age_text, queried_at) if value]
    candidate = assess_refresh_candidate(register)
    if candidate["candidate"]:
        parts.append("재조회 후보: " + str(candidate["reason"]))
    return " · ".join(parts)


def _friendly_message(text: str) -> str:
    raw = str(text or "").strip()
    upper = raw.upper()
    if not raw:
        return "조회에 실패했습니다. 잠시 후 다시 시도하세요."
    if "SERVICE_KEY" in upper or "AUTH" in upper or "UNREGISTERED" in upper:
        return "건축HUB 활용신청 또는 인증키 승인 상태를 확인하세요."
    if "LIMIT" in upper or "TOO MANY" in upper or "429" in upper:
        return "API 호출 한도를 초과했습니다. 공급자 대시보드의 잔여량을 확인하세요."
    if "후보불일치" in raw or "구조가 같은 후보" in raw:
        return (
            "주소검색 결과는 있었지만 입력한 도로명·건물번호 또는 법정동·지번과 "
            "일치하는 후보를 확정하지 못했습니다. 주소를 다시 확인하세요."
        )
    if "JUSO" in upper and (
        "CONNECTION" in upper or "HTTPSCONNECTIONPOOL" in upper
        or "TIMEOUT" in upper or "EXCEPTION" in upper or "회로" in raw
    ):
        return (
            "주소검색(JUSO) 서버에 연결하지 못해 건축HUB 조회용 법정동·지번 코드를 "
            "만들지 못했습니다. 약 30초 후 다시 시도하고 JUSO 키와 네트워크를 확인하세요."
        )
    if "CONNECTION" in upper or "HTTPSCONNECTIONPOOL" in upper or "TIMEOUT" in upper:
        return "건축HUB 서버 연결이 지연되거나 일시적으로 끊겼습니다. 자동 재시도 후에도 실패했습니다."
    if "회로" in raw:
        return "연속 연결 실패로 잠시 요청을 중지했습니다. 약 30초 후 다시 조회하세요."
    return raw[:500]


def _card_failure_message(status: str) -> str:
    """10개 카드에 같은 장문 오류를 반복하지 않는 짧은 안내."""
    value = str(status or "조회실패")
    if value == "주소파라미터미확인":
        return "주소 확인이 완료되지 않아 이 항목을 조회하지 않았습니다."
    if value == "API키없음":
        return "필수 API 키가 없어 이 항목을 조회하지 않았습니다."
    if value == "주소불일치":
        return "입력주소와 반환주소가 달라 결과를 차단했습니다."
    if value == "사용자중지":
        return "사용자가 조회를 중지했습니다."
    return "조회에 실패했습니다. 위쪽 주소 상태에서 원인을 확인하세요."


STRICT_OPERATION_FIELDS = {"sewage", "housing_price"}


def _format_display_value(key: str, value: Any) -> str:
    raw = str(value if value is not None else "").strip()
    if not raw:
        return ""
    if key in {"hsprc", "housePrice", "pblntfPc"}:
        try:
            number = int(float(raw.replace(",", "")))
            return f"{number:,}원"
        except Exception:
            return raw if raw.endswith("원") else f"{raw}원"
    if key == "capaPsper":
        return raw if raw.endswith("인") else f"{raw}인"
    if key == "capaLube":
        return raw if "㎥" in raw or "m³" in raw else f"{raw}㎥"
    if key in {"stdDay", "crtnDay"} and len(raw) == 8 and raw.isdigit():
        return f"{raw[:4]}-{raw[4:6]}-{raw[6:]}"
    return raw


def _no_detail_message(operation_key: str) -> str:
    if operation_key == "sewage":
        return (
            "응답 건수는 있으나 정화시설 형식·용량 값이 비어 있습니다. "
            "대장 식별정보만 반환된 자료는 결과로 표시하지 않습니다."
        )
    if operation_key == "housing_price":
        return (
            "응답 건수는 있으나 주택가격 값이 비어 있습니다. "
            "주택가격은 건축물대장에 가격자료가 등록된 주택에서만 제공됩니다."
        )
    return "표시할 사용자용 항목이 없습니다."


class BuildingHubOperationCard(QGroupBox):
    """한 가지 건축HUB 업무의 상태와 원본 핵심 필드를 표시한다."""

    def __init__(self, operation_key: str, label: str, parent=None) -> None:
        super().__init__(label, parent)
        self.operation_key = operation_key
        self.setObjectName("hubOperationCard")
        self.setMinimumWidth(158)
        self.setMinimumHeight(170)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 8, 6, 6)
        layout.setSpacing(4)
        self.status_label = QLabel("조회 전")
        self.status_label.setProperty("uiRole", "statusBadge")
        self.status_label.setAlignment(Qt.AlignCenter)
        self.browser = QTextBrowser()
        self.browser.setOpenExternalLinks(False)
        self.browser.setFrameShape(QFrame.NoFrame)
        self.browser.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.browser.setPlaceholderText("주소를 선택하면 결과가 표시됩니다.")
        layout.addWidget(self.status_label)
        layout.addWidget(self.browser, 1)

    def clear_result(self, text: str = "주소를 선택하면 결과가 표시됩니다.") -> None:
        self.status_label.setText("조회 전")
        self.browser.setPlainText(text)

    def set_result(self, register: Any | None, *, selected: bool) -> None:
        if not selected:
            self.status_label.setText("미선택")
            self.browser.setPlainText("왼쪽 조회 항목에서 선택하면 다음 조회에 포함됩니다.")
            return
        if register is None:
            self.clear_result()
            return
        failure_status = _current_failure_status(register)
        if failure_status:
            self.status_label.setText(failure_status)
            self.browser.setPlainText(_card_failure_message(failure_status))
            return
        if not _address_guard_current(register):
            self.status_label.setText("재조회 필요")
            self.browser.setPlainText(
                "R4.5 주소검증 기능이 적용되기 전에 저장된 과거 결과입니다. "
                "잘못 연결된 지번일 수 있으므로 이 주소를 다시 조회하세요."
            )
            return
        if not _address_guard_valid(register):
            self.status_label.setText("주소 확인 필요")
            self.browser.setPlainText(_friendly_message(str(getattr(register, "memo", "") or "주소 확인 단계가 완료되지 않았습니다.")))
            return
        result = _safe_payload(register).get(self.operation_key)
        if not isinstance(result, dict):
            self.status_label.setText("조회 전")
            self.browser.setPlainText("이 주소에서 아직 조회하지 않은 자료입니다.")
            return
        items = [row for row in (result.get("items") or []) if isinstance(row, dict)]
        if items:
            total = int(result.get("total_count", len(items)) or len(items))
            self.status_label.setText(f"조회 성공 · {total:,}건")
            self.browser.setHtml(self._items_html(items, total))
            return
        if bool(result.get("ok")):
            self.status_label.setText("조회 결과 없음")
            self.browser.setPlainText("이 주소·지번에 해당 자료가 없습니다.")
            return
        self.status_label.setText("조회 실패")
        message = result.get("message") or result.get("status") or getattr(register, "memo", "")
        self.browser.setPlainText(_friendly_message(str(message)))

    def _items_html(self, items: list[dict[str, Any]], total: int) -> str:
        blocks: list[str] = []
        preferred = PREFERRED_FIELDS.get(self.operation_key, ())
        visible_records = 0
        for index, row in enumerate(items[:20], start=1):
            ordered: list[str] = []
            if row.get("sourceParcel") not in (None, ""):
                ordered.append("sourceParcel")
            for key in preferred:
                if key in TECHNICAL_FIELDS or key in ordered:
                    continue
                if row.get(key) not in (None, ""):
                    ordered.append(key)

            # 오수정화시설·주택가격은 공통 대장 필드만 있는 행을 유효 상세결과로
            # 오인하지 않는다. 다른 업무는 한글명이 정의된 보조 필드를 제한적으로 추가한다.
            if self.operation_key not in STRICT_OPERATION_FIELDS:
                for key, value in row.items():
                    if key in ordered or key in TECHNICAL_FIELDS or key not in FIELD_LABELS:
                        continue
                    if value in (None, ""):
                        continue
                    ordered.append(key)
                    if len(ordered) >= 8:
                        break

            detail_keys = [key for key in ordered if key != "sourceParcel"]
            if not detail_keys:
                continue

            visible_records += 1
            lines: list[str] = []
            for key in ordered:
                label = escape(FIELD_LABELS[key])
                value = escape(_format_display_value(key, row.get(key, "")))
                if not value:
                    continue
                lines.append(
                    f"<div style='margin:2px 0;line-height:1.35'>"
                    f"<b style='color:#35536b'>{label}</b><br>"
                    f"<span style='word-break:keep-all;overflow-wrap:anywhere'>{value}</span></div>"
                )
            if not lines:
                continue
            blocks.append(
                f"<div style='font-weight:700;color:#0b4f7b;margin:3px 0'>조회 결과 {visible_records}</div>"
                + "".join(lines)
            )
            if visible_records >= 5:
                break

        if not blocks:
            return (
                "<div style='font-size:9.5pt'>"
                + escape(_no_detail_message(self.operation_key))
                + "</div>"
            )
        if total > visible_records:
            blocks.append(
                f"<div style='margin-top:5px'>전체 {total:,}건 중 사용자용 상세값이 있는 "
                f"최대 {visible_records:,}건을 표시합니다.</div>"
            )
        return "<div style='font-size:9.5pt'>" + "<hr>".join(blocks) + "</div>"


class BuildingHubResultView(QWidget):
    """왼쪽 주소 목록과 오른쪽 2행×5열 업무 결과 카드를 묶는다."""

    pointSelected = Signal(int)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._records: list[Any] = []
        self._selected_operations: set[str] = set(BuildingRegisterClient.DEFAULT_SELECTED_OPERATIONS)

        self.summary_label = QLabel("조회 결과 없음")
        self.summary_label.setProperty("uiRole", "hintText")
        self.summary_label.setWordWrap(True)
        self.summary_label.setMinimumHeight(30)

        self.address_list = QListWidget()
        self.address_list.setSelectionMode(QAbstractItemView.SingleSelection)
        self.address_list.setAlternatingRowColors(True)
        self.address_list.setWordWrap(True)
        self.address_list.currentItemChanged.connect(self._on_current_changed)

        self.address_box = QGroupBox("조회 주소 목록")
        address_layout = QVBoxLayout(self.address_box)
        address_layout.setContentsMargins(6, 8, 6, 6)
        self.address_hint = QLabel("조회할 주소를 선택하면 오른쪽에 10종 결과가 표시됩니다.")
        self.address_hint.setProperty("uiRole", "hintText")
        self.address_hint.setWordWrap(True)
        address_layout.addWidget(self.address_hint)
        address_layout.addWidget(self.address_list, 1)
        self.address_box.setMinimumHeight(150)

        card_host = QWidget()
        card_host.setMinimumWidth(820)
        card_grid = QGridLayout(card_host)
        card_grid.setContentsMargins(4, 4, 4, 4)
        card_grid.setHorizontalSpacing(6)
        card_grid.setVerticalSpacing(6)
        self.cards: dict[str, BuildingHubOperationCard] = {}
        for index, key in enumerate(BuildingRegisterClient.DEFAULT_OPERATIONS):
            label = BuildingRegisterClient.OPERATION_LABELS[key]
            card = BuildingHubOperationCard(key, label)
            self.cards[key] = card
            card_grid.addWidget(card, index // 5, index % 5)
            card_grid.setColumnStretch(index % 5, 1)
        card_grid.setRowStretch(0, 1)
        card_grid.setRowStretch(1, 1)

        detail_scroll = QScrollArea()
        detail_scroll.setWidgetResizable(True)
        detail_scroll.setWidget(card_host)
        detail_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        detail_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)

        detail_box = QGroupBox("건축HUB 10종 사용자 확인 결과")
        detail_layout = QVBoxLayout(detail_box)
        detail_layout.setContentsMargins(4, 7, 4, 4)
        detail_layout.addWidget(self.summary_label)
        detail_layout.addWidget(detail_scroll, 1)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(detail_box, 1)

    def set_records(self, records: Iterable[Any], selected_operations: Iterable[str]) -> None:
        current_id = self.current_point_id()
        self._records = list(records)
        self._selected_operations = {str(key) for key in selected_operations}
        self.address_list.blockSignals(True)
        self.address_list.clear()
        select_row = -1
        for row, register in enumerate(self._records):
            address = str(getattr(register, "input_address", "") or "주소 없음")
            status = str(getattr(register, "status", "") or "조회대기")
            point_id = int(getattr(register, "point_id", 0) or 0)
            meta = _address_guard_meta(register)
            parcel_count = int(meta.get("parcel_count", 0) or 0)
            parcel_note = f" · 연결대지 {parcel_count}필지" if parcel_count > 1 else ""
            if point_id <= 0:
                text = f"{address}\n직접조회 · {status}{parcel_note}"
            else:
                text = f"지점 {point_id:02d}  {address}\n통합 지점 · {status}{parcel_note}"
            item = QListWidgetItem(text)
            item.setData(Qt.UserRole, point_id)
            tooltip = str(getattr(register, "memo", "") or address)
            freshness = _freshness_summary(register)
            if freshness:
                tooltip += f"\n자료 신선도: {freshness}"
            item.setToolTip(tooltip)
            self.address_list.addItem(item)
            if current_id == point_id:
                select_row = row
        self.address_list.blockSignals(False)
        if self._records:
            self.address_list.setCurrentRow(select_row if select_row >= 0 else 0)
        else:
            self.summary_label.setText("조회 결과 없음")
            for card in self.cards.values():
                card.clear_result()

    def current_point_id(self) -> int:
        item = self.address_list.currentItem()
        return int(item.data(Qt.UserRole) or 0) if item is not None else 0

    def select_point(self, point_id: int) -> None:
        for row in range(self.address_list.count()):
            item = self.address_list.item(row)
            if int(item.data(Qt.UserRole) or 0) == int(point_id):
                self.address_list.setCurrentRow(row)
                return

    def clear(self) -> None:
        self.set_records([], self._selected_operations)

    def _on_current_changed(self, current: QListWidgetItem | None, _previous: QListWidgetItem | None) -> None:
        point_id = int(current.data(Qt.UserRole) or 0) if current is not None else 0
        register = next((r for r in self._records if int(getattr(r, "point_id", 0) or 0) == point_id), None)
        if register is None:
            self.summary_label.setText("조회 결과 없음")
        else:
            address = str(getattr(register, "input_address", "") or "")
            resolved = str(
                getattr(register, "road_plat_plc", "")
                or getattr(register, "plat_plc", "")
                or "반환주소 없음"
            )
            status = str(getattr(register, "status", "") or "")
            if status == "주소불일치":
                self.summary_label.setText(
                    f"⚠ 입력주소: {address}\n반환주소: {resolved} · 주소가 달라 결과 표시를 차단했습니다."
                )
            elif _current_failure_status(register):
                reason = _friendly_message(str(getattr(register, "memo", "") or status))
                self.summary_label.setText(
                    f"⚠ 입력주소: {address}\n실패 단계: {status} · {reason[:260]}"
                )
            elif not _address_guard_current(register):
                self.summary_label.setText(
                    f"⚠ 입력주소: {address}\nR4.5 주소검증 이전에 저장된 과거 결과입니다. 다시 조회하세요."
                )
            elif not _address_guard_valid(register):
                self.summary_label.setText(
                    f"⚠ 입력주소: {address}\n주소 확인이 완료되지 않았습니다. { _friendly_message(str(getattr(register, 'memo', '') or status)) }"
                )
            else:
                meta = _address_guard_meta(register)
                parcel_count = int(meta.get("parcel_count", 0) or 0)
                parcel_addresses = [
                    str(value or "").strip()
                    for value in (meta.get("resolved_jibun_addresses") or [])
                    if str(value or "").strip()
                ]
                freshness = _freshness_summary(register)
                freshness_line = f"\n자료 신선도: {freshness}" if freshness else ""
                if parcel_count > 1:
                    shown = " / ".join(parcel_addresses[:3])
                    suffix = f" 외 {parcel_count-3}필지" if parcel_count > 3 else ""
                    self.summary_label.setText(
                        f"입력 도로명주소: {address}\n"
                        f"연결 대지: {parcel_count}필지 · {shown}{suffix} · {status}"
                        f"{freshness_line}"
                    )
                else:
                    self.summary_label.setText(
                        f"입력주소: {address}\n조회 기준 주소: {resolved} · {status}"
                        f"{freshness_line}"
                    )
        for key, card in self.cards.items():
            card.set_result(register, selected=(key in self._selected_operations))
        if point_id:
            self.pointSelected.emit(point_id)
