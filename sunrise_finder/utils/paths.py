# -*- coding: utf-8 -*-
"""경로, 아이콘, 폴더 열기 등 리소스 유틸."""
from __future__ import annotations

import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import List, Optional


from ..constants import APP_ICON_ICO_FILENAME, APP_ICON_PNG_FILENAME


def app_base_dir() -> Path:
    """EXE 또는 실행 스크립트 기준 폴더 반환."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    if sys.argv and sys.argv[0]:
        return Path(sys.argv[0]).resolve().parent
    return Path(__file__).resolve().parents[2]


def candidate_dirs() -> List[Path]:
    base = app_base_dir()
    dirs = [base, base / "assets", base.parent, base.parent / "assets", Path.cwd(), Path.cwd() / "assets"]
    meipass = getattr(sys, "_MEIPASS", "")
    if meipass:
        dirs.insert(0, Path(meipass))
        dirs.insert(1, Path(meipass) / "assets")
    unique: List[Path] = []
    for d in dirs:
        try:
            d = d.resolve()
        except Exception:
            pass
        if d not in unique:
            unique.append(d)
    return unique


def find_app_icon_path() -> Optional[Path]:
    names = [
        APP_ICON_ICO_FILENAME,
        APP_ICON_PNG_FILENAME,
        "Sunrise_Finder_icon.png",
        "sunrise_finder_지도와_탐색_아이콘.ico",
        "sunrise_finder_지도와_탐색_아이콘.png",
        "SF.ico",
        "SF.png",
    ]
    for folder in candidate_dirs():
        for name in names:
            path = folder / name
            if path.exists() and path.is_file():
                return path
    return None


def load_app_icon():
    """QIcon을 지연 로딩한다.

    API 키 로딩이나 보조자료 탐색처럼 GUI가 필요 없는 모듈이 PySide6에
    불필요하게 의존하지 않도록 이 함수 안에서만 QIcon을 가져온다.
    """
    from PySide6.QtGui import QIcon

    icon_path = find_app_icon_path()
    if icon_path:
        return QIcon(str(icon_path))
    return QIcon()


def open_folder(path: Path) -> None:
    """결과 폴더를 연다.

    AhnLab/V3 및 공통 보안정책 기준으로 shell=True/os.system 문자열 실행을
    사용하지 않고, 플랫폼별 명령을 인자 배열로만 호출한다.
    """
    folder = path if path.is_dir() else path.parent
    try:
        if sys.platform.startswith("win"):
            os.startfile(str(folder))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.run(["open", str(folder)], check=False)
        else:
            subprocess.run(["xdg-open", str(folder)], check=False)
    except Exception:
        pass



def user_data_dir() -> Path:
    """Return a writable per-user application data directory."""
    if sys.platform.startswith("win"):
        root = Path(os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") or Path.home())
        path = root / "Sunrise Group" / "Sunrise Finder"
    elif sys.platform == "darwin":
        path = Path.home() / "Library" / "Application Support" / "Sunrise Finder"
    else:
        path = Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share")) / "sunrise-finder"
    path.mkdir(parents=True, exist_ok=True)
    return path


def user_cache_dir() -> Path:
    """Return a writable per-user cache directory."""
    if sys.platform.startswith("win"):
        root = Path(os.environ.get("LOCALAPPDATA") or Path.home())
        path = root / "Sunrise Group" / "Sunrise Finder" / "cache"
    elif sys.platform == "darwin":
        path = Path.home() / "Library" / "Caches" / "Sunrise Finder"
    else:
        path = Path(os.environ.get("XDG_CACHE_HOME") or (Path.home() / ".cache")) / "sunrise-finder"
    path.mkdir(parents=True, exist_ok=True)
    return path

def now_file_stamp() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S")
