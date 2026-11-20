# -*- coding: utf-8 -*-
"""프로그램 상수와 컬럼 정의."""

APP_NAME = "Sunrise Finder"
APP_CODE_NAME = "Sunrise_Finder"
APP_FILE_BASENAME = "Sunrise_Finder"
APP_VERSION = "2.2.0"
BUILD_CHANNEL = "stable"
RELEASE_CODE_NAME = "STABLE_PRIVATE_ONEDIR_WORKFLOW_QUALITY_PERFORMANCE_V2_2_0_R11"
PARENT_RELEASE_CODE = "STABLE_PRIVATE_ONEDIR_OGC_DIRECT_ANALYSIS_PERFORMANCE_V2_1_2_R9"
IMMUTABLE_BASELINE_RELEASE_CODE = "HUB_PERFORMANCE_RESULT_FIELDS_R4_5_5"
APP_TITLE = f"{APP_NAME} v{APP_VERSION} - 현장조사 통합 업무 도구"
APP_ICON_PNG_FILENAME = "Sunrise_Finder_icon.png"
APP_ICON_ICO_FILENAME = "Sunrise_Finder.ico"

SPATIAL_ANALYSIS_REVIEW_NOTICE = (
    "공간분석과 버퍼 값은 검토 보조를 위한 작업 설정입니다. 법정 이격거리, 환경영향 또는 인허가 적합 여부를 확정하지 않으며, "
    "적용 기준과 최종 판단은 담당자가 확인해야 합니다."
)

VWORLD_COORD_EPSG = "EPSG:4326"

REQUEST_TIMEOUT = 12
DEFAULT_DELAY_SECONDS = 0.05

# 일시적 네트워크 오류(현장 테더링/모바일 핫스팟 등) 대응용 재시도 정책.
# 타임아웃·연결오류·5xx·429에만 적용하고, 4xx(키 오류 등)는 재시도하지 않는다.
HTTP_MAX_RETRIES = 2  # 최초 시도 후 추가 재시도 횟수
HTTP_BACKOFF_BASE_SECONDS = 0.6  # 지수 백오프 기준(0.6, 1.2, ...)
HTTP_RETRY_STATUS_CODES = (429, 500, 502, 503, 504)

# 보안/배포 정책 메타데이터
SECURITY_POLICY_VERSION = "Sunrise Group Development Standard v1.7 FINAL"
SECURITY_PROFILE_NAME = "SECURITY_AHNLAB_POLICY"
DISTRIBUTION_MODE = "정식 개인용 실행형(onedir ZIP); 난독화 API 키 내장; 공개배포 금지"
NETWORK_POLICY = "Only user-initiated public/address/map/route/building-HUB API calls; no credential capture, CAPTCHA bypass, Seumteo automation, silent updater, or background upload."
PERSISTENCE_POLICY = "No autorun, no Windows service, no scheduled task, no browser extension, no Run-key registration."
EXTERNAL_EXECUTION_POLICY = "shell=True forbidden; use explicit subprocess argument lists only when needed."
SENSITIVE_LOG_POLICY = "API keys and common secret patterns must be masked before UI/log/diagnostic output."

# 업데이트/공지사항/릴리즈 배포 형식: Sunrise Group 실행형 표준
UPDATE_NOTICE_PROFILE = "SUNRISE_GROUP_EXECUTABLE_USER_APPROVED_SELF_REPLACE"
DISTRIBUTION_CLASS = "executable"
PACKAGE_KIND = "onedir_zip"
UPDATE_MODE = "user_approved_self_replace"
UPDATE_METADATA_FILENAME = "latest.json"
NOTICE_FILENAME = "notice.txt"
RELEASE_UPDATE_DIRNAME = "release"
UPDATE_INFO_ENV_NAME = "SUNRISE_FINDER_LATEST_URL"
NOTICE_INFO_ENV_NAME = "SUNRISE_FINDER_NOTICE_URL"
GITHUB_REPOSITORY_URL = "https://github.com/Peter-msk/Sunrise_Finder"
GITHUB_RELEASES_URL = GITHUB_REPOSITORY_URL + "/releases"
DEFAULT_UPDATE_INFO_URL = ""  # private build: remote endpoint must be explicitly configured
DEFAULT_NOTICE_INFO_URL = ""  # packaged notice.txt is used unless explicitly configured
RELEASE_DISTRIBUTION_POLICY = "정식 개인용 onedir ZIP. 최종 EXE Authenticode 서명 및 ZIP SHA256 검증 필수. 난독화 API 키가 포함되므로 공개배포 금지."

