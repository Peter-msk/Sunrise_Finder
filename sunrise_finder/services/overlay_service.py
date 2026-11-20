# -*- coding: utf-8 -*-
"""사업구간 등 참고용 지리정보 파일(DXF/KML/KMZ/GeoJSON)을 지도 오버레이로 변환한다.

목적은 "정확한 CAD 렌더링"이 아니라 현장조사 동선을 잡을 때 사업구간 경계를
지도 위에서 눈으로 확인하는 것이다. DXF는 경계선을 구성하는 형상만 다룬다:
LINE/LWPOLYLINE/POLYLINE+VERTEX/CIRCLE/ARC(단순 도형), HATCH(경계path -
사업구간을 채우기만으로 표시한 도면이 실무에서 흔해 지원 필요), BLOCK/INSERT
(경계 심볼을 블록으로 정의해 여러 위치에 삽입하는 경우가 흔해 이동/회전/
스케일 적용 후 확장, 중첩 INSERT도 재귀적으로 확장). TEXT·치수선·스플라인·
타원 경계는 대상에서 제외한다.

좌표계 처리:
- KML/KMZ/GeoJSON은 스펙상 항상 WGS84 경위도이므로 변환이 필요 없다.
- DXF는 좌표계 정보가 파일에 없다. 대표점을 국내 주요 투영좌표계 후보에
  하나씩 대입해 대한민국 경위도 범위에 들어오는 좌표계를 추정하고,
  사용자가 최종 선택/override할 수 있게 후보 목록을 함께 반환한다.
"""
from __future__ import annotations

import json
import math
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
import xml.etree.ElementTree as ET

from ..utils.text import PROJECTED_CRS_CANDIDATES

WGS84_LABEL = "WGS84(경위도, 원본 그대로 사용)"


class OverlayParseError(Exception):
    pass


def _in_korea_bounds(lon: float, lat: float) -> bool:
    return 124 <= lon <= 132 and 33 <= lat <= 39


# ---------------------------------------------------------------------------
# KML / KMZ
# ---------------------------------------------------------------------------
def _local_tag(tag: str) -> str:
    return tag.split("}")[-1] if "}" in tag else tag


def _child(elem, name: str):
    return next((c for c in elem if _local_tag(c.tag) == name), None)


def _parse_kml_coord_text(text: str) -> List[List[float]]:
    coords: List[List[float]] = []
    for token in (text or "").replace("\n", " ").replace("\t", " ").split():
        parts = token.split(",")
        if len(parts) < 2:
            continue
        try:
            lon, lat = float(parts[0]), float(parts[1])
        except Exception:
            continue
        coords.append([lon, lat])
    return coords


def _polygon_outer_ring_coords(polygon_elem) -> Optional[List[List[float]]]:
    outer = _child(polygon_elem, "outerBoundaryIs")
    ring = _child(outer, "LinearRing") if outer is not None else None
    coord_el = _child(ring, "coordinates") if ring is not None else None
    if coord_el is None:
        # 표준 구조가 아니면 첫 coordinates를 그냥 사용(관용적 처리)
        for c in polygon_elem.iter():
            if _local_tag(c.tag) == "coordinates":
                coord_el = c
                break
    if coord_el is None or not coord_el.text:
        return None
    return _parse_kml_coord_text(coord_el.text)


def parse_kml_bytes(data: bytes) -> List[Dict[str, Any]]:
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise OverlayParseError(f"KML XML 파싱 실패: {exc}") from exc

    features: List[Dict[str, Any]] = []
    for placemark in root.iter():
        if _local_tag(placemark.tag) != "Placemark":
            continue
        name_el = _child(placemark, "name")
        name = (name_el.text or "").strip() if name_el is not None else ""
        for geom in placemark.iter():
            tag = _local_tag(geom.tag)
            if tag == "Point":
                coord_el = _child(geom, "coordinates")
                if coord_el is not None and coord_el.text:
                    coords = _parse_kml_coord_text(coord_el.text)
                    if coords:
                        features.append({"kind": "point", "name": name, "coordinates": coords[:1]})
            elif tag == "LineString":
                coord_el = _child(geom, "coordinates")
                if coord_el is not None and coord_el.text:
                    coords = _parse_kml_coord_text(coord_el.text)
                    if len(coords) >= 2:
                        features.append({"kind": "line", "name": name, "coordinates": coords})
            elif tag == "Polygon":
                coords = _polygon_outer_ring_coords(geom)
                if coords and len(coords) >= 3:
                    features.append({"kind": "polygon", "name": name, "coordinates": coords})
    return features


