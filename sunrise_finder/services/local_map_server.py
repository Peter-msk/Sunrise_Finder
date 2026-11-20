# -*- coding: utf-8 -*-
"""Sunrise Finder localhost map server and VWorld credential-safe proxy."""
from __future__ import annotations

import base64
import http.server
import json
import re
import socket
import socketserver
import sys
import threading
from pathlib import Path
from typing import Optional
from urllib.parse import parse_qs, unquote, urlparse

from ..clients.vworld_spatial import VWorldSpatialClient, VWorldSpatialError
from ..constants import LOCAL_MAP_SERVER_HOST, LOCAL_MAP_SERVER_PORT, VWORLD_MAP_URL
from ..security.api_keys import load_api_key_map
from .photo_metadata_service import PhotoMetadataService


class _ReusableTCPServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True
    request_queue_size = 64


class LocalMapServer:
    """Serves map assets and proxies authenticated VWorld calls from Python.

    Multiple top-level map tabs share one localhost server. Each WebEngine view keeps
    its own WebChannel and JavaScript state, while WMTS/WMS/WFS traffic uses the same
    credential-safe Python proxy.
    """

    _shared_lock = threading.RLock()
    _shared_httpd: Optional[_ReusableTCPServer] = None
    _shared_thread: Optional[threading.Thread] = None
    _shared_refcount = 0
    _shared_vworld: Optional[VWorldSpatialClient] = None
    _shared_basemap_key: str = ""
    _shared_photo_records: dict[str, object] = {}

    def __init__(self, host: str = LOCAL_MAP_SERVER_HOST, port: int = LOCAL_MAP_SERVER_PORT):
        self.host = host
        self.port = int(port)
        self.web_dir = self._find_web_dir()
        self._httpd: Optional[_ReusableTCPServer] = None
        self._thread: Optional[threading.Thread] = None
        self.last_error = ""
        self._joined_shared = False
        keys, _ = load_api_key_map()
        self.vworld = VWorldSpatialClient(
            keys.get("VWORLD_API_KEY", ""),
            api_domain=keys.get("VWORLD_API_DOMAIN", ""),
        )
        self.basemap_key = str(
            keys.get("VWORLD_BASEMAP_API_KEY", "") or keys.get("VWORLD_API_KEY", "")
        ).strip()

    @property
    def url(self) -> str:
        return VWORLD_MAP_URL

    def refresh_credentials(self) -> None:
        """Refresh the shared VWorld client after the sidecar key file changes."""
        keys, _ = load_api_key_map()
        client = VWorldSpatialClient(
            keys.get("VWORLD_API_KEY", ""),
            api_domain=keys.get("VWORLD_API_DOMAIN", ""),
        )
        basemap_key = str(
            keys.get("VWORLD_BASEMAP_API_KEY", "") or keys.get("VWORLD_API_KEY", "")
        ).strip()
        self.vworld = client
        self.basemap_key = basemap_key
        with self.__class__._shared_lock:
            self.__class__._shared_vworld = client
            self.__class__._shared_basemap_key = basemap_key

    def _active_vworld(self) -> VWorldSpatialClient:
        return self.__class__._shared_vworld or self.vworld

    def _active_basemap_key(self) -> str:
        return self.__class__._shared_basemap_key or self.basemap_key

    @classmethod
    def register_photos(cls, photos) -> None:
        """Replace the shared photo-id registry with the current project photos.

        The browser receives only an opaque photo_id. Absolute source paths remain in
        Python memory and are never serialized into the map payload.
        """
        records: dict[str, object] = {}
        for photo in list(photos or []):
            photo_id = str(getattr(photo, "photo_id", "") or "").strip()
            if photo_id and re.fullmatch(r"[A-Za-z0-9_-]{6,80}", photo_id):
                records[photo_id] = photo
        with cls._shared_lock:
            cls._shared_photo_records = records

    @classmethod
    def _photo_thumbnail_bytes(cls, photo_id: str) -> bytes | None:
        photo_id = str(photo_id or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]{6,80}", photo_id):
            return None
        with cls._shared_lock:
            photo = cls._shared_photo_records.get(photo_id)
        if photo is None:
            return None
        data_uri = PhotoMetadataService.thumbnail_data_uri(photo, (420, 300))
        prefix = "data:image/jpeg;base64,"
        if not data_uri.startswith(prefix):
            return None
        try:
            payload = base64.b64decode(data_uri[len(prefix):], validate=True)
        except Exception:
            return None
        return payload if payload.startswith(b"\xff\xd8") else None

    @staticmethod
    def _candidate_web_dirs() -> list[Path]:
        candidates: list[Path] = []
        meipass = getattr(sys, "_MEIPASS", "")
        if meipass:
            candidates.extend([Path(meipass) / "sunrise_finder" / "web", Path(meipass) / "web"])
        candidates.extend([Path(__file__).resolve().parents[1] / "web", Path.cwd() / "sunrise_finder" / "web"])
        if getattr(sys, "frozen", False):
            candidates.append(Path(sys.executable).resolve().parent / "sunrise_finder" / "web")
        unique: list[Path] = []
        for item in candidates:
            try:
                item = item.resolve()
            except Exception:
                pass
            if item not in unique:
                unique.append(item)
        return unique

    @classmethod
    def _find_web_dir(cls) -> Path:
        required = ("map.html", "map.js", "route_map.html", "route_map.js", "spatial_map.html", "spatial_map.js", "map_contracts.js", "map.css")
        for folder in cls._candidate_web_dirs():
            if all((folder / name).exists() for name in required):
                return folder
        return Path(__file__).resolve().parents[1] / "web"

    def _handler_class(self):
        owner = self
        directory = str(self.web_dir)

        class Handler(http.server.SimpleHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            def __init__(self, *args, **kwargs):
                super().__init__(*args, directory=directory, **kwargs)

            def log_message(self, format: str, *args) -> None:  # noqa: A003
                return

            def end_headers(self) -> None:
                path = urlparse(self.path).path.lower()
                if path.startswith(("/vworld/wmts/", "/vworld/wmts-fast/")):
                    self.send_header("Cache-Control", "private, max-age=21600")
                elif path in {"/vworld/wms", "/vworld/wms-fast"}:
                    self.send_header("Cache-Control", "private, max-age=600")
                elif path.startswith("/api/") or path == "/vworld/wfs":
                    self.send_header("Cache-Control", "no-store")
                elif path.endswith((".js", ".css", ".png", ".jpg", ".jpeg", ".svg", ".ico")):
                    self.send_header("Cache-Control", "public, max-age=86400")
                elif path.endswith(".html"):
                    self.send_header("Cache-Control", "no-cache")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Connection", "keep-alive")
                super().end_headers()

            def _send_error_json(self, status: int, code: str, detail: str) -> None:
                payload = json.dumps({"status": "ERROR", "code": code, "detail": detail}, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def _send_binary(self, result) -> None:
                self.send_response(result.status_code)
                self.send_header("Content-Type", result.content_type)
                self.send_header("Content-Length", str(len(result.body)))
                self.end_headers()
                self.wfile.write(result.body)

            def do_GET(self) -> None:  # noqa: N802
                parsed = urlparse(self.path)
                try:
                    if parsed.path.startswith("/api/photo-thumbnail/"):
                        photo_id = unquote(parsed.path.rsplit("/", 1)[-1])
                        body = owner._photo_thumbnail_bytes(photo_id)
                        if not body:
                            self._send_error_json(404, "PHOTO_NOT_FOUND", "Registered photo thumbnail is unavailable")
                            return
                        self.send_response(200)
                        self.send_header("Content-Type", "image/jpeg")
                        self.send_header("Content-Length", str(len(body)))
                        self.send_header("Cache-Control", "private, max-age=600")
                        self.end_headers()
                        self.wfile.write(body)
                        return
                    if parsed.path == "/api/map-status":
                        body = json.dumps({
                            "engine": "VWorld/OpenLayers", "proxy": "WMTS/WMS direct redirect + Python fallback",
                            "vworld_key": "configured" if owner._active_vworld().api_key else "missing",
                            "basemap_fast_path": "configured" if owner._active_basemap_key() else "missing",
                        }, ensure_ascii=False).encode("utf-8")
                        self.send_response(200)
                        self.send_header("Content-Type", "application/json; charset=utf-8")
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
                        return
                    if parsed.path.startswith("/vworld/wmts-fast/"):
                        parts = parsed.path.strip("/").split("/")
                        if len(parts) != 6:
                            self._send_error_json(400, "BAD_WMTS_PATH", "Expected layer/z/x/y.ext")
                            return
                        key = owner._active_basemap_key()
                        if not key:
                            self._send_error_json(503, "NO_BASEMAP_KEY", "VWorld basemap key is not configured")
                            return
                        layer, z, x, y_ext = parts[2], parts[3], parts[4], parts[5]
                        y, ext = (y_ext.split(".", 1) + ["png"])[:2]
                        # Redirect lets Qt WebEngine download the tile directly while
                        # the API key remains outside the JavaScript configuration.
                        location = f"https://api.vworld.kr/req/wmts/1.0.0/{key}/{layer}/{int(z)}/{int(y)}/{int(x)}.{ext}"
                        self.send_response(302)
                        self.send_header("Location", location)
                        self.send_header("Cache-Control", "private, max-age=21600")
                        self.send_header("Referrer-Policy", "strict-origin-when-cross-origin")
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    if parsed.path.startswith("/vworld/wmts/"):
                        parts = parsed.path.strip("/").split("/")
                        if len(parts) != 6:
                            self._send_error_json(400, "BAD_WMTS_PATH", "Expected layer/z/x/y.ext")
                            return
                        layer, z, x, y_ext = parts[2], parts[3], parts[4], parts[5]
                        y = y_ext.split(".", 1)[0]
                        self._send_binary(owner._active_vworld().wmts_tile(layer, int(z), int(x), int(y)))
                        return
                    if parsed.path == "/vworld/wms-fast":
                        params = {k: values[-1] for k, values in parse_qs(parsed.query).items() if values}
                        location = owner._active_vworld().wms_redirect_url(params)
                        self.send_response(302)
                        self.send_header("Location", location)
                        self.send_header("Cache-Control", "private, max-age=600")
                        self.send_header("Referrer-Policy", "strict-origin-when-cross-origin")
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    if parsed.path == "/vworld/wms":
                        params = {k: values[-1] for k, values in parse_qs(parsed.query).items() if values}
                        self._send_binary(owner._active_vworld().wms_image(params))
                        return
                    if parsed.path == "/vworld/wfs":
                        q = {k: values[-1] for k, values in parse_qs(parsed.query).items() if values}
                        bbox_values = [float(v) for v in str(q.get("bbox", "")).split(",")[:4]]
                        if len(bbox_values) != 4:
                            self._send_error_json(400, "BAD_BBOX", "bbox must contain minx,miny,maxx,maxy")
                            return
                        payload = owner._active_vworld().wfs_features(
                            q.get("typename", ""), tuple(bbox_values),
                            srs_name=q.get("srsname", "EPSG:4326"),
                            max_features=int(q.get("maxfeatures", "1000")),
                        )
                        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                        self.send_response(200)
                        self.send_header("Content-Type", "application/geo+json; charset=utf-8")
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
                        return
                except VWorldSpatialError as exc:
                    self._send_error_json(502, "VWORLD_ERROR", str(exc))
                    return
                except Exception as exc:
                    self._send_error_json(500, "MAP_PROXY_ERROR", str(exc))
                    return
                super().do_GET()

        return Handler

    def start(self) -> bool:
        if self._joined_shared:
            return True
        if not self.web_dir.exists():
            self.last_error = f"Map resource folder not found: {self.web_dir}"
            return False
        self.refresh_credentials()
        with self.__class__._shared_lock:
            if self.__class__._shared_httpd is not None:
                self._httpd = self.__class__._shared_httpd
                self._thread = self.__class__._shared_thread
                self.__class__._shared_refcount += 1
                self._joined_shared = True
                return True
            try:
                httpd = _ReusableTCPServer((self.host, self.port), self._handler_class())
                thread = threading.Thread(
                    target=httpd.serve_forever,
                    name="SunriseFinderLocalMapServer",
                    daemon=True,
                )
                thread.start()
                self.__class__._shared_httpd = httpd
                self.__class__._shared_thread = thread
                self.__class__._shared_refcount = 1
                self._httpd = httpd
                self._thread = thread
                self._joined_shared = True
                return True
            except OSError as exc:
                self.last_error = f"Local map server port {self.port} unavailable: {exc}"
                self._httpd = None
                return False
            except Exception as exc:
                self.last_error = f"Local map server start failed: {exc}"
                self._httpd = None
                return False

    def stop(self) -> None:
        with self.__class__._shared_lock:
            if not self._joined_shared:
                self._httpd = None
                self._thread = None
                return
            self._joined_shared = False
            self.__class__._shared_refcount = max(0, self.__class__._shared_refcount - 1)
            if self.__class__._shared_refcount > 0:
                self._httpd = None
                self._thread = None
                return
            httpd = self.__class__._shared_httpd
            self.__class__._shared_httpd = None
            self.__class__._shared_thread = None
            self.__class__._shared_vworld = None
            self.__class__._shared_basemap_key = ""
            self.__class__._shared_photo_records = {}
            try:
                if httpd is not None:
                    httpd.shutdown()
                    httpd.server_close()
            except Exception:
                pass
            finally:
                self._httpd = None
                self._thread = None

    @classmethod
    def probe_port_available(cls, host: str = LOCAL_MAP_SERVER_HOST, port: int = LOCAL_MAP_SERVER_PORT) -> bool:
        if cls._shared_httpd is not None:
            return True
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(0.5)
            try:
                sock.bind((host, int(port)))
                return True
            except OSError:
                return False


__all__ = ["LocalMapServer"]
