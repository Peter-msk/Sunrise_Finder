# -*- coding: utf-8 -*-
"""실행형 단일 EXE 사용자 승인 자동교체 보조.

Sunrise Cleaner 방식과 동일한 흐름을 따른다.

1. 사용자가 업데이트 진행을 명시 승인한다.
2. 새 EXE를 다운로드하고 SHA256 검증을 통과한다.
3. 임시 교체 CMD를 생성한다.
4. 현재 실행 중인 원본 EXE가 종료될 때까지 기다린다.
5. 원본 EXE를 임시 old 파일로 이동한다.
6. 새 EXE를 원본 EXE 경로로 이동한다.
7. 새 EXE를 실행한다.
8. old 파일, 다운로드 잔여 파일, 임시 CMD를 삭제한다.

영구 updater.exe는 배포하지 않는다. 임시 CMD는 업데이트 순간에만 생성된다.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Sequence


class ReplacementError(RuntimeError):
    pass


def is_frozen_executable() -> bool:
    return bool(getattr(sys, "frozen", False))


def current_executable_path() -> Path:
    return Path(sys.executable).resolve()


def _quote_cmd(value: str) -> str:
    safe = str(value).replace('"', '').replace('%', '%%')
    return '"' + safe + '"'


def create_replacement_cmd(current_exe: Path, new_exe: Path, app_args: Sequence[str] | None = None) -> Path:
    current_exe = Path(current_exe).resolve()
    new_exe = Path(new_exe).resolve()
    if not current_exe.exists():
        raise ReplacementError(f"기존 실행파일을 찾을 수 없습니다: {current_exe}")
    if not new_exe.exists():
        raise ReplacementError(f"새 실행파일을 찾을 수 없습니다: {new_exe}")
    if current_exe.suffix.lower() != ".exe" or new_exe.suffix.lower() != ".exe":
        raise ReplacementError("단일 EXE 교체에는 .exe 파일만 사용할 수 있습니다.")

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    helper_dir = Path(tempfile.gettempdir()) / "Sunrise_Finder_Update"
    helper_dir.mkdir(parents=True, exist_ok=True)
    helper = helper_dir / f"Sunrise_Finder_replace_{stamp}.cmd"
    old_exe = current_exe.with_name(f"{current_exe.stem}.old_update_{stamp}{current_exe.suffix}")
    new_download_partial = new_exe.with_suffix(new_exe.suffix + ".download")
    args_text = " ".join(_quote_cmd(a) for a in (app_args or []))
    pid = os.getpid()

    # Windows 배치 스크립트는 원본 EXE가 종료된 뒤에만 파일 교체를 수행한다.
    # 교체 실패 시 old 파일을 원래 이름으로 복원하고, 성공 시 old 파일을 삭제한다.
    content = f"""@echo off
setlocal EnableExtensions
chcp 65001 >nul

set "SUNRISE_PID={pid}"
set "CURRENT_EXE={str(current_exe).replace('%', '%%')}"
set "NEW_EXE={str(new_exe).replace('%', '%%')}"
set "OLD_EXE={str(old_exe).replace('%', '%%')}"
set "NEW_PARTIAL={str(new_download_partial).replace('%', '%%')}"

echo Sunrise Finder 업데이트 교체 작업을 시작합니다.
echo 기존 프로그램 종료를 기다리는 중입니다. PID=%SUNRISE_PID%

:wait_process
tasklist /FI "PID eq %SUNRISE_PID%" | find "%SUNRISE_PID%" >nul
if %ERRORLEVEL%==0 (
  timeout /t 1 /nobreak >nul
  goto wait_process
)

echo 기존 실행파일을 임시 old 파일로 이동합니다.
if exist "%OLD_EXE%" del /F /Q "%OLD_EXE%" >nul 2>nul
set /A MOVE_TRY=0
:move_retry
set /A MOVE_TRY+=1
move /Y "%CURRENT_EXE%" "%OLD_EXE%" >nul 2>nul
if not errorlevel 1 goto move_ok
if %MOVE_TRY% GEQ 12 (
  echo 기존 실행파일을 이동하지 못했습니다. 업데이트를 중단합니다.
  pause
  exit /b 1
)
timeout /t 1 /nobreak >nul
goto move_retry
:move_ok

echo 새 실행파일을 원래 실행파일 경로로 교체합니다.
set /A INSTALL_TRY=0
:install_retry
set /A INSTALL_TRY+=1
move /Y "%NEW_EXE%" "%CURRENT_EXE%" >nul 2>nul
if not errorlevel 1 goto install_ok
if %INSTALL_TRY% GEQ 12 (
  echo 새 실행파일 교체에 실패했습니다. 기존 실행파일을 복원합니다.
  move /Y "%OLD_EXE%" "%CURRENT_EXE%" >nul
  pause
  exit /b 1
)
timeout /t 1 /nobreak >nul
goto install_retry
:install_ok

echo 새 버전을 실행합니다.
start "" "%CURRENT_EXE%" {args_text}

echo 기존 old 실행파일과 임시 다운로드 파일을 삭제합니다.
del /F /Q "%OLD_EXE%" >nul 2>nul
if exist "%NEW_PARTIAL%" del /F /Q "%NEW_PARTIAL%" >nul 2>nul

echo 임시 업데이트 보조 파일을 정리합니다.
(
  timeout /t 1 /nobreak >nul
  del /F /Q "%~f0" >nul 2>nul
) & exit /b 0
"""
    helper.write_text(content, encoding="utf-8-sig")
    return helper


def launch_replacement_and_exit(current_exe: Path, new_exe: Path, app_args: Sequence[str] | None = None) -> Path:
    if not sys.platform.startswith("win"):
        raise ReplacementError("실행형 자동교체는 Windows EXE 배포에서만 지원합니다.")
    helper = create_replacement_cmd(current_exe, new_exe, app_args)
    subprocess.Popen(["cmd.exe", "/c", str(helper)], close_fds=True)
    return helper