def parse_kml_file(path: Path) -> List[Dict[str, Any]]:
    return parse_kml_bytes(Path(path).read_bytes())


def parse_kmz_file(path: Path) -> List[Dict[str, Any]]:
    try:
        with zipfile.ZipFile(path) as archive:
            kml_name = next((n for n in archive.namelist() if n.lower().endswith(".kml")), None)
            if not kml_name:
                raise OverlayParseError("KMZ 안에 .kml 파일이 없습니다.")
            data = archive.read(kml_name)
    except zipfile.BadZipFile as exc:
        raise OverlayParseError(f"KMZ 파일을 열 수 없습니다(손상되었거나 KMZ가 아님): {exc}") from exc
    return parse_kml_bytes(data)


# ---------------------------------------------------------------------------
# GeoJSON
# ---------------------------------------------------------------------------
def parse_geojson_file(path: Path) -> List[Dict[str, Any]]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception as exc:
        raise OverlayParseError(f"GeoJSON 파싱 실패: {exc}") from exc

    gtype = data.get("type")
    if gtype == "FeatureCollection":
        raw_features = data.get("features", []) or []
    elif gtype == "Feature":
        raw_features = [data]
    elif gtype in ("Point", "LineString", "Polygon", "MultiLineString", "MultiPolygon", "MultiPoint"):
        raw_features = [{"type": "Feature", "geometry": data, "properties": {}}]
    else:
        raise OverlayParseError("지원하지 않는 GeoJSON 최상위 type입니다.")

    out: List[Dict[str, Any]] = []
    for feat in raw_features:
        geom = feat.get("geometry") or {}
        gtype = geom.get("type")
        coords = geom.get("coordinates")
        props = feat.get("properties") or {}
        name = str(props.get("name") or props.get("Name") or props.get("NAME") or "")
        if gtype == "Point" and coords:
            out.append({"kind": "point", "name": name, "coordinates": [coords]})
        elif gtype == "MultiPoint" and coords:
            out.append({"kind": "point", "name": name, "coordinates": list(coords)})
        elif gtype == "LineString" and coords:
            out.append({"kind": "line", "name": name, "coordinates": coords})
        elif gtype == "MultiLineString" and coords:
            for line in coords:
                if line:
                    out.append({"kind": "line", "name": name, "coordinates": line})
        elif gtype == "Polygon" and coords:
            if coords and coords[0]:
                out.append({"kind": "polygon", "name": name, "coordinates": coords[0]})
        elif gtype == "MultiPolygon" and coords:
            for poly in coords:
                if poly and poly[0]:
                    out.append({"kind": "polygon", "name": name, "coordinates": poly[0]})
    return out


# ---------------------------------------------------------------------------
# DXF (ASCII) - 경계선 위주 최소 파서
# ---------------------------------------------------------------------------
def _iter_dxf_pairs(lines: List[str]):
    it = iter(lines)
    for code_line in it:
        try:
            value_line = next(it)
        except StopIteration:
            break
        try:
            code = int(code_line.strip())
        except Exception:
            continue
        yield code, value_line.rstrip("\r\n")


def _read_until_next_entity(pairs: List[Tuple[int, str]], i: int) -> Tuple[List[Tuple[int, str]], int]:
    j = i + 1
    body: List[Tuple[int, str]] = []
    while j < len(pairs) and pairs[j][0] != 0:
        body.append(pairs[j])
        j += 1
    return body, j


def _read_line_entity(pairs, i):
    body, j = _read_until_next_entity(pairs, i)
    vals = dict(body)
    try:
        p1 = [float(vals[10]), float(vals[20])]
        p2 = [float(vals[11]), float(vals[21])]
    except Exception:
        return None, j
    return {"kind": "line", "coordinates": [p1, p2]}, j


def _read_lwpolyline_entity(pairs, i):
    body, j = _read_until_next_entity(pairs, i)
    pts: List[List[float]] = []
    closed = False
    cur_x = None
    for code, value in body:
        if code == 70:
            try:
                closed = (int(float(value)) & 1) == 1
            except Exception:
                pass
        elif code == 10:
            try:
                cur_x = float(value)
            except Exception:
                cur_x = None
        elif code == 20 and cur_x is not None:
            try:
                pts.append([cur_x, float(value)])
            except Exception:
                pass
            cur_x = None
    if len(pts) < 2:
        return None, j
    if closed and pts[0] != pts[-1]:
        pts.append(pts[0])
    return {"kind": "polygon" if closed else "line", "coordinates": pts}, j


