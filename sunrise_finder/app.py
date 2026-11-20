# -*- coding: utf-8 -*-
"""애플리케이션 실행 진입점."""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from .constants import APP_NAME, APP_VERSION
from .services.app_settings_service import AppSettingsService
from .services.logging_service import configure_logging, get_logger
from .ui.main_window import MainWindow
from .ui.theme import sunrise_finder_stylesheet
from .utils.paths import load_app_icon


def _run_packaged_self_test(report_path: str) -> bool:
    """Run an offline frozen-runtime dependency and resource check.

    This hook is enabled only by the build script through
    ``SF_PACKAGED_SELF_TEST_REPORT``. It never performs external API calls and
    does not read the private API-key sidecar.
    """
    checks: list[dict[str, object]] = []

    def check(name: str, action) -> None:
        try:
            detail = action()
            checks.append({"name": name, "passed": True, "detail": str(detail or "OK")})
        except Exception as exc:  # build report must preserve the concrete failure
            checks.append({"name": name, "passed": False, "detail": f"{type(exc).__name__}: {exc}"})

    check("requests", lambda: __import__("requests").__version__)
    check("certifi", lambda: Path(__import__("certifi").where()).is_file())
    check("openpyxl", lambda: __import__("openpyxl").__version__)

    def spatial_runtime() -> str:
        import numpy as np
        import pyogrio
        from pyogrio import raw as pyogrio_raw
        from pyproj import Transformer
        from shapely import from_wkb, to_wkb
        from shapely.geometry import Point

        lon, lat = Transformer.from_crs("EPSG:5179", "EPSG:4326", always_xy=True).transform(953901.1653, 1952032.0809)
        if not (120.0 <= lon <= 135.0 and 30.0 <= lat <= 40.0):
            raise RuntimeError("pyproj coordinate transform is outside Korea bounds")
        drivers = pyogrio.list_drivers()
        if "GPKG" not in drivers:
            raise RuntimeError("GDAL GPKG driver is unavailable")
        with TemporaryDirectory(prefix="sf_spatial_smoke_") as temp_dir:
            gpkg = Path(temp_dir) / "smoke.gpkg"
            geometries = np.array([to_wkb(Point(127.0, 37.5))], dtype=object)
            fields = np.array(["name"], dtype=object)
            field_data = [np.array(["smoke"], dtype=object)]
            pyogrio_raw.write(
                gpkg,
                geometries,
                field_data,
                fields,
                driver="GPKG",
                geometry_type="Point",
                crs="EPSG:4326",
            )
            metadata, _fids, raw_geometries, values = pyogrio_raw.read(
                gpkg, return_fids=True, force_2d=True
            )
            if len(raw_geometries) != 1 or from_wkb(raw_geometries[0]).geom_type != "Point":
                raise RuntimeError("pyogrio GPKG round-trip geometry mismatch")
            if not values or str(values[0][0]) != "smoke":
                raise RuntimeError("pyogrio GPKG round-trip attribute mismatch")
            if str(metadata.get("crs") or "").upper() != "EPSG:4326":
                raise RuntimeError("pyogrio GPKG CRS mismatch")
        return f"pyproj+shapely+pyogrio {pyogrio.__version__} GPKG round-trip"

    check("spatial_runtime", spatial_runtime)

    def bundled_resources() -> str:
        root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))
        required = [
            root / "assets",
            root / "sunrise_finder" / "web",
            root / "sunrise_finder" / "db" / "schema.sql",
            root / "sunrise_finder" / "db" / "migrations",
        ]
        missing = [str(path.relative_to(root)) for path in required if not path.exists()]
        if missing:
            raise FileNotFoundError(", ".join(missing))
        return "assets, web, schema, migrations"

    check("bundled_resources", bundled_resources)
    payload = {
        "product": APP_NAME,
        "version": APP_VERSION,
        "frozen": bool(getattr(sys, "frozen", False)),
        "python": sys.version.split()[0],
        "created_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "passed": all(bool(item["passed"]) for item in checks),
        "checks": checks,
    }
    destination = Path(report_path).expanduser().resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return bool(payload["passed"])


def main() -> None:
    log_path = configure_logging()
    get_logger("app").info("Sunrise Finder starting; log=%s", log_path)
    self_test_report = os.environ.get("SF_PACKAGED_SELF_TEST_REPORT", "").strip()
    if self_test_report:
        if not _run_packaged_self_test(self_test_report):
            raise SystemExit(41)
        # The packaged-smoke process must validate the frozen runtime and then
        # terminate without constructing the normal GUI event loop. Otherwise a
        # healthy desktop application remains open and is misclassified as a
        # build timeout. This flag is set only by the CMD/Python build driver.
        if os.environ.get("SF_PACKAGED_SELF_TEST_ONLY", "").strip() == "1":
            return

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setWindowIcon(load_app_icon())
    app.setStyleSheet(sunrise_finder_stylesheet(compact=AppSettingsService.load().compact_ui))
    window = MainWindow()
    window.show()
    auto_exit_ms = int(os.environ.get("SF_AUTO_EXIT_MS", "0") or 0)
    if auto_exit_ms > 0:
        QTimer.singleShot(max(50, auto_exit_ms), app.quit)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
