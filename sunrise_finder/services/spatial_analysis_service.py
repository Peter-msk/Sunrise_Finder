# -*- coding: utf-8 -*-
"""Business boundary buffer and VWorld vector overlay analysis."""
from __future__ import annotations

from dataclasses import dataclass
from concurrent.futures import ThreadPoolExecutor, as_completed
from copy import deepcopy
import hashlib
import json
import math
import threading
import time
from typing import Any, Iterable

from pyproj import Transformer
from shapely.geometry import LineString, Point, Polygon, mapping, shape
from shapely.geometry.base import BaseGeometry
from shapely.ops import polygonize, transform, unary_union
from shapely.prepared import prep

from ..clients.vworld_spatial import VWorldSpatialClient
from ..models import OverlayLayer, SpatialAnalysisResult, SurveyPoint, VWorldLayerSelection
from .vworld_layer_catalog import layer_by_code
from .api_quota_service import api_quota_service

ANALYSIS_EPSG = "EPSG:5179"
WGS84_EPSG = "EPSG:4326"
ANALYSIS_MODE_INTERNAL = "internal"
ANALYSIS_MODE_EXTERNAL = "external"
ANALYSIS_MODE_BOTH = "both"
VALID_ANALYSIS_MODES = {ANALYSIS_MODE_INTERNAL, ANALYSIS_MODE_EXTERNAL, ANALYSIS_MODE_BOTH}

_TO_ANALYSIS = Transformer.from_crs(WGS84_EPSG, ANALYSIS_EPSG, always_xy=True).transform
_TO_WGS84 = Transformer.from_crs(ANALYSIS_EPSG, WGS84_EPSG, always_xy=True).transform

_SPATIAL_SESSION_CACHE: dict[str, tuple[float, tuple[list[SpatialAnalysisResult], list[OverlayLayer]]]] = {}
_SPATIAL_CACHE_LOCK = threading.RLock()
_SPATIAL_CACHE_TTL = 5 * 60


class SpatialAnalysisError(RuntimeError):
    pass


@dataclass(frozen=True)
class _AnalysisContext:
    source_projected: BaseGeometry
    analysis_projected: BaseGeometry
    prepared_source: Any
    prepared_analysis: Any
    analysis_bounds: tuple[float, float, float, float]
    mode: str


def _valid_xy(value: Any) -> tuple[float, float] | None:
    try:
        x, y = float(value[0]), float(value[1])
        if math.isfinite(x) and math.isfinite(y):
            return x, y
    except Exception:
        pass
    return None


def feature_to_geometry(feature: dict[str, Any]) -> BaseGeometry | None:
    """Converts Sunrise custom features or GeoJSON features to Shapely."""
    if not isinstance(feature, dict):
        return None
    if feature.get("type") == "Feature":
        geom = feature.get("geometry")
        if isinstance(geom, dict):
            try:
                return shape(geom)
            except Exception:
                return None
    if feature.get("type") in {"Point", "LineString", "Polygon", "MultiPoint", "MultiLineString", "MultiPolygon"}:
        try:
            return shape(feature)
        except Exception:
            return None
    kind = str(feature.get("kind") or "").lower()
    coords = feature.get("coordinates") or []
    try:
        if kind == "point":
            if coords and isinstance(coords[0], (list, tuple)):
                xy = _valid_xy(coords[0])
            else:
                xy = _valid_xy(coords)
            return Point(xy) if xy else None
        if kind in {"line", "linestring"}:
            values = [xy for xy in (_valid_xy(v) for v in coords) if xy]
            return LineString(values) if len(values) >= 2 else None
        if kind == "polygon":
            ring = coords[0] if coords and isinstance(coords[0], (list, tuple)) and coords[0] and isinstance(coords[0][0], (list, tuple)) else coords
            values = [xy for xy in (_valid_xy(v) for v in ring) if xy]
            if len(values) >= 3:
                if values[0] != values[-1]:
                    values.append(values[0])
                polygon = Polygon(values)
                return polygon.buffer(0) if not polygon.is_valid else polygon
    except Exception:
        return None
    return None