def _read_polyline_entity(pairs, i):
    """구형 POLYLINE + 뒤따르는 VERTEX(...)들, SEQEND로 종료되는 구조."""
    body, j = _read_until_next_entity(pairs, i)
    closed = False
    for code, value in body:
        if code == 70:
            try:
                closed = (int(float(value)) & 1) == 1
            except Exception:
                pass
    pts: List[List[float]] = []
    while j < len(pairs) and pairs[j][0] == 0 and pairs[j][1].strip().upper() == "VERTEX":
        vbody, j = _read_until_next_entity(pairs, j)
        vvals = dict(vbody)
        try:
            pts.append([float(vvals[10]), float(vvals[20])])
        except Exception:
            pass
    if j < len(pairs) and pairs[j][0] == 0 and pairs[j][1].strip().upper() == "SEQEND":
        j += 1
    if len(pts) < 2:
        return None, j
    if closed and pts[0] != pts[-1]:
        pts.append(pts[0])
    return {"kind": "polygon" if closed else "line", "coordinates": pts}, j


def _read_circle_entity(pairs, i):
    body, j = _read_until_next_entity(pairs, i)
    vals = dict(body)
    try:
        cx, cy, r = float(vals[10]), float(vals[20]), float(vals[40])
    except Exception:
        return None, j
    steps = 48
    pts = [[cx + r * math.cos(2 * math.pi * k / steps), cy + r * math.sin(2 * math.pi * k / steps)] for k in range(steps + 1)]
    return {"kind": "polygon", "coordinates": pts}, j


def _read_arc_entity(pairs, i):
    body, j = _read_until_next_entity(pairs, i)
    vals = dict(body)
    try:
        cx, cy, r = float(vals[10]), float(vals[20]), float(vals[40])
        a1, a2 = float(vals.get(50, 0.0)), float(vals.get(51, 360.0))
    except Exception:
        return None, j
    if a2 < a1:
        a2 += 360.0
    steps = 24
    pts = [
        [cx + r * math.cos(math.radians(a1 + (a2 - a1) * k / steps)), cy + r * math.sin(math.radians(a1 + (a2 - a1) * k / steps))]
        for k in range(steps + 1)
    ]
    return {"kind": "line", "coordinates": pts}, j


def _read_hatch_entity(pairs, i):
    """HATCH의 경계 루프(들)를 각각 별도 폴리곤 형상으로 추출한다.

    사업구간을 해치 채우기로만 표시한 도면(별도 경계 폴리라인 없이 HATCH의
    경계path만 존재)이 실무에서 흔해서, 폴리라인형 경계path와 line/arc
    edge로 구성된 경계path를 모두 다룬다. ellipse/spline edge는 근사 오차가
    커서 건너뛴다(해당 부분만 누락, 나머지 경계는 그대로 표시).
    """
    body, j = _read_until_next_entity(pairs, i)
    entities: List[Dict[str, Any]] = []
    n = len(body)
    k = 0
    while k < n:
        code, value = body[k]
        if code != 92:
            k += 1
            continue
        try:
            flag = int(float(value))
        except Exception:
            flag = 0
        is_polyline = bool(flag & 2)
        k += 1
        if is_polyline:
            closed = False
            pts: List[List[float]] = []
            while k < n and body[k][0] not in (92, 97, 75):
                c2, v2 = body[k]
                if c2 == 73:
                    closed = str(v2).strip() in ("1", "1.0")
                elif c2 == 10 and k + 1 < n and body[k + 1][0] == 20:
                    try:
                        pts.append([float(v2), float(body[k + 1][1])])
                    except Exception:
                        pass
                    k += 1
                k += 1
            if len(pts) >= 3:
                if closed and pts[0] != pts[-1]:
                    pts.append(pts[0])
                entities.append({"kind": "polygon", "coordinates": pts})
            continue
        # 비폴리라인 경계path: line/arc edge를 이어붙여 하나의 루프로 구성
        pts = []
        while k < n and body[k][0] not in (92, 97, 75):
            c2, v2 = body[k]
            if c2 != 72:
                k += 1
                continue
            try:
                edge_type = int(float(v2))
            except Exception:
                edge_type = 0
            k += 1
            if edge_type == 1:  # line edge: 10,20 시작 / 11,21 끝
                evals: Dict[int, str] = {}
                while k < n and body[k][0] in (10, 20, 11, 21):
                    evals[body[k][0]] = body[k][1]
                    k += 1
                try:
                    x1, y1, x2, y2 = float(evals[10]), float(evals[20]), float(evals[11]), float(evals[21])
                    if not pts:
                        pts.append([x1, y1])
                    pts.append([x2, y2])
                except Exception:
                    pass
            elif edge_type == 2:  # arc edge: 10,20 중심 / 40 반지름 / 50,51 각도
                evals = {}
                while k < n and body[k][0] in (10, 20, 40, 50, 51, 73):
                    evals[body[k][0]] = body[k][1]
                    k += 1
                try:
                    cx, cy, r = float(evals[10]), float(evals[20]), float(evals[40])
                    a1, a2 = float(evals.get(50, 0.0)), float(evals.get(51, 360.0))
                    if a2 < a1:
                        a2 += 360.0
                    steps = 16
                    arc_pts = [
                        [cx + r * math.cos(math.radians(a1 + (a2 - a1) * t / steps)), cy + r * math.sin(math.radians(a1 + (a2 - a1) * t / steps))]
                        for t in range(steps + 1)
                    ]
                    if pts and arc_pts and pts[-1] == arc_pts[0]:
                        pts.extend(arc_pts[1:])
                    else:
                        pts.extend(arc_pts)
                except Exception:
                    pass
            else:
                # ellipse(3)/spline(4) edge는 근사하지 않고 건너뜀
                continue
        if len(pts) >= 3:
            if pts[0] != pts[-1]:
                pts.append(pts[0])
            entities.append({"kind": "polygon", "coordinates": pts})
    return entities, j


