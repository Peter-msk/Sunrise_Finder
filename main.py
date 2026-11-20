# -*- coding: utf-8 -*-
"""Sunrise Finder 실행 파일.

모든 실제 기능은 sunrise_finder 패키지로 분리되어 있습니다.
소스 실행 시 필수 패키지가 누락되면 설치 방법을 명확히 안내합니다.
"""
from __future__ import annotations



def _print_dependency_help(exc: ModuleNotFoundError) -> None:
    missing = getattr(exc, "name", None) or str(exc)
    print("\n[Sunrise Finder 실행환경 오류]")
    print(f"필수 Python 모듈을 찾지 못했습니다: {missing}")
    print("이 ZIP은 Windows 빌드 준비 소스이므로 최초 1회 의존성 설치가 필요합니다.")
    print("\n권장 방법:")
    print("  1. FIRST_RUN_SETUP_AND_START.bat 실행")
    print("\n명령 프롬프트 방법:")
    print(r"  py -3.12 -m pip install -r requirements.txt")
    print(r"  py -3.12 main.py")
    print("\n주의: 'py main.py'는 다른 Python 버전을 선택할 수 있으므로 사용하지 마십시오.")


def main_entry() -> int:
    try:
        from sunrise_finder.app import main as app_main
    except ModuleNotFoundError as exc:
        _print_dependency_help(exc)
        return 2
    app_main()
    return 0


if __name__ == "__main__":
    raise SystemExit(main_entry())
