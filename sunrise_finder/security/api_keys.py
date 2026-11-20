# -*- coding: utf-8 -*-
"""API 키 로딩/마스킹 등 보안 관련 유틸."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Dict, Tuple
import threading
import time

from .sanitizer import mask_secret, redact_text, register_secret_values
from .windows_dpapi import is_available as dpapi_available, load_key_map as load_dpapi_key_map, save_key_map as save_dpapi_key_map

from ..utils.paths import candidate_dirs

API_KEY_FIELDS = {
    "VWORLD_API_KEY": ["VWORLD_API_KEY", "VWORLD_KEY", "VWORLD", "브이월드_API_키"],
    "VWORLD_API_DOMAIN": ["VWORLD_API_DOMAIN", "VWORLD_DOMAIN", "브이월드_API_도메인"],
    "VWORLD_BASEMAP_API_KEY": [
        "VWORLD_BASEMAP_API_KEY", "VWORLD_MAP_API_KEY", "VWORLD_WMTS_API_KEY",
        "VWORLD_JAVASCRIPT_API_KEY", "브이월드_배경지도_API_키",
    ],
    "VWORLD_BASEMAP_API_DOMAIN": [
        "VWORLD_BASEMAP_API_DOMAIN", "VWORLD_MAP_API_DOMAIN", "VWORLD_WMTS_API_DOMAIN",
        "브이월드_배경지도_API_도메인",
    ],
    "JUSO_API_KEY": ["JUSO_API_KEY", "JUSO_KEY", "도로명주소_API_키", "도로명주소_API_승인키", "ROAD_ADDRESS_API_KEY"],
    "PUBLIC_DATA_API_KEY": ["PUBLIC_DATA_API_KEY", "DATA_GO_KR_API_KEY", "DATA_API_KEY", "공공데이터포털_API_KEY"],
    "KAKAO_REST_API_KEY": ["KAKAO_REST_API_KEY", "KAKAO_API_KEY", "KAKAO_KEY", "카카오_REST_API_KEY"],
    "KAKAO_JS_KEY": ["KAKAO_JS_KEY", "KAKAO_JAVASCRIPT_KEY", "KAKAO_MAP_JS_KEY", "카카오_JS_KEY", "카카오맵_JS_KEY"],
    "NAVER_MAPS_API_KEY_ID": ["NAVER_MAPS_API_KEY_ID", "NAVER_API_KEY_ID", "NAVER_CLIENT_ID"],
    "NAVER_MAPS_API_KEY": ["NAVER_MAPS_API_KEY", "NAVER_API_KEY", "NAVER_CLIENT_SECRET"],
    "TMAP_APP_KEY": ["TMAP_APP_KEY", "TMAP_API_KEY", "TMAP_KEY", "티맵_APP_KEY"],
}

EXTERNAL_KEY_FILE_ENV_NAMES = [
    "SUNRISE_FINDER_API_KEY_FILE",
    "SUNRISE_API_KEY_FILE",
    "SUNRISE_GROUP_API_KEY_FILE",
]


_CACHE_LOCK = threading.RLock()
_CACHE_TTL_SECONDS = 2.0
_CACHE_AT = 0.0
_CACHE_KEYS: Dict[str, str] | None = None
_CACHE_FILES: Dict[str, str] | None = None


def invalidate_api_key_cache() -> None:
    """API 키 파일 캐시를 즉시 무효화한다."""
    global _CACHE_AT, _CACHE_KEYS, _CACHE_FILES
    with _CACHE_LOCK:
        _CACHE_AT = 0.0
        _CACHE_KEYS = None
        _CACHE_FILES = None

KEY_FILE_CANDIDATES = [
    "api_key.txt",
    "api_key.txt.txt",
    "api_keys.txt",
    "api_keys.env",
    "sunrise_api_keys.env",
    "config/api_keys.env",
    "config/api_key.txt",
    "vworld_api_key.txt",
    "vworld_api_key.txt.txt",
    "VWORLD_API_KEY.txt",
    "VWORLD_API_KEY.txt.txt",
    "vworld_api_key.env",
    "vworld_basemap_api_key.txt",
    "VWORLD_BASEMAP_API_KEY.txt",
    "juso_api_key.txt",
    "juso_api_key.txt.txt",
    "JUSO_API_KEY.txt",
    "JUSO_API_KEY.txt.txt",
    "road_address_api_key.txt",
    "road_address_api_key.txt.txt",
    "public_data_api_key.txt",
    "PUBLIC_DATA_API_KEY.txt",
    "data_go_kr_api_key.txt",
    "kakao_api_key.txt",
    "KAKAO_REST_API_KEY.txt",
    "kakao_rest_api_key.txt",
    "kakao_js_key.txt",
    "kakao_map_js_key.txt",
    "KAKAO_JS_KEY.txt",
    "naver_maps_api_key.txt",
    "NAVER_MAPS_API_KEY.txt",
    "tmap_api_key.txt",
    "TMAP_APP_KEY.txt",
    "tmap_app_key.txt",
]


def read_text_safely(path: Path) -> str:
    for enc in ("utf-8-sig", "utf-8", "cp949", "euc-kr"):
        try:
            return path.read_text(encoding=enc)
        except Exception:
            continue
    return ""


def _normalize_key_name(name: str) -> str:
    return str(name or "").strip().upper().replace(" ", "_").replace("-", "_")


def parse_key_value_content(content: str) -> Dict[str, str]:
    parsed: Dict[str, str] = {}
    raw_lines = [ln.strip() for ln in content.splitlines() if ln.strip()]
    for line in raw_lines:
        if line.startswith("#"):
            continue
        if "=" in line:
            k, v = line.split("=", 1)
            parsed[_normalize_key_name(k)] = v.strip().strip('"').strip("'")
        elif ":" in line:
            k, v = line.split(":", 1)
            parsed[_normalize_key_name(k)] = v.strip().strip('"').strip("'")
        else:
            parsed.setdefault("__RAW__", line.strip().strip('"').strip("'"))
    return parsed


def _guess_raw_key_name(file_name: str) -> str:
    lower = file_name.lower()
    if "vworld" in lower and ("basemap" in lower or "wmts" in lower or "map_api" in lower):
        return "VWORLD_BASEMAP_API_KEY"
    if "juso" in lower or "road_address" in lower:
        return "JUSO_API_KEY"
    if "public" in lower or "data_go" in lower:
        return "PUBLIC_DATA_API_KEY"
    if "kakao_js" in lower or "map_js" in lower or "javascript" in lower:
        return "KAKAO_JS_KEY"
    if "kakao" in lower:
        return "KAKAO_REST_API_KEY"
    if "naver" in lower:
        return "NAVER_MAPS_API_KEY"
    if "tmap" in lower or "t_map" in lower:
        return "TMAP_APP_KEY"
    return "VWORLD_API_KEY"


def _apply_key_file(path: Path, keys: Dict[str, str], found_files: Dict[str, str], label: str | None = None) -> None:
    if not path.exists() or not path.is_file():
        return
    content = read_text_safely(path)
    if not content.strip():
        return
    parsed = parse_key_value_content(content)
    found_files[label or path.name] = str(path)

    for canonical, aliases in API_KEY_FIELDS.items():
        for alias in aliases:
            norm = _normalize_key_name(alias)
            if parsed.get(norm):
                keys[canonical] = parsed[norm]
                break

    raw = parsed.get("__RAW__", "")
    if raw:
        guessed = _guess_raw_key_name(path.name)
        keys[guessed] = keys.get(guessed) or raw


def _external_key_file_paths() -> list[Path]:
    paths: list[Path] = []
    for env_name in EXTERNAL_KEY_FILE_ENV_NAMES:
        value = os.environ.get(env_name, "").strip().strip('"').strip("'")
        if value:
            paths.append(Path(value).expanduser())
    return paths


def store_api_key_map_securely(values: Dict[str, str]) -> Path:
    """Windows DPAPI 사용자 계정 저장소에 API 연결정보를 저장한다."""
    if not dpapi_available():
        raise RuntimeError("Windows DPAPI 저장소는 Windows에서만 사용할 수 있습니다.")
    canonical = {field: str(values.get(field, "") or "").strip() for field in API_KEY_FIELDS}
    if not any(canonical.values()):
        raise ValueError("저장할 API 연결정보가 없습니다.")
    path = save_dpapi_key_map(canonical)
    invalidate_api_key_cache()
    return path


def import_api_key_file_to_secure_store(path: Path) -> Path:
    """기존 키 파일을 읽어 승인된 필드만 Windows DPAPI 저장소로 이전한다."""
    keys: Dict[str, str] = {field: "" for field in API_KEY_FIELDS}
    found: Dict[str, str] = {}
    _apply_key_file(Path(path), keys, found, label=Path(path).name)
    if not any(keys.values()):
        raise ValueError("선택한 파일에서 지원되는 API 연결정보를 찾지 못했습니다.")
    return store_api_key_map_securely(keys)


def load_api_key_map(*, force: bool = False) -> Tuple[Dict[str, str], Dict[str, str]]:
    """모든 API 키를 딕셔너리로 로드한다.

    우선순위: 환경변수 → 명시적 외부 키 파일 → Windows DPAPI → 레거시 실행폴더 키 파일 → 승인된 난독화 내장 fallback.
    외부 값이 항상 우선하며 UI·로그에는 키 원문을 표시하지 않는다.
    """
    global _CACHE_AT, _CACHE_KEYS, _CACHE_FILES
    now = time.monotonic()
    with _CACHE_LOCK:
        if (
            not force
            and _CACHE_KEYS is not None
            and _CACHE_FILES is not None
            and now - _CACHE_AT <= _CACHE_TTL_SECONDS
        ):
            return dict(_CACHE_KEYS), dict(_CACHE_FILES)

    keys: Dict[str, str] = {field: "" for field in API_KEY_FIELDS}
    found_files: Dict[str, str] = {}

    for canonical, aliases in API_KEY_FIELDS.items():
        for alias in aliases:
            val = os.environ.get(alias, "").strip()
            if val:
                keys[canonical] = val
                found_files[f"ENV:{alias}"] = "환경변수"
                break

    for p in _external_key_file_paths():
        _apply_key_file(p, keys, found_files, label=f"EXTERNAL:{p.name}")

    # 명시적 환경/외부 파일에 값이 없을 때 Windows 사용자 계정 DPAPI 저장소를 사용한다.
    secure_values = load_dpapi_key_map()
    for canonical, value in secure_values.items():
        if canonical in keys and not keys[canonical] and value:
            keys[canonical] = value
            found_files[f"WINDOWS_DPAPI:{canonical}"] = "Windows 사용자 계정 보안 저장소"

    for d in candidate_dirs():
        for name in KEY_FILE_CANDIDATES:
            _apply_key_file(d / name, keys, found_files, label=name)

    # 개인용 정식 빌드의 난독화 내장 fallback. 외부 환경변수·키 파일이 우선한다.
    try:
        from .beta_embedded_keys import BETA_RELEASE_CODE, load_beta_embedded_key_map
        embedded = load_beta_embedded_key_map()
    except Exception:
        embedded = {}
        BETA_RELEASE_CODE = ""
    for canonical, value in embedded.items():
        if canonical in keys and not keys[canonical] and value:
            keys[canonical] = value
            found_files[f"PRIVATE_EMBEDDED:{canonical}"] = BETA_RELEASE_CODE or "private embedded build"

    register_secret_values(value for name, value in keys.items() if not any(token in name for token in ("DOMAIN", "URL", "HOST", "PORT")))

    with _CACHE_LOCK:
        _CACHE_KEYS = dict(keys)
        _CACHE_FILES = dict(found_files)
        _CACHE_AT = time.monotonic()
    return keys, found_files


def load_api_keys(*, force: bool = False) -> Tuple[str, str, str, str, str, str, Dict[str, str]]:
    """VWorld/JUSO/공공데이터/Kakao REST/Kakao JS/TMAP API 키 로드."""
    keys, found_files = load_api_key_map(force=force)
    return (
        keys.get("VWORLD_API_KEY", ""),
        keys.get("JUSO_API_KEY", ""),
        keys.get("PUBLIC_DATA_API_KEY", ""),
        keys.get("KAKAO_REST_API_KEY", ""),
        keys.get("KAKAO_JS_KEY", ""),
        keys.get("TMAP_APP_KEY", ""),
        found_files,
    )


def mask_key(key: str) -> str:
    """UI/로그용 API 키 표시. 원문 길이도 과도하게 노출하지 않는다."""
    if not key:
        return "없음"
    if len(key) <= 8:
        return "인식됨"
    return mask_secret(key)


def sanitize_api_key_text(value: str) -> str:
    """외부 예외/URL/진단 문자열에서 API 키 후보를 마스킹한다."""
    return redact_text(value)


def key_status_label(key: str) -> str:
    return "인식됨" if key else "없음"