def _read_insert_entity(pairs, i):
    """INSERT(블록 삽입)는 좌표를 바로 못 만들고, 나중에 블록 정의로 치환해야 하는
    자리표시자(placeholder)를 반환한다. 실제 좌표 계산은 _expand_inserts에서 한다."""
    body, j = _read_until_next_entity(pairs, i)
    vals = dict(body)
    block_name = str(vals.get(2, "") or "").strip()
    if not block_name:
        return None, j
    try:
        ix, iy = float(vals.get(10, 0) or 0), float(vals.get(20, 0) or 0)
        sx = float(vals.get(41, 1) or 1)
        sy = float(vals.get(42, 1) or 1)
        rot = float(vals.get(50, 0) or 0)
    except Exception:
        return None, j
    return {"kind": "__insert__", "block_name": block_name, "insert": (ix, iy), "scale": (sx, sy), "rotation": rot}, j


_SIMPLE_ENTITY_READERS = {
    "LINE": _read_line_entity,
    "LWPOLYLINE": _read_lwpolyline_entity,
    "POLYLINE": _read_polyline_entity,
    "CIRCLE": _read_circle_entity,
    "ARC": _read_arc_entity,
}


def _parse_entity_stream(pairs: List[Tuple[int, str]]) -> List[Dict[str, Any]]:
    """LINE/LWPOLYLINE/POLYLINE/CIRCLE/ARC/HATCH/INSERT를 파싱한다.

    ENTITIES 섹션과 각 BLOCK 내부 양쪽에서 재사용한다(구조가 동일하기 때문).
    """
    entities: List[Dict[str, Any]] = []
    i = 0
    n = len(pairs)
    while i < n:
        code, value = pairs[i]
        if code != 0:
            i += 1
            continue
        upper = value.strip().upper()
        reader = _SIMPLE_ENTITY_READERS.get(upper)
        if reader:
            entity, i = reader(pairs, i)
            if entity:
                entities.append(entity)
            continue
        if upper == "HATCH":
            hatch_entities, i = _read_hatch_entity(pairs, i)
            entities.extend(hatch_entities)
            continue
        if upper == "INSERT":
            entity, i = _read_insert_entity(pairs, i)
            if entity:
                entities.append(entity)
            continue
        # TEXT/MTEXT/DIMENSION/SPLINE 등 경계선 목적과 무관한 엔티티는 건너뜀
        _, i = _read_until_next_entity(pairs, i)
    return entities


