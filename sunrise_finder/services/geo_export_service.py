# -*- coding: utf-8 -*-
"""지도 마커·경로를 GIS 표준 포맷(GeoJSON/KML)으로 내보낸다.

현장조사 실무에서는 확정된 지점과 팀별 경로를 QGIS, 구글 어스,
스마트폰 GPS 앱(OruxMaps 등)으로 반출해 현장에서 활용한다. 기존 CSV만으로는
매번 수동 변환이 필요하므로, 좌표를 그대로 쓸 수 있는 두 표준 포맷을 제공한다.

좌표 규약: 프로그램 내부 x=경도(lon), y=위도(lat).
- GeoJSON/KML 모두 (경도, 위도) 순서를 사용한다.
- RoutePlan.path_coordinates 는 이미 [lon, lat] 배열이므로 그대로 사용한다.
"""
from __future__ import annotations

import json
import xml.sax.saxutils as sax
from pathlib import Path
from typing import Any, Iterable, List, Optional, Tuple

from ..models import MapMarker, OverlayLayer, RoutePlan

# 팀별 색상(구글 어스 KML: aabbggrr 순서, GeoJSON: #rrggbb).
_TEAM_HEX = {
    "1팀": "e6194b",
    "2팀": "3cb44b",
    "3팀": "4363d8",
}
_DEFAULT_HEX = "808080"


def _team_hex(team: str) -> str:
    return _TEAM_HEX.get(str(team or "").strip(), _DEFAULT_HEX)


def _kml_color(hex_rgb: str, alpha: str = "ff") -> str:
    """#rrggbb → KML aabbggrr."""
    h = hex_rgb.lstrip("#")
    if len(h) != 6:
        h = _DEFAULT_HEX
    rr, gg, bb = h[0:2], h[2:4], h[4:6]
    return f"{alpha}{bb}{gg}{rr}"


def _xy(obj: Any) -> Optional[Tuple[float, float]]:
    try:
        if obj.x in (None, "") or obj.y in (None, ""):
            return None
        return float(obj.x), float(obj.y)
    except Exception:
        return None


def _visible_markers(markers: Iterable[MapMarker]) -> List[MapMarker]:
    return [m for m in markers if m.visible and m.role != "제외" and _xy(m)]


# ---------------------------------------------------------------------------
# GeoJSON
# ---------------------------------------------------------------------------
def build_geojson(markers: Iterable[MapMarker], routes: Iterable[RoutePlan], overlays: Iterable[OverlayLayer] = ()) -> dict:
    features: List[dict] = []
    for m in _visible_markers(markers):
        lon, lat = _xy(m)  # type: ignore[misc]
        features.append({
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [lon, lat]},
            "properties": {
                "point_id": m.point_id,
                "name": m.name,
                "address": m.address,
                "role": m.role,
                "team": m.team,
                "memo": m.memo,
                "marker-color": "#" + _team_hex(m.team),
            },
        })
    for r in routes:
        coords = [[float(p[0]), float(p[1])] for p in (r.path_coordinates or []) if isinstance(p, (list, tuple)) and len(p) >= 2]
        if len(coords) < 2:
            continue
        features.append({
            "type": "Feature",
            "geometry": {"type": "LineString", "coordinates": coords},
            "properties": {
                "route_id": r.route_id,
                "team": r.team,
                "route_option": r.route_option,
                "total_distance_m": r.total_distance_m,
                "total_duration_sec": r.total_duration_sec,
                "status": r.status,
                "stroke": "#" + _team_hex(r.team),
            },
        })
    for layer in overlays:
        if not layer.visible:
            continue
        for feature in layer.features:
            coords = feature.get("coordinates") or []
            kind = feature.get("kind")
            if kind == "polygon" and len(coords) >= 3:
                ring = list(coords)
                if ring[0] != ring[-1]:
                    ring.append(ring[0])
                geometry = {"type": "Polygon", "coordinates": [ring]}
            elif kind == "line" and len(coords) >= 2:
                geometry = {"type": "LineString", "coordinates": coords}
            elif kind == "point" and coords:
                geometry = {"type": "Point", "coordinates": coords[0]}
            else:
                continue
            features.append({
                "type": "Feature",
                "geometry": geometry,
                "properties": {
                    "overlay_layer": layer.name,
                    "source_format": layer.source_format,
                    "stroke": layer.color,
                    "fill": layer.color,
                },
            })
    return {"type": "FeatureCollection", "features": features}