def layer_geometry(layer: OverlayLayer) -> BaseGeometry:
    geometries = [feature_to_geometry(f) for f in layer.features]
    geometries = [g for g in geometries if g is not None and not g.is_empty]
    if not geometries:
        raise SpatialAnalysisError(f"Layer has no valid geometry: {layer.name}")
    merged = unary_union(geometries)
    if merged.is_empty:
        raise SpatialAnalysisError(f"Layer geometry is empty: {layer.name}")
    return merged


def _close_near_line(line: LineString) -> Polygon | None:
    """Build an area from a field boundary whose end points nearly meet."""
    if line.is_empty or len(line.coords) < 4:
        return None
    gap = Point(line.coords[0]).distance(Point(line.coords[-1]))
    tolerance = max(1.0, min(5.0, float(line.length) * 0.001))
    if float(line.length) <= 10.0 or gap > tolerance:
        return None
    coords = list(line.coords)
    if coords[0] != coords[-1]:
        coords.append(coords[0])
    polygon = Polygon(coords)
    if not polygon.is_valid:
        polygon = polygon.buffer(0)
    return polygon if not polygon.is_empty and polygon.area > 0 else None


def layer_area_geometry(layer: OverlayLayer) -> BaseGeometry:
    """Return a projected polygonal analysis area for boundary/buffer layers.

    Existing projects may contain DXF boundaries stored as line strings, so this
    method also polygonizes closed linework and repairs almost-closed polylines.
    """
    projected = []
    for feature in layer.features:
        geometry = feature_to_geometry(feature)
        if geometry is not None and not geometry.is_empty:
            projected.append(transform(_TO_ANALYSIS, geometry))
    if not projected:
        raise SpatialAnalysisError(f"분석 가능한 형상이 없습니다: {layer.name}")

    polygons: list[BaseGeometry] = []
    lines: list[LineString] = []
    for geometry in projected:
        if geometry.geom_type in {"Polygon", "MultiPolygon"}:
            polygons.append(geometry)
        elif geometry.geom_type == "LineString":
            lines.append(geometry)
            repaired = _close_near_line(geometry)
            if repaired is not None:
                polygons.append(repaired)
        elif geometry.geom_type == "MultiLineString":
            for part in geometry.geoms:
                lines.append(part)
                repaired = _close_near_line(part)
                if repaired is not None:
                    polygons.append(repaired)

    if lines:
        polygons.extend(list(polygonize(unary_union(lines))))
    polygons = [p for p in polygons if not p.is_empty and p.area > 0]
    if not polygons:
        raise SpatialAnalysisError(
            f"'{layer.name}'은 닫힌 면 경계가 아닙니다. 내부 분석을 위해 DXF 외곽선을 닫거나 면 형상으로 저장하세요."
        )
    area = unary_union(polygons)
    if not area.is_valid:
        area = area.buffer(0)
    if area.is_empty or area.area <= 0:
        raise SpatialAnalysisError(f"'{layer.name}'에서 유효한 내부 면적을 만들지 못했습니다.")
    return area