def _parse_dxf_sections(pairs: List[Tuple[int, str]]) -> List[Tuple[str, List[Tuple[int, str]]]]:
    sections: List[Tuple[str, List[Tuple[int, str]]]] = []
    i = 0
    n = len(pairs)
    while i < n:
        code, value = pairs[i]
        if code == 0 and value.strip().upper() == "SECTION" and i + 1 < n and pairs[i + 1][0] == 2:
            name = pairs[i + 1][1].strip().upper()
            j = i + 2
            body: List[Tuple[int, str]] = []
            while j < n and not (pairs[j][0] == 0 and pairs[j][1].strip().upper() == "ENDSEC"):
                body.append(pairs[j])
                j += 1
            sections.append((name, body))
            i = j + 1
            continue
        i += 1
    return sections


def _parse_blocks_section(body_pairs: List[Tuple[int, str]]) -> Dict[str, Dict[str, Any]]:
    """BLOCKS 섹션에서 {블록이름: {"base": (x,y), "entities": [...]}} 을 만든다."""
    blocks: Dict[str, Dict[str, Any]] = {}
    i = 0
    n = len(body_pairs)
    while i < n:
        code, value = body_pairs[i]
        if code == 0 and value.strip().upper() == "BLOCK":
            header, j = _read_until_next_entity(body_pairs, i)
            hvals = dict(header)
            name = str(hvals.get(2, "") or "").strip()
            try:
                base = (float(hvals.get(10, 0) or 0), float(hvals.get(20, 0) or 0))
            except Exception:
                base = (0.0, 0.0)
            k = j
            while k < n and not (body_pairs[k][0] == 0 and body_pairs[k][1].strip().upper() == "ENDBLK"):
                k += 1
            inner_entities = _parse_entity_stream(body_pairs[j:k])
            if name:
                blocks[name] = {"base": base, "entities": inner_entities}
            i = k + 1 if k < n else k
            continue
        i += 1
    return blocks


def _apply_insert_transform(entities: List[Dict[str, Any]], insert_meta: Dict[str, Any], block_base: Tuple[float, float]) -> List[Dict[str, Any]]:
    ix, iy = insert_meta["insert"]
    sx, sy = insert_meta["scale"]
    rot = math.radians(insert_meta.get("rotation", 0.0))
    bx, by = block_base
    cos_r, sin_r = math.cos(rot), math.sin(rot)
    out = []
    for ent in entities:
        new_coords = []
        for x, y in ent["coordinates"]:
            lx, ly = (x - bx) * sx, (y - by) * sy
            rx = lx * cos_r - ly * sin_r
            ry = lx * sin_r + ly * cos_r
            new_coords.append([rx + ix, ry + iy])
        out.append({**ent, "coordinates": new_coords})
    return out


def _expand_inserts(entities: List[Dict[str, Any]], blocks: Dict[str, Dict[str, Any]], depth: int = 0, max_depth: int = 6) -> List[Dict[str, Any]]:
    """INSERT 자리표시자를 블록 정의의 실제 좌표로 치환한다(중첩 INSERT까지 재귀 확장)."""
    if depth > max_depth:
        return []
    out: List[Dict[str, Any]] = []
    for ent in entities:
        if ent.get("kind") == "__insert__":
            block = blocks.get(ent["block_name"])
            if not block:
                continue  # 참조된 블록이 파일 안에 없으면 조용히 건너뜀(도면 일부 누락 방지 목적상 예외를 던지지 않음)
            inner = _expand_inserts(block["entities"], blocks, depth + 1, max_depth)
            out.extend(_apply_insert_transform(inner, ent, block["base"]))
        else:
            out.append(ent)
    return out


def parse_dxf_raw_geometries(path: Path) -> List[Dict[str, Any]]:
    """DXF(ASCII)에서 경계선 관련 형상만 추출한다. 좌표는 DXF 원본 단위(변환 전).

    지원: LINE/LWPOLYLINE/POLYLINE+VERTEX/CIRCLE/ARC/HATCH(경계path)/
    INSERT(블록 삽입, 중첩 포함, 이동+회전+스케일 적용).
    미지원(의도적 제외): TEXT/MTEXT/DIMENSION/SPLINE/ELLIPSE 경계, XREF.
    """
    raw = Path(path).read_bytes()
    for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        text = raw.decode("utf-8", errors="replace")

    pairs = list(_iter_dxf_pairs(text.splitlines()))
    sections = _parse_dxf_sections(pairs)
    blocks_body = next((body for name, body in sections if name == "BLOCKS"), [])
    blocks = _parse_blocks_section(blocks_body)
    entities_body = next((body for name, body in sections if name == "ENTITIES"), [])
    entities = _parse_entity_stream(entities_body)
    entities = _expand_inserts(entities, blocks)

    if not entities:
        raise OverlayParseError("DXF에서 LINE/LWPOLYLINE/POLYLINE/CIRCLE/ARC/HATCH/INSERT 형상을 찾지 못했습니다.")
    return entities