# 지도 정책
# - 지도·경로 탭: Kakao Maps JavaScript를 우선 사용해 타일 프록시 병목을 제거한다.
# - 공간분석 탭: Kakao 기본지도 위에 투명 OpenLayers WMS 오버레이를 동기화한다.
# - WFS 분석은 Python에서 버퍼 BBOX 조회 후 EPSG:5179로 교차·클리핑한다.
# - Kakao JS 키가 없거나 SDK 로딩에 실패하면 두 지도 탭 모두 VWorld/OpenLayers로 안전하게 폴백한다.
LOCAL_MAP_SERVER_HOST = "127.0.0.1"
LOCAL_MAP_SERVER_PORT = 17810
LOCAL_MAP_PUBLIC_ORIGIN = f"http://localhost:{LOCAL_MAP_SERVER_PORT}"
LOCAL_MAP_ALT_ORIGIN = f"http://127.0.0.1:{LOCAL_MAP_SERVER_PORT}"
VWORLD_MAP_PAGE_PATH = "/map.html"
KAKAO_ROUTE_MAP_PAGE_PATH = "/route_map.html"
KAKAO_SPATIAL_MAP_PAGE_PATH = "/spatial_map.html"
VWORLD_MAP_URL = f"{LOCAL_MAP_PUBLIC_ORIGIN}{VWORLD_MAP_PAGE_PATH}"
KAKAO_ROUTE_MAP_URL = f"{LOCAL_MAP_PUBLIC_ORIGIN}{KAKAO_ROUTE_MAP_PAGE_PATH}"
KAKAO_SPATIAL_MAP_URL = f"{LOCAL_MAP_PUBLIC_ORIGIN}{KAKAO_SPATIAL_MAP_PAGE_PATH}"
# 기존 import와 프로젝트 호환을 위한 별칭. 공간분석 지도 URL을 가리킨다.
LOCAL_MAP_PAGE_PATH = VWORLD_MAP_PAGE_PATH
LOCAL_MAP_URL = VWORLD_MAP_URL
KAKAO_JS_DOMAIN_POLICY = (
    "Route and spatial base maps use Kakao Maps JavaScript. Register http://localhost:17810 "
    "in the Kakao JavaScript app domain; VWorld WMS/WFS credentials remain in the local Python proxy."
)


# API provider names
PROVIDER_VWORLD = "VWorld"
PROVIDER_JUSO = "JUSO"
PROVIDER_PUBLIC_DATA = "PUBLIC_DATA"
PROVIDER_KAKAO = "KAKAO"
PROVIDER_TMAP = "TMAP"
PROVIDER_LOCAL = "LOCAL"
PROVIDER_VWORLD_MAP = "VWORLD_MAP"

# 결과표 컬럼
RESULT_COLUMNS = [
    "순번",
    "지점명",
    "원본입력",
    "입력유형",
    "검색상태",
    "검색방식",
    "매칭주소",
    "도로명주소",
    "지번주소",
    "경도(WGS84_X)",
    "위도(WGS84_Y)",
    "좌표계",
    "TM_X",
    "TM_Y",
    "TM_원점",
    "TM_좌표계",
    "후보수",
    "중복처리",
    "대표행번호",
    "메모",
    "구주소판정",
    "행정구역이력",
    "폐지법정동여부",
    "현행후보주소수",
    "지번이력검토필요",
    "자동확정가능여부",
    "근거자료",
    "수동검토사유",
    "대표검색엔진",
    "검색엔진목록",
    "공공데이터검증결과",
    "법정동코드",
    "법정동유효여부",
    "Kakao_결과",
    "TMAP_결과",
    "후보좌표간최대거리_m",
    "신뢰도점수",
    "가까운도로정보",
]

# 사용자 화면/CSV 기본 출력 컬럼: 주소→좌표, 좌표→주소 변환에 필요한 최소 항목만 노출한다.
USER_RESULT_COLUMNS = [
    "구분",
    "지점명",
    "주소",
    "경도",
    "위도",
    "TM(X)",
    "TM(Y)",
    "TM좌표계",
]

API_LOG_COLUMNS = [
    "시간",
    "순번",
    "단계",
    "API",
    "요청요약",
    "응답상태",
    "결과수",
    "선택후보",
    "메모",
]

CANDIDATE_COLUMNS = [
    "순번",
    "원본입력주소",
    "후보번호",
    "roadAddr",
    "jibunAddr",
    "admCd",
    "rnMgtSn",
    "bdMgtSn",
    "zipNo",
    "emdNm",
    "liNm",
    "lnbrMnnm",
    "lnbrSlno",
    "relJibun",
    "mtYn",
    "siNm",
    "sggNm",
    "선택여부",
    "자동확정가능여부",
    "자동확정불가사유",
]

PROVIDER_CANDIDATE_COLUMNS = [
    "순번",
    "원본입력",
    "후보번호",
    "제공자",
    "후보유형",
    "후보명",
    "후보주소",
    "도로명주소",
    "지번주소",
    "경도(WGS84_X)",
    "위도(WGS84_Y)",
    "법정동코드",
    "법정동검증",
    "점수",
    "선택여부",
    "선택/제외사유",
]

DEDUP_COLUMNS = [
    "대표검색키",
    "원본행번호목록",
    "원본입력값목록",
    "대표처리행",
    "병합방식",
    "최종매칭주소",
    "최종좌표",
]