def geometry_to_custom_features(geometry: BaseGeometry, name: str = "", properties: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    properties = dict(properties or {})
    rows: list[dict[str, Any]] = []

    def append_one(geom: BaseGeometry) -> None:
        geo = mapping(geom)
        gtype = geo.get("type")
        coords = geo.get("coordinates")
        if gtype == "Point":
            rows.append({"kind": "point", "name": name, "coordinates": [list(coords)], "properties": properties})
        elif gtype == "LineString":
            rows.append({"kind": "line", "name": name, "coordinates": [list(v) for v in coords], "properties": properties})
        elif gtype == "Polygon":
            ring = coords[0] if coords else []
            rows.append({"kind": "polygon", "name": name, "coordinates": [list(v) for v in ring], "properties": properties})
        elif (gtype and gtype.startswith("Multi")) or gtype == "GeometryCollection":
            for part in geom.geoms:
                append_one(part)

    append_one(geometry)
    return rows


@dataclass(frozen=True)
class BufferBuildResult:
    layer: OverlayLayer
    area_sqm: float
    feature_count: int


class SpatialAnalysisService:
    @staticmethod
    def create_buffer_layer(source: OverlayLayer, distance_m: float, layer_id: str) -> BufferBuildResult:
        distance = float(distance_m)
        if distance <= 0:
            raise SpatialAnalysisError("Buffer distance must be greater than zero.")
        source_projected = layer_area_geometry(source)
        buffered = source_projected.buffer(distance, resolution=16)
        if buffered.is_empty:
            raise SpatialAnalysisError("Buffer generation returned an empty geometry.")
        # Keep project files and WebEngine payloads bounded while preserving field-scale accuracy.
        buffered = buffered.simplify(max(0.05, min(distance / 500.0, 2.0)), preserve_topology=True)
        buffered_wgs = transform(_TO_WGS84, buffered)
        features = geometry_to_custom_features(buffered_wgs, f"{source.name} {distance:g}m buffer", {"buffer_distance_m": distance})
        layer = OverlayLayer(
            layer_id=layer_id,
            name=f"{source.name} 버퍼 {distance:g}m",
            source_format="GENERATED_BUFFER",
            color="#f59e0b",
            visible=True,
            coordinate_system_used=ANALYSIS_EPSG,
            feature_count=len(features),
            vertex_count=sum(len(f.get("coordinates") or []) for f in features),
            memo=f"Generated from {source.layer_id}",
            analysis_role="buffer",
            source_layer_id=source.layer_id,
            buffer_distance_m=distance,
            features=features,
        )
        return BufferBuildResult(layer, float(buffered.area), len(features))

    @staticmethod
    def bbox_wgs84(layer: OverlayLayer) -> tuple[float, float, float, float]:
        return tuple(float(v) for v in layer_geometry(layer).bounds)

    @staticmethod
    def _extract_geojson_features(payload: dict[str, Any]) -> list[dict[str, Any]]:
        if payload.get("type") == "FeatureCollection":
            return list(payload.get("features") or [])
        response = payload.get("response")
        if isinstance(response, dict):
            result = response.get("result")
            if isinstance(result, dict):
                if result.get("type") == "FeatureCollection":
                    return list(result.get("features") or [])
                feature_collection = result.get("featureCollection") or result.get("features")
                if isinstance(feature_collection, dict) and feature_collection.get("type") == "FeatureCollection":
                    return list(feature_collection.get("features") or [])
                if isinstance(feature_collection, list):
                    return feature_collection
        return list(payload.get("features") or []) if isinstance(payload.get("features"), list) else []

    @staticmethod
    def _feature_name(properties: dict[str, Any], fallback: str) -> str:
        for key in ("name", "NAME", "fac_name", "FAC_NAME", "uname", "UNAME", "jigu_nm", "JIGU_NM", "label", "TITLE"):
            value = properties.get(key)
            if value not in (None, ""):
                return str(value)
        return fallback

    @staticmethod
    def analysis_geometry(
        source_layer: OverlayLayer,
        analysis_layer: OverlayLayer,
        analysis_mode: str = ANALYSIS_MODE_BOTH,
    ) -> tuple[BaseGeometry, BaseGeometry]:
        """Return source geometry and the exact geometry used for the selected range.

        internal: project boundary only
        external: buffer ring outside the project boundary
        both: complete buffer including the project boundary
        """
        mode = str(analysis_mode or ANALYSIS_MODE_BOTH).strip().lower()
        if mode not in VALID_ANALYSIS_MODES:
            raise SpatialAnalysisError(f"Unsupported spatial analysis mode: {analysis_mode}")
        source_projected = layer_area_geometry(source_layer)
        if mode == ANALYSIS_MODE_INTERNAL:
            return source_projected, source_projected
        buffer_projected = layer_area_geometry(analysis_layer)
        if mode == ANALYSIS_MODE_EXTERNAL:
            ring = buffer_projected.difference(source_projected)
            if ring.is_empty:
                raise SpatialAnalysisError("External buffer analysis area is empty.")
            return source_projected, ring
        return source_projected, buffer_projected

    @classmethod
    def _build_analysis_context(
        cls,
        source_layer: OverlayLayer,
        analysis_layer: OverlayLayer,
        analysis_mode: str,
    ) -> _AnalysisContext:
        source_projected, analysis_projected = cls.analysis_geometry(
            source_layer, analysis_layer, analysis_mode
        )
        return _AnalysisContext(
            source_projected=source_projected,
            analysis_projected=analysis_projected,
            prepared_source=prep(source_projected),
            prepared_analysis=prep(analysis_projected),
            analysis_bounds=tuple(float(v) for v in analysis_projected.bounds),
            mode=str(analysis_mode or ANALYSIS_MODE_BOTH).strip().lower(),
        )

    @classmethod
    def analyze_feature_collection(
        cls,
        source_layer: OverlayLayer,
        analysis_layer: OverlayLayer,
        layer_selection: VWorldLayerSelection,
        payload: dict[str, Any],
        *,
        analysis_mode: str = ANALYSIS_MODE_BOTH,
        _context: _AnalysisContext | None = None,
    ) -> tuple[list[SpatialAnalysisResult], list[dict[str, Any]]]:
        context = _context or cls._build_analysis_context(
            source_layer, analysis_layer, analysis_mode
        )
        source_projected = context.source_projected
        analysis_projected = context.analysis_projected
        prepared_source = context.prepared_source
        prepared_analysis = context.prepared_analysis
        analysis_bounds = context.analysis_bounds
        mode = context.mode
        results: list[SpatialAnalysisResult] = []
        display_features: list[dict[str, Any]] = []
        for idx, raw_feature in enumerate(cls._extract_geojson_features(payload), start=1):
            geom_wgs = feature_to_geometry(raw_feature)
            if geom_wgs is None or geom_wgs.is_empty:
                continue
            props = dict(raw_feature.get("properties") or {})
            geom_projected = transform(_TO_ANALYSIS, geom_wgs)
            minx, miny, maxx, maxy = geom_projected.bounds
            if maxx < analysis_bounds[0] or maxy < analysis_bounds[1] or minx > analysis_bounds[2] or miny > analysis_bounds[3]:
                continue
            if not prepared_analysis.intersects(geom_projected):
                continue
            direct = prepared_source.intersects(geom_projected)
            if mode == ANALYSIS_MODE_INTERNAL:
                relation = (
                    "사업구간 내부 포함"
                    if prepared_source.contains(geom_projected)
                    else "사업구간 내부 교차"
                )
            elif mode == ANALYSIS_MODE_EXTERNAL:
                relation = (
                    "사업구간 외부 버퍼 포함"
                    if prepared_analysis.contains(geom_projected)
                    else "사업구간 외부 버퍼 교차"
                )
            elif direct:
                relation = "사업구간 직접 교차"
            else:
                relation = "버퍼 내부 포함" if prepared_analysis.contains(geom_projected) else "버퍼 경계 교차"
            clipped_projected = analysis_projected.intersection(geom_projected)
            if clipped_projected.is_empty:
                continue
            clipped_wgs = transform(_TO_WGS84, clipped_projected)
            distance_m = 0.0 if direct else float(source_projected.distance(geom_projected))
            intersection_area = float(clipped_projected.area)
            name = cls._feature_name(props, f"{layer_selection.name} {idx}")
            digest = hashlib.sha256(
                f"{layer_selection.code}|{mode}|{name}|{distance_m:.2f}|{geom_wgs.wkb_hex[:64]}".encode("utf-8")
            ).hexdigest()[:12]
            result_id = f"{layer_selection.code}:{idx}:{digest}"
            result = SpatialAnalysisResult(
                result_id=result_id,
                source_layer_id=source_layer.layer_id,
                vworld_layer_code=layer_selection.code,
                vworld_layer_name=layer_selection.name,
                feature_name=name,
                relation=relation,
                distance_m=distance_m,
                intersection_area_sqm=intersection_area,
                selected=True,
                status="분석완료",
                memo=f"VWorld WFS / EPSG:5179 / mode={mode}",
                geometry=mapping(clipped_wgs),
                properties={**props, "analysis_mode": mode},
            )
            results.append(result)
            display_wgs = clipped_wgs
            # Rendering does not need survey-grade sub-decimetre vertex density. Keep
            # the exact clipped geometry in the result, but simplify very large
            # display geometries to prevent WebEngine/OpenLayers stalls.
            if len(clipped_projected.wkb) > 100_000:
                simplified = clipped_projected.simplify(0.20, preserve_topology=True)
                if not simplified.is_empty:
                    display_wgs = transform(_TO_WGS84, simplified)
            display_features.extend(
                geometry_to_custom_features(
                    display_wgs,
                    name,
                    {
                        **props,
                        "relation": relation,
                        "result_id": result_id,
                        "analysis_mode": mode,
                        "clipped_to_analysis_area": True,
                        "clipped_to_buffer": mode != ANALYSIS_MODE_INTERNAL,
                    },
                )
            )
        return results, display_features

    @staticmethod
    def _analysis_cache_key(
        source_layer: OverlayLayer,
        analysis_layer: OverlayLayer,
        selections: Iterable[VWorldLayerSelection],
        analysis_mode: str,
        max_features: int,
    ) -> str:
        payload = {
            "source": {"id": source_layer.layer_id, "features": source_layer.features},
            "analysis": {"id": analysis_layer.layer_id, "features": analysis_layer.features},
            "layers": [
                [item.code, bool(item.analysis_enabled)]
                for item in selections if item.analysis_enabled
            ],
            "mode": str(analysis_mode),
            "max_features": int(max_features),
        }
        raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    @classmethod
    def query_and_analyze(
        cls,
        client: VWorldSpatialClient,
        source_layer: OverlayLayer,
        analysis_layer: OverlayLayer,
        selections: Iterable[VWorldLayerSelection],
        *,
        analysis_mode: str = ANALYSIS_MODE_BOTH,
        max_features: int = 1000,
        progress_callback=None,
        cancel_callback=None,
    ) -> tuple[list[SpatialAnalysisResult], list[OverlayLayer]]:
        selections = [item for item in selections if item.analysis_enabled]
        cache_key = cls._analysis_cache_key(
            source_layer, analysis_layer, selections, analysis_mode, max_features
        )
        now = time.monotonic()
        with _SPATIAL_CACHE_LOCK:
            cached = _SPATIAL_SESSION_CACHE.get(cache_key)
            if cached and cached[0] > now:
                api_quota_service().record_cache_hit("VWORLD_WFS", "spatial_analysis_5min")
                return deepcopy(cached[1][0]), deepcopy(cached[1][1])
            if cached:
                _SPATIAL_SESSION_CACHE.pop(cache_key, None)

        context = cls._build_analysis_context(source_layer, analysis_layer, analysis_mode)
        analysis_wgs84 = transform(_TO_WGS84, context.analysis_projected)
        bbox = tuple(float(v) for v in analysis_wgs84.bounds)
        all_results: list[SpatialAnalysisResult] = []
        result_layers: list[OverlayLayer] = []

        def fetch_and_analyze(index_selection):
            index, selection = index_selection
            if cancel_callback and cancel_callback():
                return index, selection, [], []
            definition = layer_by_code(selection.code)
            wfs_name = definition.wfs_code if definition is not None else selection.code
            payload = client.wfs_features(wfs_name, bbox, max_features=max_features)
            rows, display = cls.analyze_feature_collection(
                source_layer, analysis_layer, selection, payload,
                analysis_mode=analysis_mode, _context=context,
            )
            return index, selection, rows, display

        completed_rows: list[tuple[int, VWorldLayerSelection, list[SpatialAnalysisResult], list[dict[str, Any]]]] = []
        worker_count = max(1, min(4, len(selections)))
        with ThreadPoolExecutor(max_workers=worker_count, thread_name_prefix="VWorldWFS") as executor:
            futures = {
                executor.submit(fetch_and_analyze, pair): pair[1]
                for pair in enumerate(selections, start=1)
            }
            completed = 0
            for future in as_completed(futures):
                if cancel_callback and cancel_callback():
                    for pending in futures:
                        pending.cancel()
                    break
                index, selection, rows, display = future.result()
                completed_rows.append((index, selection, rows, display))
                completed += 1
                if progress_callback:
                    progress_callback(completed, len(selections), selection.name)

        for _index, selection, rows, display in sorted(completed_rows, key=lambda row: row[0]):
            all_results.extend(rows)
            if display:
                result_layers.append(OverlayLayer(
                    layer_id=f"VW_{selection.code}", name=selection.name,
                    source_format="VWORLD_WFS", color="#0ea5e9", visible=True,
                    coordinate_system_used=WGS84_EPSG,
                    feature_count=len(display), vertex_count=sum(len(f.get("coordinates") or []) for f in display),
                    memo=f"VWorld WFS layer {selection.code}", analysis_role="vworld_result",
                    source_layer_id=analysis_layer.layer_id, features=display,
                ))
        with _SPATIAL_CACHE_LOCK:
            _SPATIAL_SESSION_CACHE[cache_key] = (
                time.monotonic() + _SPATIAL_CACHE_TTL,
                (deepcopy(all_results), deepcopy(result_layers)),
            )
            if len(_SPATIAL_SESSION_CACHE) > 64:
                expired_or_old = sorted(_SPATIAL_SESSION_CACHE.items(), key=lambda pair: pair[1][0])[:16]
                for old_key, _row in expired_or_old:
                    _SPATIAL_SESSION_CACHE.pop(old_key, None)
        return all_results, result_layers

    @staticmethod
    def result_to_survey_point(result: SpatialAnalysisResult, point_id: int) -> SurveyPoint:
        geom = shape(result.geometry) if result.geometry else None
        if geom is None or geom.is_empty:
            raise SpatialAnalysisError("Spatial result has no geometry.")
        point = geom if geom.geom_type == "Point" else geom.representative_point()
        props = result.properties or {}
        address = ""
        for key in ("road_address", "roadAddr", "addr", "address", "jibun", "plat_plc", "ROAD_ADDR"):
            if props.get(key):
                address = str(props[key])
                break
        return SurveyPoint(
            point_id=point_id,
            name=result.feature_name or result.vworld_layer_name,
            original_input=address or result.feature_name,
            road_address=address,
            x=f"{point.x:.8f}", y=f"{point.y:.8f}",
            source_api="VWORLD_WFS", source_layer=result.vworld_layer_code,
            spatial_relation=result.relation, source_distance_m=f"{result.distance_m:.1f}",
            memo=f"{result.vworld_layer_name} · {result.relation} · 사업구간 거리 {result.distance_m:.1f}m",
        )


__all__ = [
    "ANALYSIS_EPSG", "ANALYSIS_MODE_INTERNAL", "ANALYSIS_MODE_EXTERNAL",
    "ANALYSIS_MODE_BOTH", "SpatialAnalysisError", "SpatialAnalysisService",
    "feature_to_geometry", "geometry_to_custom_features", "layer_geometry", "layer_area_geometry",
]