def guess_dxf_epsg(entities: List[Dict[str, Any]]) -> Optional[str]:
    """대표점 1개로 국내 주요 투영좌표계 후보 중 대한민국 범위에 들어오는 첫 후보를 추정한다."""
    if not entities or not entities[0].get("coordinates"):
        return None
    try:
        from pyproj import Transformer
    except Exception:
        return None
    x, y = entities[0]["coordinates"][0]
    for _label, epsg in PROJECTED_CRS_CANDIDATES:
        try:
            transformer = Transformer.from_crs(epsg, "EPSG:4326", always_xy=True)
            lon, lat = transformer.transform(x, y)
        except Exception:
            continue
        if _in_korea_bounds(lon, lat):
            return epsg
    return None



def normalize_dxf_boundary_entities(entities: List[Dict[str, Any]], epsg_code: str) -> List[Dict[str, Any]]:
    """Treat a nearly closed DXF polyline as a polygon boundary.

    Field CAD boundaries are often exported as an open polyline whose final vertex
    misses the first vertex by less than a metre.  Such a line has no interior, so
    internal spatial analysis would otherwise search only along the outline.
    """
    try:
        from pyproj import Transformer
    except Exception:
        Transformer = None

    metric_transformer = None
    if Transformer is not None:
        try:
            source = "EPSG:4326" if epsg_code == "WGS84" else epsg_code
            metric_transformer = Transformer.from_crs(source, "EPSG:5179", always_xy=True)
        except Exception:
            metric_transformer = None

    def metric_points(coords):
        if metric_transformer is None:
            return [(float(x), float(y)) for x, y in coords]
        return [metric_transformer.transform(float(x), float(y)) for x, y in coords]

    normalized: List[Dict[str, Any]] = []
    for entity in entities:
        row = dict(entity)
        coords = [list(v[:2]) for v in (row.get("coordinates") or []) if len(v) >= 2]
        if str(row.get("kind") or "").lower() != "line" or len(coords) < 4:
            normalized.append(row)
            continue
        try:
            metric = metric_points(coords)
            gap = math.hypot(metric[-1][0] - metric[0][0], metric[-1][1] - metric[0][1])
            length = sum(
                math.hypot(b[0] - a[0], b[1] - a[1])
                for a, b in zip(metric, metric[1:])
            )
            tolerance = max(1.0, min(5.0, length * 0.001))
        except Exception:
            normalized.append(row)
            continue
        if length > 10.0 and gap <= tolerance:
            if coords[0] != coords[-1]:
                coords.append(coords[0])
            props = dict(row.get("properties") or {})
            props.update({"auto_closed_boundary": True, "closure_gap_m": round(gap, 3)})
            row.update({"kind": "polygon", "coordinates": coords, "properties": props})
        normalized.append(row)
    return normalized

def transform_entities_to_wgs84(entities: List[Dict[str, Any]], epsg_code: str) -> List[Dict[str, Any]]:
    if epsg_code == "WGS84":
        return entities
    try:
        from pyproj import Transformer
    except Exception as exc:
        raise OverlayParseError("pyproj 패키지가 없어 DXF 좌표계를 변환할 수 없습니다. pip install pyproj") from exc
    transformer = Transformer.from_crs(epsg_code, "EPSG:4326", always_xy=True)
    out = []
    for ent in entities:
        try:
            coords = [list(transformer.transform(x, y)) for x, y in ent["coordinates"]]
        except Exception:
            continue
        out.append({**ent, "coordinates": coords})
    return out


def dxf_crs_choices() -> List[Tuple[str, str]]:
    """UI 드롭다운용: (표시라벨, 코드) 목록. WGS84 통과 옵션 포함."""
    return [(WGS84_LABEL, "WGS84")] + list(PROJECTED_CRS_CANDIDATES)


# ---------------------------------------------------------------------------
# 통합 로더
# ---------------------------------------------------------------------------
SUPPORTED_OVERLAY_SUFFIXES = {".dxf", ".kml", ".kmz", ".geojson", ".json", ".shp", ".gpkg"}



