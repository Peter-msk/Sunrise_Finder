# -*- coding: utf-8 -*-
"""Sunrise Finder 외부 API 계약의 단일 기준점.

엔드포인트 문자열을 클라이언트·진단·회귀시험에 중복 기재하지 않는다. 서비스 URL이
변경될 때 이 파일과 공식 문서 확인일만 갱신하면 실제 업무 호출과 진단 호출이 같은
계약을 사용한다.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping


@dataclass(frozen=True)
class ApiEndpoint:
    key: str
    service: str
    operation: str
    method: str
    url: str
    credential_name: str
    provider: str
    official_reference: str




@dataclass(frozen=True)
class ApiQuotaPolicy:
    """Sunrise Finder가 로컬에서 적용하는 무료요금제 보호 정책.

    공급자 대시보드의 실제 잔여량을 조회하는 값이 아니라 공식 무료 한도를
    기준으로 한 로컬 안전예산이다. 0은 호출량 제한을 강제하지 않는다는 뜻이다.
    """

    provider: str
    daily_limit: int = 0
    monthly_limit: int = 0
    requests_per_second: float = 0.0
    cache_ttl_seconds: int = 0
    note: str = ""


@dataclass(frozen=True)
class BuildingHubOperation:
    key: str
    label: str
    endpoint_name: str
    heavy: bool = False
    default_selected: bool = True


BUILDING_HUB_BASE_URL = "https://apis.data.go.kr/1613000/BldRgstHubService"

BUILDING_HUB_OPERATIONS: tuple[BuildingHubOperation, ...] = (
    BuildingHubOperation("basis", "기본개요", "getBrBasisOulnInfo"),
    BuildingHubOperation("recap_title", "총괄표제부", "getBrRecapTitleInfo"),
    BuildingHubOperation("title", "표제부", "getBrTitleInfo"),
    BuildingHubOperation("floor", "층별개요", "getBrFlrOulnInfo", heavy=True, default_selected=False),
    BuildingHubOperation("attached_jibun", "부속지번", "getBrAtchJibunInfo"),
    BuildingHubOperation("exclusive_public_area", "전유공용면적", "getBrExposPubuseAreaInfo", heavy=True, default_selected=False),
    BuildingHubOperation("sewage", "오수정화시설", "getBrWclfInfo"),
    BuildingHubOperation("housing_price", "주택가격", "getBrHsprcInfo", heavy=True, default_selected=False),
    BuildingHubOperation("exclusive", "전유부", "getBrExposInfo", heavy=True, default_selected=False),
    BuildingHubOperation("region_zone", "지역지구구역", "getBrJijiguInfo"),
)

BUILDING_HUB_OPERATION_BY_KEY: Mapping[str, BuildingHubOperation] = {
    item.key: item for item in BUILDING_HUB_OPERATIONS
}

API_ENDPOINTS: Mapping[str, ApiEndpoint] = {
    "vworld_address": ApiEndpoint(
        "vworld_address", "VWorld", "주소→좌표", "GET",
        "https://api.vworld.kr/req/address", "VWORLD_API_KEY", "VWORLD",
        "https://www.vworld.kr/dev/v4dv_geocoderguide2_s001.do",
    ),
    "vworld_wmts": ApiEndpoint(
        "vworld_wmts", "VWorld", "WMTS 배경지도", "GET",
        "https://api.vworld.kr/req/wmts/1.0.0", "VWORLD_API_KEY", "VWORLD_WMTS",
        "https://www.vworld.kr/dev/v4dv_wmtsguide_s001.do",
    ),
    "vworld_wms": ApiEndpoint(
        "vworld_wms", "VWorld", "WMS 공간레이어", "GET",
        "https://api.vworld.kr/req/wms", "VWORLD_API_KEY", "VWORLD_WMS",
        "https://www.vworld.kr/dev/v4dv_wmsguide2_s001.do",
    ),
    "vworld_wfs": ApiEndpoint(
        "vworld_wfs", "VWorld", "WFS 공간피처", "GET",
        "https://api.vworld.kr/req/wfs", "VWORLD_API_KEY", "VWORLD_WFS",
        "https://www.vworld.kr/dev/v4dv_wmsguide2_s001.do",
    ),
    "juso_search": ApiEndpoint(
        "juso_search", "JUSO", "도로명주소 검색", "GET",
        "https://business.juso.go.kr/addrlink/addrLinkApi.do", "JUSO_API_KEY", "JUSO",
        "https://www.juso.go.kr/addrlink/devAddrLinkRequestGuide.do",
    ),
    "kakao_local_keyword": ApiEndpoint(
        "kakao_local_keyword", "Kakao REST", "키워드 장소검색", "GET",
        "https://dapi.kakao.com/v2/local/search/keyword.json", "KAKAO_REST_API_KEY", "KAKAO",
        "https://developers.kakao.com/docs/latest/ko/local/dev-guide",
    ),
    "kakao_maps_js": ApiEndpoint(
        "kakao_maps_js", "Kakao JavaScript", "지도 SDK 로드", "GET",
        "https://dapi.kakao.com/v2/maps/sdk.js", "KAKAO_JS_KEY", "KAKAO",
        "https://apis.map.kakao.com/web/guide/",
    ),
    "kakao_mobility_route": ApiEndpoint(
        "kakao_mobility_route", "카카오모빌리티", "자동차 길찾기", "GET/POST",
        "https://apis-navi.kakaomobility.com/v1/directions", "KAKAO_REST_API_KEY", "KAKAO_ROUTE",
        "https://developers.kakaomobility.com/guide/navi-api/directions",
    ),
    "naver_directions": ApiEndpoint(
        "naver_directions", "NAVER Maps", "Directions 5/15(준비)", "GET",
        "https://naveropenapi.apigw.ntruss.com/map-direction/v1/driving", "NAVER_MAPS_API_KEY_ID", "NAVER_ROUTE",
        "https://api.ncloud-docs.com/docs/ai-naver-mapsdirections-driving",
    ),
    "tmap_poi": ApiEndpoint(
        "tmap_poi", "TMAP", "POI 검색", "GET",
        "https://apis.openapi.sk.com/tmap/pois", "TMAP_APP_KEY", "TMAP_POI",
        "https://tmapapi.tmapmobility.com/",
    ),
    "tmap_route": ApiEndpoint(
        "tmap_route", "TMAP", "자동차 경로", "POST",
        "https://apis.openapi.sk.com/tmap/routes", "TMAP_APP_KEY", "TMAP_ROUTE",
        "https://tmapapi.tmapmobility.com/",
    ),
    "public_region_code": ApiEndpoint(
        "public_region_code", "공공데이터", "법정동코드", "GET",
        "https://apis.data.go.kr/1741000/StanReginCd/getStanReginCdList", "PUBLIC_DATA_API_KEY", "PUBLIC_DATA",
        "https://www.data.go.kr/",
    ),
    "building_hub": ApiEndpoint(
        "building_hub", "건축HUB", "건축물대장정보", "GET",
        BUILDING_HUB_BASE_URL, "PUBLIC_DATA_API_KEY", "BUILDING_HUB",
        "https://www.data.go.kr/data/15134735/openapi.do",
    ),
}


def building_hub_endpoint(operation_key: str) -> str:
    operation = BUILDING_HUB_OPERATION_BY_KEY.get(str(operation_key or ""))
    if operation is None:
        raise KeyError(f"지원하지 않는 건축HUB 상세기능: {operation_key}")
    return f"{BUILDING_HUB_BASE_URL}/{operation.endpoint_name}"


# 2026-07 공식 안내를 기준으로 한 기본값. 사용량 계측은 이 프로그램에서 발생한
# 물리 HTTP 요청만 포함한다. 동일 키를 다른 PC/앱에서 사용한 양은 공급자 대시보드에서
# 별도로 확인해야 한다.
API_QUOTA_POLICIES: Mapping[str, ApiQuotaPolicy] = {
    "VWORLD": ApiQuotaPolicy(
        "VWORLD", daily_limit=40000, requests_per_second=5.0, cache_ttl_seconds=0,
        note="VWorld Geocoder 2.0 최대 40,000건/일. 공식 저장 금지 조건에 따라 디스크 응답 캐시는 사용하지 않습니다.",
    ),
    "VWORLD_MAP": ApiQuotaPolicy(
        "VWORLD_MAP", requests_per_second=16.0, cache_ttl_seconds=0,
        note="기존 호환용 VWorld 지도 통합 정책입니다. 신규 호출은 WMTS/WMS/WFS 전용 정책으로 분리합니다.",
    ),
    "VWORLD_WMTS": ApiQuotaPolicy(
        "VWORLD_WMTS", requests_per_second=24.0, cache_ttl_seconds=0,
        note="VWorld WMTS 대체 프록시 전용 정책입니다. 정상 경로는 WebEngine 직접 다운로드이며 프록시 사용량만 배치 계량합니다.",
    ),
    "VWORLD_WMS": ApiQuotaPolicy(
        "VWORLD_WMS", requests_per_second=10.0, cache_ttl_seconds=0,
        note="VWorld WMS 화면 이미지 전용 정책입니다. ImageWMS 직접경로를 우선하고 Python 프록시는 오류 시에만 사용합니다.",
    ),
    "VWORLD_WFS": ApiQuotaPolicy(
        "VWORLD_WFS", requests_per_second=6.0, cache_ttl_seconds=0,
        note="VWorld WFS 분석 전용 정책입니다. 최대 4개 레이어를 병렬 조회하되 응답 분석과 취소 가능성을 보존합니다.",
    ),
    "JUSO": ApiQuotaPolicy(
        "JUSO", requests_per_second=2.0, cache_ttl_seconds=30 * 86400,
        note="도로명주소 검색은 로컬 일·월 예산을 강제하지 않고 5초 10건 기준에 맞춰 2 req/s로 제한합니다.",
    ),
    "KAKAO": ApiQuotaPolicy(
        "KAKAO", daily_limit=100000, monthly_limit=3000000, requests_per_second=8.0, cache_ttl_seconds=0,
        note="Kakao Local 100,000건/일·앱 전체 3,000,000건/월. 지도/로컬 데이터 저장 제한에 따라 디스크 응답 캐시는 사용하지 않습니다.",
    ),
    "KAKAO_ROUTE": ApiQuotaPolicy(
        "KAKAO_ROUTE", daily_limit=10000, requests_per_second=3.0, cache_ttl_seconds=0,
        note="카카오모빌리티 자동차 길찾기 무료 안전예산. 교통변화와 저장정책을 고려해 디스크 캐시는 사용하지 않습니다.",
    ),
    "NAVER_ROUTE": ApiQuotaPolicy(
        "NAVER_ROUTE", monthly_limit=60000, requests_per_second=2.0, cache_ttl_seconds=15 * 60,
        note="NAVER Directions 코드는 준비됐지만 v2.0.0 기본 비활성입니다. 향후 인증정보·결제정책 확인 후 활성화합니다.",
    ),
    "TMAP_POI": ApiQuotaPolicy(
        "TMAP_POI", daily_limit=20000, requests_per_second=4.0, cache_ttl_seconds=23 * 3600,
        note="TMAP Free POI 검색 20,000건/일. 약관의 24시간 초과 저장 금지에 맞춰 23시간 이내 캐시합니다.",
    ),
    "TMAP_GEOCODE": ApiQuotaPolicy(
        "TMAP_GEOCODE", daily_limit=20000, requests_per_second=4.0, cache_ttl_seconds=23 * 3600,
        note="TMAP Free 지오코딩 20,000건/일. 약관의 24시간 초과 저장 금지에 맞춰 23시간 이내 캐시합니다.",
    ),
    "TMAP_ROUTE": ApiQuotaPolicy(
        "TMAP_ROUTE", daily_limit=1000, requests_per_second=1.5, cache_ttl_seconds=15 * 60,
        note="TMAP Free 자동차 경로안내 1,000건/일 기준이며 교통상황 때문에 15분만 캐시합니다.",
    ),
    "PUBLIC_DATA": ApiQuotaPolicy(
        "PUBLIC_DATA", daily_limit=10000, requests_per_second=2.0, cache_ttl_seconds=30 * 86400,
        note="공공데이터 개발계정의 일반적인 10,000건 예산을 보수적으로 적용합니다.",
    ),
    "BUILDING_HUB": ApiQuotaPolicy(
        "BUILDING_HUB", daily_limit=10000, requests_per_second=2.0, cache_ttl_seconds=31 * 86400,
        note="건축HUB 개발계정 10,000건/일, 월간 갱신 특성에 맞춰 31일 캐시합니다.",
    ),
    "DEFAULT": ApiQuotaPolicy("DEFAULT", requests_per_second=4.0, cache_ttl_seconds=0),
}
