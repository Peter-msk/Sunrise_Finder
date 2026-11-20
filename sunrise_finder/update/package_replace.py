# -*- coding: utf-8 -*-
"""실행형 onedir ZIP 사용자 승인 자동교체 지원.

영구 updater.exe를 배포하지 않는다. 업데이트 시점에만 임시 CMD를 생성하며,
현재 프로그램이 종료된 뒤 기존 폴더를 백업하고 검증된 새 폴더로 교체한다.
"""
from __future__ import annotations

import os
import json
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Iterable


class PackageReplacementError(RuntimeError):
    pass


PRESERVE_ROOT_NAMES = (
    "api_key.txt",
    "Sunrise_Finder_user_settings.json",
    "user_config",
    "projects",
    "recent_projects",
)


@dataclass(frozen=True)
class PreparedPortablePackage:
    archive_path: Path
    stage_root: Path
    payload_dir: Path
    current_dir: Path
    executable_name: str

    @property
    def new_executable(self) -> Path:
        return self.payload_dir / self.executable_name


def _safe_member_path(name: str) -> PurePosixPath:
    value = str(name or "").replace("\\", "/")
    path = PurePosixPath(value)
    if not value or path.is_absolute() or any(part in {"", ".", ".."} for part in path.parts):
        raise PackageReplacementError(f"안전하지 않은 ZIP 경로가 포함되어 있습니다: {name}")
    return path


def _is_symlink(info: zipfile.ZipInfo) -> bool:
    mode = (info.external_attr >> 16) & 0xFFFF
    return stat.S_ISLNK(mode)


def validate_portable_zip(
    archive_path: Path,
    executable_name: str = "Sunrise Finder.exe",
    *,
    expected_app_id: str = "sunrise_finder",
    expected_version: str = "",
) -> list[str]:
    archive_path = Path(archive_path)
    if not archive_path.is_file():
        raise PackageReplacementError("업데이트 ZIP 파일을 찾을 수 없습니다.")
    if not zipfile.is_zipfile(archive_path):
        raise PackageReplacementError("다운로드 파일이 올바른 ZIP 패키지가 아닙니다.")
    names: list[str] = []
    total_uncompressed = 0
    package_info: dict[str, object] | None = None
    with zipfile.ZipFile(archive_path) as archive:
        infos = archive.infolist()
        if len(infos) > 20000:
            raise PackageReplacementError("업데이트 ZIP의 파일 수가 비정상적으로 많습니다.")
        for info in infos:
            path = _safe_member_path(info.filename)
            if _is_symlink(info):
                raise PackageReplacementError("업데이트 ZIP에 심볼릭 링크가 포함되어 있습니다.")
            total_uncompressed += max(0, int(info.file_size))
            if total_uncompressed > 8 * 1024 * 1024 * 1024:
                raise PackageReplacementError("업데이트 ZIP의 압축 해제 크기가 비정상적으로 큽니다.")
            if info.compress_size > 0 and info.file_size > 512 * 1024 * 1024 and info.file_size / info.compress_size > 2000:
                raise PackageReplacementError("업데이트 ZIP의 압축률이 비정상적입니다.")
            names.append(path.as_posix())
        roots = {PurePosixPath(name).parts[0] for name in names if PurePosixPath(name).parts}
        if len(roots) != 1:
            raise PackageReplacementError("onedir ZIP은 단일 최상위 폴더만 포함해야 합니다.")
        root_name = next(iter(roots))
        info_name = f"{root_name}/package_info.json"
        try:
            package_info = json.loads(archive.read(info_name).decode("utf-8"))
        except KeyError as exc:
            raise PackageReplacementError("업데이트 ZIP에 package_info.json이 없습니다.") from exc
        except Exception as exc:
            raise PackageReplacementError("package_info.json을 읽을 수 없습니다.") from exc
    lowered = {name.lower() for name in names}
    if any(name.endswith("/api_key.txt") or name == "api_key.txt" for name in lowered):
        raise PackageReplacementError("배포 ZIP에는 API 키 파일을 포함할 수 없습니다.")
    if not any(PurePosixPath(name).name.lower() == executable_name.lower() for name in names):
        raise PackageReplacementError(f"업데이트 ZIP에서 {executable_name}를 찾을 수 없습니다.")
    if not isinstance(package_info, dict):
        raise PackageReplacementError("package_info.json 형식이 올바르지 않습니다.")
    if str(package_info.get("app_id", "")).strip() != expected_app_id:
        raise PackageReplacementError("다른 프로그램의 onedir 패키지입니다.")
    if str(package_info.get("package_kind", "")).strip() != "onedir":
        raise PackageReplacementError("package_info의 package_kind가 onedir이 아닙니다.")
    if str(package_info.get("entry_executable", "")).strip().lower() != executable_name.lower():
        raise PackageReplacementError("package_info의 진입 실행파일이 일치하지 않습니다.")
    package_version = str(package_info.get("version", "")).strip().lstrip("vV")
    if expected_version and package_version != str(expected_version).strip().lstrip("vV"):
        raise PackageReplacementError("package_info 버전이 latest.json과 일치하지 않습니다.")
    return names