def export_geojson(path: Path, markers: Iterable[MapMarker], routes: Iterable[RoutePlan], overlays: Iterable[OverlayLayer] = ()) -> Path:
    path = Path(path)
    if path.suffix.lower() != ".geojson":
        path = path.with_suffix(".geojson")
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = build_geojson(list(markers), list(routes), list(overlays))
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# KML (Google Earth / 모바일 GPS 앱)
# ---------------------------------------------------------------------------
def build_kml(markers: Iterable[MapMarker], routes: Iterable[RoutePlan], document_name: str = "Sunrise Finder 현장조사", overlays: Iterable[OverlayLayer] = ()) -> str:
    markers = _visible_markers(markers)
    routes = list(routes)
    overlays = [layer for layer in overlays if layer.visible]

    teams = sorted({m.team for m in markers} | {r.team for r in routes if (r.path_coordinates or [])})
    style_blocks: List[str] = []
    for team in teams:
        hex_rgb = _team_hex(team)
        style_blocks.append(
            f'<Style id="pt_{sax.escape(team)}">'
            f'<IconStyle><color>{_kml_color(hex_rgb)}</color><scale>1.1</scale></IconStyle>'
            f'<LabelStyle><scale>0.9</scale></LabelStyle></Style>'
            f'<Style id="ln_{sax.escape(team)}">'
            f'<LineStyle><color>{_kml_color(hex_rgb)}</color><width>4</width></LineStyle></Style>'
        )
    for idx, layer in enumerate(overlays):
        style_blocks.append(
            f'<Style id="ov_{idx}">'
            f'<LineStyle><color>{_kml_color(layer.color)}</color><width>3</width></LineStyle>'
            f'<PolyStyle><color>{_kml_color(layer.color, "4d")}</color></PolyStyle></Style>'
        )

    placemarks: List[str] = []
    # 팀별 폴더로 묶어 GIS/구글어스에서 토글하기 쉽게 한다.
    for team in teams:
        team_marks: List[str] = []
        for m in markers:
            if m.team != team:
                continue
            lon, lat = _xy(m)  # type: ignore[misc]
            desc = sax.escape(f"역할:{m.role} / 주소:{m.address} / 메모:{m.memo}")
            team_marks.append(
                f'<Placemark><name>{sax.escape(m.name or str(m.point_id))}</name>'
                f'<description>{desc}</description>'
                f'<styleUrl>#pt_{sax.escape(team)}</styleUrl>'
                f'<Point><coordinates>{lon},{lat},0</coordinates></Point></Placemark>'
            )
        for r in routes:
            if r.team != team:
                continue
            coords = [p for p in (r.path_coordinates or []) if isinstance(p, (list, tuple)) and len(p) >= 2]
            if len(coords) < 2:
                continue
            coord_text = " ".join(f"{float(p[0])},{float(p[1])},0" for p in coords)
            team_marks.append(
                f'<Placemark><name>{sax.escape(r.route_id)}</name>'
                f'<description>{sax.escape(f"옵션:{r.route_option} / 거리:{r.total_distance_m}m / 상태:{r.status}")}</description>'
                f'<styleUrl>#ln_{sax.escape(team)}</styleUrl>'
                f'<LineString><tessellate>1</tessellate><coordinates>{coord_text}</coordinates></LineString></Placemark>'
            )
        if team_marks:
            placemarks.append(f'<Folder><name>{sax.escape(team)}</name>{"".join(team_marks)}</Folder>')

    overlay_marks: List[str] = []
    for idx, layer in enumerate(overlays):
        for feature in layer.features:
            coords = feature.get("coordinates") or []
            kind = feature.get("kind")
            if kind == "polygon" and len(coords) >= 3:
                ring = list(coords)
                if ring[0] != ring[-1]:
                    ring.append(ring[0])
                coord_text = " ".join(f"{float(p[0])},{float(p[1])},0" for p in ring)
                geom = f'<Polygon><outerBoundaryIs><LinearRing><coordinates>{coord_text}</coordinates></LinearRing></outerBoundaryIs></Polygon>'
            elif kind == "line" and len(coords) >= 2:
                coord_text = " ".join(f"{float(p[0])},{float(p[1])},0" for p in coords)
                geom = f'<LineString><tessellate>1</tessellate><coordinates>{coord_text}</coordinates></LineString>'
            elif kind == "point" and coords:
                lon, lat = coords[0]
                geom = f'<Point><coordinates>{lon},{lat},0</coordinates></Point>'
            else:
                continue
            overlay_marks.append(
                f'<Placemark><name>{sax.escape(layer.name)}</name>'
                f'<styleUrl>#ov_{idx}</styleUrl>{geom}</Placemark>'
            )
    if overlay_marks:
        placemarks.append(f'<Folder><name>사업구간 오버레이</name>{"".join(overlay_marks)}</Folder>')

    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<kml xmlns="http://www.opengis.net/kml/2.2"><Document>'
        f'<name>{sax.escape(document_name)}</name>'
        f'{"".join(style_blocks)}'
        f'{"".join(placemarks)}'
        '</Document></kml>'
    )


def export_kml(path: Path, markers: Iterable[MapMarker], routes: Iterable[RoutePlan], document_name: str = "Sunrise Finder 현장조사", overlays: Iterable[OverlayLayer] = ()) -> Path:
    path = Path(path)
    if path.suffix.lower() != ".kml":
        path = path.with_suffix(".kml")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(build_kml(list(markers), list(routes), document_name, list(overlays)), encoding="utf-8")
    return path
