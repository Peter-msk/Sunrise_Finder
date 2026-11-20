# -*- coding: utf-8 -*-
"""VWorld WMTS/WMS/WFS desktop client.

All authenticated calls are made from Python so the API key never reaches the
WebEngine JavaScript context. Responses are kept in a bounded memory cache only.
"""
from __future__ import annotations
from ..constants import APP_VERSION

from dataclasses import dataclass
import hashlib
import json
import queue
import threading
import time
from typing import Any
from urllib.parse import urlencode

try:
    import requests
    from requests.adapters import HTTPAdapter
except Exception:  # pragma: no cover
    requests = None
    HTTPAdapter = None

from ..constants import REQUEST_TIMEOUT
from .http_util import request_with_retry


@dataclass(frozen=True)
class BinaryResponse:
    body: bytes
    content_type: str
    status_code: int = 200


class VWorldSpatialError(RuntimeError):
    pass


class _MemoryCache:
    def __init__(self, max_items: int = 256):
        self.max_items = max(16, int(max_items))
        self._data: dict[str, tuple[float, Any]] = {}
        self._lock = threading.RLock()

    def get(self, key: str, ttl: float):
        now = time.monotonic()
        with self._lock:
            row = self._data.get(key)
            if row is None:
                return None
            created, value = row
            if ttl > 0 and now - created <= ttl:
                return value
            self._data.pop(key, None)
            return None

    def put(self, key: str, value: Any) -> None:
        with self._lock:
            self._data[key] = (time.monotonic(), value)
            if len(self._data) > self.max_items:
                oldest = sorted(self._data.items(), key=lambda item: item[1][0])[: len(self._data) - self.max_items]
                for old_key, _ in oldest:
                    self._data.pop(old_key, None)


_CACHE = _MemoryCache(768)


class _ReusableVWorldSessionPool:
    """Small persistent session pool for parallel WMTS/WMS tile requests.

    ThreadingTCPServer creates short-lived request threads, so the generic thread-local
    HTTP session cannot reuse TLS connections effectively. This bounded pool keeps a
    small number of sessions alive and reuses their connection adapters.
    """

    def __init__(self, size: int = 12):
        self.size = max(2, int(size))
        self._items: queue.LifoQueue = queue.LifoQueue(maxsize=self.size)
        self._created = 0
        self._lock = threading.RLock()

    @staticmethod
    def _new_session():
        if requests is None or HTTPAdapter is None:
            return None
        session = requests.Session()
        adapter = HTTPAdapter(pool_connections=8, pool_maxsize=8, max_retries=0, pool_block=True)
        session.mount("https://", adapter)
        session.mount("http://", adapter)
        session.headers.update({"User-Agent": f"SunriseFinder/{APP_VERSION} VWorldOGC"})
        return session

    def acquire(self):
        if requests is None or HTTPAdapter is None:
            return None
        try:
            return self._items.get_nowait()
        except queue.Empty:
            with self._lock:
                if self._created < self.size:
                    self._created += 1
                    return self._new_session()
            return self._items.get(timeout=10.0)

    def release(self, session) -> None:
        if session is None:
            return
        try:
            self._items.put_nowait(session)
        except queue.Full:
            try:
                session.close()
            except Exception:
                pass


_SESSION_POOL = _ReusableVWorldSessionPool(12)