def parse_ogr_file(path: Path) -> Tuple[List[Dict[str, Any]], str]:
    """Read SHP/GPKG through pyogrio raw arrays and normalize to WGS84."""
    try:
        from pyogrio import raw as pyogrio_raw
        from shapely import from_wkb
        from shapely.geometry import mapping
        from shapely.ops import transform as shapely_transform
        from pyproj import Transformer
    except Exception as exc:
        raise OverlayParseError("SHP/GPKG support requires pyogrio and shapely.") from exc
    try:
        metadata, _fids, geometries, field_arrays = pyogrio_raw.read(str(path), return_fids=True, force_2d=True)
    except Exception as exc:
        raise OverlayParseError(f"OGR layer read failed: {exc}") from exc
    raw_fields = metadata.get("fields")
    field_names = [str(v) for v in list(raw_fields) if str(v)] if raw_fields is not None else []
    crs = str(metadata.get("crs") or "EPSG:4326")
    transformer = None
    if crs and crs.upper() not in {"EPSG:4326", "OGC:CRS84", "CRS84"}:
        try:
            transformer = Transformer.from_crs(crs, "EPSG:4326", always_xy=True).transform
        except Exception as exc:
            raise OverlayParseError(f"Unsupported source CRS: {crs}: {exc}") from exc
    rows: List[Dict[str, Any]] = []
    geometry_values = list(geometries) if geometries is not None else []
    for index, wkb in enumerate(geometry_values):
        if not wkb:
            continue
        try:
            geom = from_wkb(wkb)
            if transformer is not None:
                geom = shapely_transform(transformer, geom)
            props = {}
            for field_index, field_name in enumerate(field_names):
                try:
                    value = field_arrays[field_index][index]
                    if value is not None:
                        props[field_name] = value.item() if hasattr(value, "item") else value
                except Exception:
                    continue
            name = str(props.get("name") or props.get("NAME") or props.get("명칭") or props.get("시설명") or "")
            geo = mapping(geom)
            def append_geom(gtype, coords):
                if gtype == "Point":
                    rows.append({"kind":"point","name":name,"coordinates":[list(coords)],"properties":props})
                elif gtype == "LineString":
                    rows.append({"kind":"line","name":name,"coordinates":[list(v) for v in coords],"properties":props})
                elif gtype == "Polygon":
                    ring = coords[0] if coords else []
                    rows.append({"kind":"polygon","name":name,"coordinates":[list(v) for v in ring],"properties":props})
                elif gtype == "MultiPoint":
                    for part in coords: append_geom("Point", part)
                elif gtype == "MultiLineString":
                    for part in coords: append_geom("LineString", part)
                elif gtype == "MultiPolygon":
                    for part in coords: append_geom("Polygon", part)
            append_geom(geo.get("type"), geo.get("coordinates"))
        except Exception:
            continue
    return rows, crs

def load_overlay_features(path: Path, dxf_epsg: Optional[str] = None) -> Tuple[List[Dict[str, Any]], str, str]:
    """파일 확장자에 따라 분기해서 WGS84 좌표의 feature 목록을 반환한다.

    반환값: (features, source_format, coordinate_system_used)
    DXF가 아니면 coordinate_system_used는 빈 문자열(이미 WGS84이므로 변환 불필요).
    """
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix == ".dxf":
        raw_entities = parse_dxf_raw_geometries(path)
        epsg = dxf_epsg or guess_dxf_epsg(raw_entities)
        if not epsg:
            raise OverlayParseError(
                "DXF 좌표계를 자동으로 판별하지 못했습니다. 좌표계를 직접 선택해 다시 시도하세요."
            )
        raw_entities = normalize_dxf_boundary_entities(raw_entities, epsg)
        features = transform_entities_to_wgs84(raw_entities, epsg)
        return features, "DXF", epsg
    if suffix == ".kml":
        return parse_kml_file(path), "KML", ""
    if suffix == ".kmz":
        return parse_kmz_file(path), "KMZ", ""
    if suffix in (".geojson", ".json"):
        return parse_geojson_file(path), "GeoJSON", ""
    if suffix in (".shp", ".gpkg"):
        features, source_crs = parse_ogr_file(path)
        return features, suffix[1:].upper(), source_crs
    raise OverlayParseError(f"지원하지 않는 파일 형식입니다: {suffix}")