HISTORICAL_TRACE_COLUMNS = [
    "순번",
    "원본입력주소",
    "단계",
    "입력분해",
    "후보주소",
    "근거자료",
    "변경일",
    "변경유형",
    "신뢰도",
    "자동확정가능여부",
    "수동검토사유",
    "메모",
]

LEGAL_DONG_COLUMNS = [
    "순번",
    "원본입력주소",
    "법정동코드",
    "법정동명",
    "폐지구분",
    "생성일",
    "폐지일",
    "최종작업일",
    "일치근거",
    "메모",
]

PARCEL_REVIEW_COLUMNS = [
    "순번",
    "원본입력주소",
    "검토대상주소",
    "검토유형",
    "필요자료",
    "사유",
]

STATUS_SUCCESS_PREFIX = "성공"
STATUS_FAIL_PREFIX = "실패"
STATUS_PENDING_STOP = "미처리_사용자중지"

# 다중 API 후보 확정 기준
CONFIDENCE_AUTO_CONFIRM_THRESHOLD = 80
CONFIDENCE_REVIEW_THRESHOLD = 55
MAX_AUTO_CONFIRM_DISTANCE_M = 80.0

# Sunrise Finder 통합 현장조사 업무 컬럼
SURVEY_POINT_COLUMNS = [
    "지점ID", "지점명", "원본입력", "도로명주소", "지번주소",
    "경도(WGS84_X)", "위도(WGS84_Y)", "TM_X", "TM_Y", "TM_원점", "TM_좌표계",
    "대표검색엔진", "원본공간레이어", "공간판정", "사업구간거리(m)",
    "신뢰도점수", "검토필요", "메모",
]

MAP_MARKER_COLUMNS = [
    "구분", "지점명", "주소", "팀", "표시여부", "메모", "팀고정", "출발·복귀고정", "우선조사",
]

OVERLAY_LAYER_COLUMNS = [
    "레이어ID", "이름", "원본형식", "색상", "표시여부", "사용좌표계",
    "분석역할", "원본레이어ID", "버퍼거리(m)", "형상수", "정점수", "메모",
]


VWORLD_LAYER_SELECTION_COLUMNS = [
    "레이어코드", "레이어명", "분류", "표시여부", "분석여부", "투명도", "메모",
]

SPATIAL_ANALYSIS_COLUMNS = [
    "결과ID", "기준레이어", "검토레이어코드", "검토레이어명", "대상명",
    "판정", "최단거리(m)", "교차면적(㎡)", "지점추가여부", "상태", "메모",
    "분석 프리셋", "분석 범위", "검토 시작거리(m)", "레이어당 최대 조회(건)", "WMS 스타일",
    "검토 우선순위", "최종 확인",
]

ROUTE_PLAN_COLUMNS = [
    "구분", "팀", "경로옵션", "시점", "경유지", "종점",
    "이동거리", "이동시간", "통행료", "경유지수", "메모",
]

TEAM_ROUTE_SUMMARY_COLUMNS = [
    "구분", "총 지점수", "총 이동거리", "총 이동시간", "총 통행료", "메모",
]

ROUTE_CONSTRAINT_COLUMNS = [
    "기록시각", "평가단계", "팀", "경로ID", "제약항목", "실제값", "제한값", "단위", "검토내용", "상세",
]

BUILDING_REGISTER_COLUMNS = [
    "지점ID", "입력주소", "시군구코드", "법정동코드", "대지구분", "본번", "부번",
    "대지위치", "도로명대지위치", "건물명",
    "주용도", "기타용도", "연면적", "지상층수", "지하층수", "사용승인일", "대장구분",
    "기본개요", "층별개요", "부속지번", "전유공용면적", "오수처리시설", "주택가격", "전유부", "지역지구구역",
    "기본개요건수", "총괄표제부건수", "표제부건수", "층별개요건수", "부속지번건수",
    "전유공용면적건수", "오수정화시설건수", "주택가격건수", "전유부건수", "지역지구구역건수",
    "항목별건수JSON", "HUB원본JSON", "조회상태", "메모",
]


PHOTO_RECORD_COLUMNS = [
    "사진ID", "파일명", "촬영시각", "경도", "위도", "고도(m)", "촬영방향(도)",
    "카메라", "사진크기", "GPS상태", "처리상태", "메모", "원본경로",
    "파일크기(bytes)", "수정시각(ns)", "파일지문", "지문엔진", "연결지점ID", "위치출처",
    "경로지도표시", "공간지도표시", "증거유형",
]

PHOTO_EVIDENCE_TYPES = ("전경", "근경", "특이사항", "기타")

SEUMTEO_REGISTER_TYPES = [
    "총괄표제부",
    "일반건축물",
    "다가구",
    "표제부",
    "전유부",
    "임대형기숙사",
]

INTEGRATED_EXPORT_COLUMNS = [
    "지점ID", "지점명", "주소", "경도", "위도", "팀", "경로역할",
    "경로ID", "건물명", "주용도", "연면적", "층수", "오수처리시설", "메모",
]