class VWorldSpatialClient:
    BASE = "https://api.vworld.kr"

    def __init__(
        self,
        api_key: str,
        timeout: int = REQUEST_TIMEOUT,
        api_domain: str = "",
    ):
        self.api_key = str(api_key or "").strip()
        self.api_domain = str(api_domain or "").strip()
        self.timeout = max(5, int(timeout))

    def _require_key(self) -> None:
        if not self.api_key:
            raise VWorldSpatialError("VWorld API key is not configured.")

    @staticmethod
    def _cache_key(operation: str, values: Any) -> str:
        raw = json.dumps([operation, values], ensure_ascii=True, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def _request(self, method: str, url: str, **kwargs):
        session = _SESSION_POOL.acquire()
        try:
            return request_with_retry(method, url, session=session, **kwargs)
        finally:
            _SESSION_POOL.release(session)

    def wmts_tile(self, layer: str, z: int, x: int, y: int) -> BinaryResponse:
        self._require_key()
        layer = str(layer or "Base")
        ext = "jpeg" if layer.lower() == "satellite" else "png"
        key = self._cache_key("wmts", [layer, z, x, y])
        cached = _CACHE.get(key, 21600)
        if cached is not None:
            return cached
        # VWorld URL order is level/row/column; local OpenLayers URL order is z/x/y.
        url = f"{self.BASE}/req/wmts/1.0.0/{self.api_key}/{layer}/{int(z)}/{int(y)}/{int(x)}.{ext}"
        response = self._request("GET", url, timeout=self.timeout, provider="VWORLD_WMTS", operation="wmts", use_cache=True, cache_ttl_seconds=0)
        if response.status_code != 200:
            raise VWorldSpatialError(f"WMTS HTTP {response.status_code}")
        content_type = response.headers.get("Content-Type", "image/jpeg" if ext == "jpeg" else "image/png")
        result = BinaryResponse(response.content, content_type, response.status_code)
        _CACHE.put(key, result)
        return result

    def _wms_params(self, params: dict[str, Any]) -> dict[str, str]:
        """Build the VWorld WMS GetMap query without exposing the key to JavaScript.

        VWorld's WMS examples use ``apikey`` (not the generic ``key`` used by
        several other VWorld APIs), ``DOMAIN``, and the Web-Mercator alias
        ``EPSG:900913``. OpenLayers may send EPSG:3857, so the proxy normalizes
        the alias before forwarding the request. Optional SLD_BODY is preserved
        for layers with a confirmed label field.
        """
        raw = {str(k).upper(): str(v) for k, v in params.items() if v not in (None, "")}
        layers = raw.get("LAYERS", "").strip().lower()
        styles = raw.get("STYLES", "").strip().lower()
        crs = raw.get("CRS", raw.get("SRS", "EPSG:900913")).strip().upper()
        if crs in {"EPSG:3857", "EPSG:3785", "EPSG:102113", "EPSG:102100"}:
            crs = "EPSG:900913"
        clean = {
            "service": "WMS",
            "request": "GetMap",
            "version": raw.get("VERSION", "1.3.0"),
            "apikey": self.api_key,
            "layers": layers,
            "format": raw.get("FORMAT", "image/png"),
            "transparent": raw.get("TRANSPARENT", "TRUE"),
            "crs": crs,
            "bbox": raw.get("BBOX", ""),
            "width": raw.get("WIDTH", "256"),
            "height": raw.get("HEIGHT", "256"),
            "exceptions": raw.get("EXCEPTIONS", "text/xml"),
        }
        if styles:
            clean["styles"] = styles
        if raw.get("TITLE"):
            clean["title"] = raw["TITLE"]
        if raw.get("SLD_BODY"):
            clean["SLD_BODY"] = raw["SLD_BODY"]
        if self.api_domain:
            clean["DOMAIN"] = self.api_domain
        return clean

    def wms_redirect_url(self, params: dict[str, Any]) -> str:
        """Return a credential-complete VWorld WMS URL for WebEngine direct loading.

        The localhost map page only knows the opaque ``/vworld/wms-fast`` URL.
        The local server resolves that request to this URL with an HTTP redirect, so
        OpenLayers receives the image from VWorld directly instead of relaying all
        image bytes through Python. This matches the direct OGC request path used by
        desktop GIS clients while retaining the Python proxy as a fallback.
        """
        self._require_key()
        clean = self._wms_params(params)
        if not clean["layers"] or not clean["bbox"]:
            raise VWorldSpatialError("WMS layers and bbox are required.")
        url = f"{self.BASE}/req/wms?{urlencode(clean)}"
        if len(url) > 7600:
            raise VWorldSpatialError("WMS direct URL is too long; use the Python proxy fallback.")
        return url

    def wms_image(self, params: dict[str, Any]) -> BinaryResponse:
        self._require_key()
        clean = self._wms_params(params)
        if not clean["layers"] or not clean["bbox"]:
            raise VWorldSpatialError("WMS layers and bbox are required.")
        key = self._cache_key("wms", {k: v for k, v in clean.items() if k.lower() not in {"key", "apikey"}})
        cached = _CACHE.get(key, 600)
        if cached is not None:
            return cached
        response = self._request(
            "GET", f"{self.BASE}/req/wms", params=clean, timeout=self.timeout,
            provider="VWORLD_WMS", operation="wms", use_cache=True, cache_ttl_seconds=0,
        )
        content_type = response.headers.get("Content-Type", "")
        if response.status_code != 200 or not content_type.lower().startswith("image/"):
            detail = response.text[:500] if hasattr(response, "text") else ""
            raise VWorldSpatialError(f"WMS HTTP {response.status_code}: {detail}")
        result = BinaryResponse(response.content, content_type, response.status_code)
        _CACHE.put(key, result)
        return result

    @staticmethod
    def _wfs_bbox_text(
        bbox: tuple[float, float, float, float],
        srs_name: str,
    ) -> str:
        minx, miny, maxx, maxy = (float(v) for v in bbox)
        normalized = str(srs_name or "").upper().replace(" ", "")
        # VWorld WFS 1.1.0 uses latitude/longitude axis order for EPSG:4326.
        values = (miny, minx, maxy, maxx) if normalized == "EPSG:4326" else (minx, miny, maxx, maxy)
        return ",".join(f"{value:.10f}" for value in values)

    def _wfs_params(
        self,
        typename: str,
        bbox: tuple[float, float, float, float],
        *,
        srs_name: str = "EPSG:4326",
        max_features: int = 1000,
        extra_params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            "service": "WFS", "request": "GetFeature", "version": "1.1.0",
            "key": self.api_key, "typename": str(typename or "").lower(),
            "bbox": self._wfs_bbox_text(bbox, srs_name),
            "srsname": srs_name, "output": "application/json",
            "exceptions": "text/xml",
            "maxfeatures": max(1, min(int(max_features), 1000)),
        }
        if self.api_domain:
            params["domain"] = self.api_domain
        if extra_params:
            params.update({k: v for k, v in extra_params.items() if v not in (None, "")})
        return params

    def wfs_features(
        self,
        typename: str,
        bbox: tuple[float, float, float, float],
        *,
        srs_name: str = "EPSG:4326",
        max_features: int = 1000,
        extra_params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        self._require_key()
        params = self._wfs_params(
            typename, bbox, srs_name=srs_name,
            max_features=max_features, extra_params=extra_params,
        )
        cache_values = {k: v for k, v in params.items() if k != "key"}
        key = self._cache_key("wfs", cache_values)
        cached = _CACHE.get(key, 600)
        if cached is not None:
            return cached
        response = self._request(
            "GET", f"{self.BASE}/req/wfs", params=params, timeout=max(self.timeout, 20),
            provider="VWORLD_WFS", operation="wfs", use_cache=True, cache_ttl_seconds=0,
        )
        if response.status_code != 200:
            raise VWorldSpatialError(f"WFS HTTP {response.status_code}: {response.text[:300]}")
        try:
            payload = response.json()
        except Exception as exc:
            raise VWorldSpatialError(f"WFS JSON decode failed: {exc}") from exc
        if not isinstance(payload, dict):
            raise VWorldSpatialError("WFS response is not a JSON object.")
        # VWorld may return an error envelope with HTTP 200.
        response_status = payload.get("response", {}).get("status") if isinstance(payload.get("response"), dict) else None
        if response_status and str(response_status).upper() not in {"OK", "SUCCESS"}:
            raise VWorldSpatialError(f"WFS service status: {response_status}")
        _CACHE.put(key, payload)
        return payload


__all__ = ["BinaryResponse", "VWorldSpatialClient", "VWorldSpatialError"]