def _find_payload_dir(extract_root: Path, executable_name: str) -> Path:
    direct = extract_root / executable_name
    if direct.is_file():
        return extract_root
    matches = [p for p in extract_root.rglob(executable_name) if p.is_file()]
    if len(matches) != 1:
        raise PackageReplacementError("업데이트 패키지의 실행파일 위치를 확정할 수 없습니다.")
    payload_dir = matches[0].parent
    # 실행파일이 과도하게 깊은 임의 경로에 들어간 패키지는 교체 대상에서 제외한다.
    if len(payload_dir.relative_to(extract_root).parts) > 1:
        raise PackageReplacementError("업데이트 패키지 폴더 구조가 표준과 다릅니다.")
    return payload_dir


def prepare_portable_package(
    archive_path: Path,
    current_dir: Path,
    executable_name: str = "Sunrise Finder.exe",
    *,
    expected_version: str = "",
) -> PreparedPortablePackage:
    archive_path = Path(archive_path).resolve()
    current_dir = Path(current_dir).resolve()
    if not current_dir.is_dir():
        raise PackageReplacementError("현재 프로그램 폴더를 찾을 수 없습니다.")
    validate_portable_zip(
        archive_path,
        executable_name,
        expected_app_id="sunrise_finder",
        expected_version=expected_version,
    )

    parent = current_dir.parent
    if not os.access(parent, os.W_OK):
        raise PackageReplacementError("현재 프로그램 폴더의 상위 위치에 쓰기 권한이 없습니다.")
    stage_root = Path(tempfile.mkdtemp(prefix=".Sunrise_Finder_update_stage_", dir=str(parent)))
    try:
        with zipfile.ZipFile(archive_path) as archive:
            archive.extractall(stage_root)
        payload_dir = _find_payload_dir(stage_root, executable_name)
        if not (payload_dir / executable_name).is_file():
            raise PackageReplacementError("새 실행파일을 확인하지 못했습니다.")
        return PreparedPortablePackage(archive_path, stage_root, payload_dir, current_dir, executable_name)
    except Exception:
        shutil.rmtree(stage_root, ignore_errors=True)
        raise


def _cmd_escape(value: Path | str) -> str:
    return str(value).replace(chr(34), "").replace("%", "%%")


def _cmd_set(name: str, value: Path | str) -> str:
    return f'set "{name}={_cmd_escape(value)}"'


def _copy_preserved_commands(names: Iterable[str]) -> str:
    lines: list[str] = ["set PRESERVE_FAIL=0"]
    for name in names:
        safe = _cmd_escape(str(name).replace("/", "\\"))
        lines.extend([
            f'if exist "%BACKUP_DIR%\\{safe}\\" xcopy /E /I /H /Y "%BACKUP_DIR%\\{safe}" "%CURRENT_DIR%\\{safe}" >nul',
            f'if exist "%BACKUP_DIR%\\{safe}" if not exist "%BACKUP_DIR%\\{safe}\\" copy /Y "%BACKUP_DIR%\\{safe}" "%CURRENT_DIR%\\{safe}" >nul',
            f'if exist "%BACKUP_DIR%\\{safe}" if not exist "%CURRENT_DIR%\\{safe}" set PRESERVE_FAIL=1',
        ])
    lines.extend([
        'if "%PRESERVE_FAIL%"=="1" (',
        '  echo 사용자 자료를 보존하지 못해 기존 프로그램을 복원합니다.',
        '  rmdir /S /Q "%CURRENT_DIR%" >nul 2>nul',
        '  move /Y "%BACKUP_DIR%" "%CURRENT_DIR%" >nul',
        '  pause',
        '  exit /b 1',
        ')',
    ])
    return "\n".join(lines)


