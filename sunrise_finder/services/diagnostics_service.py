# -*- coding: utf-8 -*-
"""실행환경 진단 서비스.

v1.0.0에서는 사용자 PC 안정화 목적의 진단 정보를 GUI에서 바로 확인할 수
있도록 독립 서비스로 분리한다. 외부 API 호출은 하지 않고, 로컬 실행/빌드에
필요한 파일·모듈·키 인식 상태만 점검한다.
"""
from __future__ import annotations

from dataclasses import dataclass
import importlib
import platform
import sys
from typing import Iterable, List

from ..security.api_keys import key_status_label, load_api_key_map
from ..security.sanitizer import anonymize_path, redact_text
from ..utils.paths import app_base_dir, candidate_dirs, find_app_icon_path, user_cache_dir, user_data_dir
from ..constants import APP_VERSION, SECURITY_PROFILE_NAME, SECURITY_POLICY_VERSION, NETWORK_POLICY, PERSISTENCE_POLICY, EXTERNAL_EXECUTION_POLICY


@dataclass
class DiagnosticItem:
    category: str
    name: str
    status: str
    detail: str = ""

    def to_row(self) -> list[str]:
        return [self.category, self.name, self.status, self.detail]


class RuntimeDiagnosticsService:
    """Sunrise Finder 실행/배포 전 로컬 진단."""

    MODULES = [
        "PySide6",
        "PySide6.QtCore",
        "PySide6.QtGui",
        "PySide6.QtWidgets",
        "PySide6.QtWebEngineWidgets",
        "PySide6.QtWebChannel",
        "requests",
        "openpyxl",
        "pyproj",
        "certifi",
    ]

    REQUIRED_FILES = [
        "main.py",
        "requirements.txt",
        "Sunrise_Finder.ico",
        "assets/Sunrise_Finder.ico",
        "sunrise_finder/web/map.html",
        "sunrise_finder/web/map.js",
        "sunrise_finder/web/map_contracts.js",
        "sunrise_finder/web/map.css",
        "sunrise_finder/db/schema.sql",
        "sunrise_finder/db/migrations/001_core_indexes.sql",
        "sunrise_finder/db/migrations/002_photo_linking_cache.sql",
    ]

    BUILD_FILES = [
        "BUILD_Sunrise_Finder.bat",
        "tools/build_release_onedir_cmd.py",
        "build/Sunrise_Finder_v2_2_0_version_info.txt",
        "native/CMakeLists.txt",
        "tools/build_native.py",
    ]


    @staticmethod
    def run() -> List[DiagnosticItem]:
        rows: List[DiagnosticItem] = []
        base = app_base_dir()
        rows.append(DiagnosticItem("환경", "Python", "확인", sys.version.replace("\n", " ")))
        rows.append(DiagnosticItem("환경", "Platform", "확인", platform.platform()))
        rows.append(DiagnosticItem("환경", "실행폴더", "확인", anonymize_path(base)))
        rows.append(DiagnosticItem("환경", "frozen/EXE", "예" if getattr(sys, "frozen", False) else "아니오", f"_MEIPASS={getattr(sys, '_MEIPASS', '') or '-'}"))
        rows.append(DiagnosticItem("환경", "사용자 데이터", "확인", anonymize_path(user_data_dir())))
        rows.append(DiagnosticItem("환경", "썸네일 캐시", "확인", anonymize_path(user_cache_dir() / "photo_thumbnails")))
        try:
            from .native_accel import native_available
            rows.append(DiagnosticItem("가속", "C++ native", "OK" if native_available() else "Python fallback", "사진 지문·최근접 거리 계산"))
        except Exception as exc:
            rows.append(DiagnosticItem("가속", "C++ native", "오류", str(exc)))
        rows.append(DiagnosticItem("보안정책", "앱 버전", "확인", APP_VERSION))
        rows.append(DiagnosticItem("보안정책", "정책 프로필", "확인", f"{SECURITY_POLICY_VERSION} / {SECURITY_PROFILE_NAME}"))
        rows.append(DiagnosticItem("보안정책", "네트워크", "확인", NETWORK_POLICY))
        rows.append(DiagnosticItem("보안정책", "상주/자동실행", "확인", PERSISTENCE_POLICY))
        rows.append(DiagnosticItem("보안정책", "외부 실행", "확인", EXTERNAL_EXECUTION_POLICY))

        for mod in RuntimeDiagnosticsService.MODULES:
            try:
                m = importlib.import_module(mod)
                ver = getattr(m, "__version__", "") or getattr(getattr(m, "QtCore", None), "__version__", "")
                rows.append(DiagnosticItem("모듈", mod, "OK", str(ver or "import 성공")))
            except Exception as exc:
                rows.append(DiagnosticItem("모듈", mod, "누락/오류", str(exc)))

        for rel in RuntimeDiagnosticsService.REQUIRED_FILES:
            p = base / rel
            rows.append(DiagnosticItem("파일", rel, "OK" if p.exists() else "없음", anonymize_path(p)))
        for rel in RuntimeDiagnosticsService.BUILD_FILES:
            p = base / rel
            rows.append(DiagnosticItem("빌드파일", rel, "OK" if p.exists() else "없음", anonymize_path(p)))

        icon = find_app_icon_path()
        rows.append(DiagnosticItem("리소스", "앱 아이콘", "OK" if icon else "없음", anonymize_path(icon or "아이콘 파일을 찾지 못했습니다.")))
        rows.append(DiagnosticItem("리소스", "리소스 후보폴더", "확인", " | ".join(anonymize_path(x) for x in candidate_dirs()[:8])))

        keys, files = load_api_key_map()
        for key_name, val in keys.items():
            rows.append(DiagnosticItem("API키", key_name, key_status_label(val), "원문·일부문자 표시 안 함"))
        rows.append(DiagnosticItem("API키", "키 파일", "확인" if files else "없음", "인식된 키 파일 수: " + str(len(files))))
        return rows

    @staticmethod
    def to_html(rows: Iterable[DiagnosticItem]) -> str:
        def esc(v: object) -> str:
            return redact_text(str(v)).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

        body = []
        for row in rows:
            cls = "ok" if row.status in {"OK", "확인", "예", "인식됨"} else "warn"
            body.append(f"<tr class='{cls}'><td>{esc(row.category)}</td><td>{esc(row.name)}</td><td>{esc(row.status)}</td><td>{esc(row.detail)}</td></tr>")
        return """
        <style>
          table{border-collapse:collapse;width:100%;font-size:12px;}
          th,td{border:1px solid #d1d5db;padding:5px;vertical-align:top;}
          th{background:#0f172a;color:white;}
          tr.ok td:nth-child(3){color:#166534;font-weight:bold;}
          tr.warn td:nth-child(3){color:#b91c1c;font-weight:bold;}
        </style>
        <h3>Sunrise Finder 실행환경 진단</h3>
        <p>외부 API를 호출하지 않고, 로컬 파일·모듈·API 키 인식 상태만 확인합니다.</p>
        <table><thead><tr><th>구분</th><th>항목</th><th>상태</th><th>상세</th></tr></thead><tbody>
        """ + "\n".join(body) + "</tbody></table>"

    @staticmethod
    def to_text(rows: Iterable[DiagnosticItem]) -> str:
        lines = [f"Sunrise Finder v{APP_VERSION} runtime diagnostics", ""]
        for row in rows:
            lines.append(redact_text(f"[{row.category}] {row.name}: {row.status} - {row.detail}"))
        return "\n".join(lines)