def create_portable_replacement_cmd(
    prepared: PreparedPortablePackage,
    *,
    app_args: Iterable[str] | None = None,
    preserve_names: Iterable[str] = PRESERVE_ROOT_NAMES,
) -> Path:
    current_dir = prepared.current_dir.resolve()
    payload_dir = prepared.payload_dir.resolve()
    stage_root = prepared.stage_root.resolve()
    if current_dir == payload_dir or current_dir in payload_dir.parents:
        raise PackageReplacementError("업데이트 임시 폴더가 현재 프로그램 폴더와 겹칩니다.")
    if not prepared.new_executable.is_file():
        raise PackageReplacementError("검증된 새 실행파일이 없습니다.")

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    helper_dir = Path(tempfile.gettempdir()) / "Sunrise_Finder_Update"
    helper_dir.mkdir(parents=True, exist_ok=True)
    helper = helper_dir / f"Sunrise_Finder_folder_replace_{stamp}.cmd"
    backup_dir = current_dir.with_name(f"{current_dir.name}.old_update_{stamp}")
    args_text = " ".join(f'"{_cmd_escape(a)}"' for a in (app_args or []))
    preserve_commands = _copy_preserved_commands(preserve_names)

    content = f"""@echo off
setlocal EnableExtensions
chcp 65001 >nul
{_cmd_set('SUNRISE_PID', str(os.getpid()))}
{_cmd_set('CURRENT_DIR', current_dir)}
{_cmd_set('PAYLOAD_DIR', payload_dir)}
{_cmd_set('STAGE_ROOT', stage_root)}
{_cmd_set('BACKUP_DIR', backup_dir)}
{_cmd_set('EXE_NAME', prepared.executable_name)}

:wait_process
tasklist /FI "PID eq %SUNRISE_PID%" | find "%SUNRISE_PID%" >nul
if %ERRORLEVEL%==0 (
  timeout /t 1 /nobreak >nul
  goto wait_process
)
timeout /t 2 /nobreak >nul

if exist "%BACKUP_DIR%" rmdir /S /Q "%BACKUP_DIR%" >nul 2>nul
set /A MOVE_TRY=0
:backup_retry
set /A MOVE_TRY+=1
move /Y "%CURRENT_DIR%" "%BACKUP_DIR%" >nul 2>nul
if not errorlevel 1 goto backup_ok
if %MOVE_TRY% GEQ 12 (
  echo 기존 프로그램 폴더를 백업하지 못했습니다.
  pause
  exit /b 1
)
timeout /t 1 /nobreak >nul
goto backup_retry
:backup_ok

set /A INSTALL_TRY=0
:install_retry
set /A INSTALL_TRY+=1
move /Y "%PAYLOAD_DIR%" "%CURRENT_DIR%" >nul 2>nul
if not errorlevel 1 goto install_ok
if %INSTALL_TRY% GEQ 12 (
  echo 새 프로그램 폴더 교체에 실패했습니다. 기존 폴더를 복원합니다.
  move /Y "%BACKUP_DIR%" "%CURRENT_DIR%" >nul
  pause
  exit /b 1
)
timeout /t 1 /nobreak >nul
goto install_retry
:install_ok

{preserve_commands}

if not exist "%CURRENT_DIR%\\%EXE_NAME%" (
  echo 새 실행파일이 없어 기존 폴더를 복원합니다.
  rmdir /S /Q "%CURRENT_DIR%" >nul 2>nul
  move /Y "%BACKUP_DIR%" "%CURRENT_DIR%" >nul
  pause
  exit /b 1
)

start "" "%CURRENT_DIR%\\%EXE_NAME%" {args_text}
timeout /t 3 /nobreak >nul
rmdir /S /Q "%BACKUP_DIR%" >nul 2>nul
if exist "%STAGE_ROOT%" rmdir /S /Q "%STAGE_ROOT%" >nul 2>nul
del /F /Q "%~f0" >nul 2>nul
exit /b 0
"""
    helper.write_text(content, encoding="utf-8-sig")
    return helper


def launch_portable_replacement(prepared: PreparedPortablePackage, app_args: Iterable[str] | None = None) -> Path:
    if not sys.platform.startswith("win"):
        raise PackageReplacementError("폴더 자동교체는 Windows 실행형에서만 지원합니다.")
    helper = create_portable_replacement_cmd(prepared, app_args=app_args)
    subprocess.Popen(["cmd.exe", "/c", str(helper)], cwd=str(helper.parent), close_fds=True)
    return helper
