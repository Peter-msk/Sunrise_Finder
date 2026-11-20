# -*- coding: utf-8 -*-
"""지도 WebEngine 런타임·payload 동기화 책임.

지도 초기화, 렌더러 복구, 변경 payload 전송, 사진 썸네일 지연 로딩을 UI 조립과
분리해 지도 탭의 책임과 회귀 범위를 축소한다.
"""
from __future__ import annotations

import hashlib
import json
import os

from PySide6.QtCore import QTimer, QUrl
from PySide6.QtWidgets import QTextBrowser

from sunrise_finder.constants import KAKAO_ROUTE_MAP_URL, VWORLD_MAP_URL
from sunrise_finder.models import MapMarker
from sunrise_finder.services.local_map_server import LocalMapServer
from sunrise_finder.services.photo_metadata_service import PhotoMetadataService
from sunrise_finder.services.vworld_layer_catalog import layer_by_code
from sunrise_finder.ui.web_map_bridge import WebMapBridge


class MapRuntimeMixin:
    @property
    def is_map_initialized(self) -> bool:
        return self.map_view is not None or self._map_initializing

    def _kakao_js_key(self) -> str:
        callback = getattr(self, "get_kakao_js_key_callback", None)
        if not callable(callback):
            return ""
        try:
            return str(callback() or "").strip()
        except Exception:
            return ""

    def _resolve_map_page(self) -> tuple[str, str]:
        """Return the preferred map URL and engine label for the current workflow."""
        if getattr(self, "map_content_mode", "route") == "spatial":
            # 공간분석은 기준지도와 WMS/WFS를 동일한 OpenLayers/EPSG:3857
            # 렌더링 파이프라인에서 처리한다. 서로 다른 지도엔진을 겹치면
            # 확대·DPI·타일 경계에서 픽셀 오차가 누적될 수 있으므로 금지한다.
            return VWORLD_MAP_URL, "VWorld/OpenLayers precision spatial map"
        if self._kakao_js_key():
            return KAKAO_ROUTE_MAP_URL, "Kakao Maps JavaScript"
        return VWORLD_MAP_URL, "VWorld/OpenLayers fallback"

    def reload_map_page(self) -> None:
        self.ensure_map_initialized()
        if self.map_view is None:
            return
        self.map_ready = False
        if self.map_server is not None:
            try:
                self.map_server.refresh_credentials()
            except Exception:
                pass
        self._active_map_url, self._active_map_engine = self._resolve_map_page()
        try:
            self.map_view.setUrl(QUrl(self._active_map_url))
        except RuntimeError:
            self.map_ready = False

    def ensure_map_initialized(self) -> None:
        if os.environ.get("SF_DISABLE_WEBENGINE", "").strip() == "1":
            self.map_placeholder.setText("UI 검증 모드: 지도 WebEngine 초기화를 생략했습니다.")
            return
        if self.map_view is not None or self._map_initializing:
            return
        self._map_initializing = True
        self.map_placeholder.setText("지도 엔진을 초기화하고 있습니다…")
        QTimer.singleShot(0, self._initialize_map_now)

    def notify_map_visible(self) -> None:
        """숨은 탭에서 미리 준비한 지도의 viewport를 실제 탭 크기에 맞춘다."""
        self.ensure_map_initialized()
        expression = (
            "if(window.SunriseFinderMap && "
            "typeof window.SunriseFinderMap.resizeMap === 'function')"
            "{window.SunriseFinderMap.resizeMap();}"
        )
        QTimer.singleShot(0, lambda: self._run_map_js(expression))
        QTimer.singleShot(160, lambda: self._run_map_js(expression))

    def _initialize_map_now(self) -> None:
        try:
            rendered = self._make_map_widget()
            while self.map_host_layout.count():
                item = self.map_host_layout.takeAt(0)
                widget = item.widget()
                if widget is not None:
                    widget.setParent(None)
            self.map_host_layout.addWidget(rendered, 1)
        finally:
            self._map_initializing = False

    def shutdown_map(self) -> None:
        self.map_ready = False
        if self.map_view is not None:
            try:
                self.map_view.setUrl(QUrl("about:blank"))
            except Exception:
                pass
        if self.map_server is not None:
            self.map_server.stop()
        self.map_server = None

    def _make_map_widget(self):
        try:
            from PySide6.QtWebChannel import QWebChannel
            from PySide6.QtWebEngineWidgets import QWebEngineView

            self.map_server = LocalMapServer()
            if not self.map_server.start():
                raise RuntimeError(self.map_server.last_error or "localhost 지도 서버 시작 실패")

            view = QWebEngineView()
            try:
                from PySide6.QtWebEngineCore import QWebEngineProfile, QWebEngineSettings
                settings = view.settings()
                settings.setAttribute(QWebEngineSettings.JavascriptEnabled, True)
                settings.setAttribute(QWebEngineSettings.LocalContentCanAccessRemoteUrls, True)
                settings.setAttribute(QWebEngineSettings.LocalContentCanAccessFileUrls, True)
                for attribute_name in ("WebGLEnabled", "Accelerated2dCanvasEnabled", "ScrollAnimatorEnabled"):
                    attribute = getattr(QWebEngineSettings, attribute_name, None)
                    if attribute is not None:
                        settings.setAttribute(attribute, True)
                profile = QWebEngineProfile.defaultProfile()
                cache_type = getattr(QWebEngineProfile, "DiskHttpCache", None)
                if cache_type is None:
                    cache_enum = getattr(QWebEngineProfile, "HttpCacheType", None)
                    cache_type = getattr(cache_enum, "DiskHttpCache", None) if cache_enum is not None else None
                if cache_type is not None:
                    profile.setHttpCacheType(cache_type)
                profile.setHttpCacheMaximumSize(512 * 1024 * 1024)
            except Exception:
                pass
            channel = QWebChannel(view.page())
            self.map_bridge = WebMapBridge()
            self.map_bridge.markerActionReceived.connect(self.on_marker_action_from_map)
            self.map_bridge.mapLogReceived.connect(self.on_map_log)
            self.map_bridge.photoThumbnailRequested.connect(self.on_photo_thumbnail_requested)
            channel.registerObject("sunriseBridge", self.map_bridge)
            view.page().setWebChannel(channel)
            view.loadFinished.connect(self.on_map_load_finished)
            try:
                view.page().renderProcessTerminated.connect(self._on_map_render_process_terminated)
            except Exception:
                pass
            self._active_map_url, self._active_map_engine = self._resolve_map_page()
            view.setUrl(QUrl(self._active_map_url))
            self.map_view = view
            return view
        except Exception:
            browser = QTextBrowser()
            browser.setHtml(
                "<h3>지도를 불러오지 못했습니다</h3>"
                "<p>인터넷 연결과 지도 서비스 등록정보를 확인한 뒤 다시 시도하십시오.</p>"
                "<p>문제가 계속되면 설정·도움말의 문제 해결 도구에서 실행환경을 확인하십시오.</p>"
            )
            return browser
    def _marker_payloads(self) -> list[dict]:
        rows: list[dict] = []
        for marker in self.shared_state.markers:
            rows.append({
                "point_id": marker.point_id,
                "name": marker.name,
                "x": marker.x,
                "y": marker.y,
                "address": marker.address,
                "role": marker.role,
                "team": marker.team,
                "waypoint_order": int(getattr(marker, "waypoint_order", 0) or 0),
                "visible": bool(marker.visible),
                "memo": marker.memo,
                "fixed_team_assignment": bool(getattr(marker, "fixed_team_assignment", False)),
                "fixed_route_endpoint": bool(getattr(marker, "fixed_route_endpoint", False)),
                "route_priority": bool(getattr(marker, "route_priority", False)),
            })
        return rows

    def _route_payloads(self) -> list[dict]:
        rows: list[dict] = []
        for route in self.shared_state.routes:
            try:
                rows.append(route.to_map_payload())
            except Exception:
                rows.append({
                    "route_id": route.route_id,
                    "team": route.team,
                    "route_option": route.route_option,
                    "start": route.start,
                    "waypoints": list(route.waypoints),
                    "end": route.end,
                    "total_distance_m": route.total_distance_m,
                    "total_duration_sec": route.total_duration_sec,
                    "toll_cost": route.toll_cost,
                    "provider": route.provider,
                    "status": route.status,
                    "memo": route.memo,
                    "path": [],
                    "segments": [],
                })
        return rows

    def _overlay_payloads(self) -> list[dict]:
        return [layer.to_map_payload() for layer in self.shared_state.overlays]

    def _vworld_layer_payloads(self) -> list[dict]:
        rows: list[dict] = []
        for item in getattr(self.shared_state, "vworld_layers", []):
            payload = item.to_map_payload() if hasattr(item, "to_map_payload") else dict(item)
            definition = layer_by_code(payload.get("code", ""))
            if definition is not None:
                payload.update({
                    "wms_code": definition.wms_code,
                    "wfs_code": definition.wfs_code,
                    "style": definition.style_code,
                    "title": definition.name,
                    "sld_body": definition.sld_body,
                    "note": definition.note,
                })
            else:
                code = str(payload.get("code", "")).lower()
                payload.update({"wms_code": code, "wfs_code": code, "style": code})
            rows.append(payload)
        return rows

    def _photo_payloads(self) -> list[dict]:
        # 원본 경로는 JavaScript에 전달하지 않는다. localhost 서버에는 현재 프로젝트의
        # 불투명 photo_id만 등록하고, 지도별 표시 상태가 켜진 사진만 payload로 전달한다.
        photos = list(self.shared_state.photos)
        if self.map_server is not None:
            try:
                self.map_server.register_photos(photos)
            except Exception:
                pass
        mode = str(getattr(self, "map_content_mode", "route") or "route").lower()
        if mode == "spatial":
            visible = [photo for photo in photos if bool(getattr(photo, "spatial_map_visible", False))]
        else:
            visible = [photo for photo in photos if bool(getattr(photo, "route_map_visible", False))]
        return PhotoMetadataService.map_payloads(visible, include_thumbnails=False)

    def _run_map_js(self, expression: str) -> None:
        if self.map_view is None or not self.map_ready:
            return
        try:
            self.map_view.page().runJavaScript(expression)
        except RuntimeError:
            # WebEngine 페이지가 종료되는 순간의 호출은 무시한다.
            self.map_ready = False
        except Exception:
            pass


    def _on_map_render_process_terminated(self, _status, exit_code: int) -> None:
        """WebEngine 렌더러가 종료돼도 전체 프로그램을 닫지 않고 제한적으로 복구한다."""
        self.map_ready = False
        self._map_recovery_attempts += 1
        self.page_header.set_status(f"지도 복구 중 ({exit_code})", "warning")
        if self._map_recovery_attempts <= 2 and self.map_view is not None:
            QTimer.singleShot(700, self._recover_map_page)
        else:
            self.page_header.set_status("지도 엔진 중지", "danger")

    def _recover_map_page(self) -> None:
        if self.map_view is None:
            return
        try:
            self.map_view.setUrl(QUrl(getattr(self, "_active_map_url", VWORLD_MAP_URL)))
        except RuntimeError:
            self.map_ready = False

    def on_map_load_finished(self, ok: bool) -> None:
        self.map_ready = bool(ok)
        if not ok:
            self.page_header.set_status("지도 초기화 실패", "danger")
            return
        self._map_recovery_attempts = 0
        self._map_payload_hashes.clear()
        current_path = ""
        try:
            current_path = self.map_view.url().path() if self.map_view is not None else ""
        except Exception:
            current_path = ""
        if current_path.endswith("/route_map.html"):
            actual_engine = "Kakao Maps JavaScript"
        elif current_path.endswith("/spatial_map.html"):
            actual_engine = "Kakao base + VWorld WMS"
        else:
            actual_engine = "VWorld/OpenLayers"
        self._active_map_engine = actual_engine
        config = {
            "mapEngine": actual_engine,
            "kakaoJsKey": self._kakao_js_key() if actual_engine.startswith("Kakao") else "",
            "markers": self._marker_payloads(),
            "routes": self._route_payloads(),
            "overlays": self._overlay_payloads(),
            "photos": self._photo_payloads(),
            "vworldLayers": self._vworld_layer_payloads(),
            "contentMode": getattr(self, "map_content_mode", "route"),
            "analysisMode": (
                str(self.analysis_mode.currentData() or "both")
                if getattr(self, "map_content_mode", "route") == "spatial" and hasattr(self, "analysis_mode")
                else "both"
            ),
        }
        js = "window.SunriseFinderMap && window.SunriseFinderMap.init(%s);" % json.dumps(config, ensure_ascii=False)
        self._run_map_js(js)
        for _kind, _payload in (("markers", config["markers"]), ("routes", config["routes"]), ("overlays", config["overlays"]), ("photos", config["photos"]), ("vworldLayers", config["vworldLayers"])):
            _raw = json.dumps(_payload, ensure_ascii=False, separators=(",", ":"))
            self._map_payload_hashes[_kind] = hashlib.sha256(_raw.encode("utf-8", errors="replace")).hexdigest()
        if getattr(self, "map_content_mode", "route") == "spatial":
            self.page_header.set_status(
                f"사업구간·레이어 {len(self.shared_state.overlays)} · 공간결과 {len(self.shared_state.spatial_results)}",
                "success",
            )
        else:
            self.page_header.set_status(
                f"지점 {len(self.shared_state.markers)} · 경로 {len(self.shared_state.routes)}",
                "success",
            )
        if self._pending_photo_id:
            photo_id = self._pending_photo_id
            self._pending_photo_id = ""
            QTimer.singleShot(450, lambda: self.focus_photo(photo_id))


    def on_map_log(self, message: str) -> None:
        # 지도 HTML의 상태 메시지는 필요 시 추후 상태바와 연결한다.
        _ = message

    @staticmethod
    def _normalize_waypoint_orders(markers, team: str) -> None:
        waypoints = [m for m in markers if m.team == team and m.role == "경유지" and m.visible]
        waypoints.sort(key=lambda m: (
            not bool(getattr(m, "route_priority", False)),
            int(getattr(m, "waypoint_order", 0) or 0) <= 0,
            int(getattr(m, "waypoint_order", 0) or 0), str(m.point_id),
        ))
        for index, marker in enumerate(waypoints, start=1):
            marker.waypoint_order = index
        for marker in markers:
            if marker.team == team and marker.role != "경유지":
                marker.waypoint_order = 0

    def _invalidate_routes_for_teams(self, teams: set[str]) -> None:
        if not teams:
            return
        self.shared_state.routes = [r for r in self.shared_state.routes if r.team not in teams]
        self.shared_state.team_summaries = [r for r in self.shared_state.team_summaries if r.team not in teams]
        self.shared_state.route_constraint_findings = [
            finding for finding in self.shared_state.route_constraint_findings
            if finding.team not in teams
        ]

    def on_marker_action_from_map(self, payload: str) -> None:
        try:
            data = json.loads(payload or "{}")
        except Exception:
            return
        point_id = str(data.get("point_id", ""))
        if not point_id:
            return
        target: MapMarker | None = next((m for m in self.shared_state.markers if str(m.point_id) == point_id), None)
        if target is None:
            return

        if "fixed_team_assignment" in data:
            raw_fixed = data.get("fixed_team_assignment")
            target.fixed_team_assignment = (
                raw_fixed if isinstance(raw_fixed, bool)
                else str(raw_fixed or "").strip().lower() in {"1", "true", "yes", "y"}
            )
            self.refresh(push_map=True)
            if hasattr(self, "page_header"):
                label = "팀 배정 고정" if target.fixed_team_assignment else "팀 배정 고정 해제"
                self.page_header.set_status(f"{target.name or target.point_id} · {label}", "info")
            callback = getattr(self, "state_changed", None)
            if callable(callback):
                callback()
            return

        if "fixed_route_endpoint" in data:
            raw_fixed = data.get("fixed_route_endpoint")
            requested_fixed = (
                raw_fixed if isinstance(raw_fixed, bool)
                else str(raw_fixed or "").strip().lower() in {"1", "true", "yes", "y"}
            )
            target.fixed_route_endpoint = bool(requested_fixed and target.role in {"시점", "종점"})
            self.refresh(push_map=True)
            if hasattr(self, "page_header"):
                label = "출발·복귀지와 소속팀 고정" if target.fixed_route_endpoint else "출발·복귀지 고정 해제"
                self.page_header.set_status(f"{target.name or target.point_id} · {label}", "info")
            callback = getattr(self, "state_changed", None)
            if callable(callback):
                callback()
            return

        if "route_priority" in data:
            raw_priority = data.get("route_priority")
            target.route_priority = (
                raw_priority if isinstance(raw_priority, bool)
                else str(raw_priority or "").strip().lower() in {"1", "true", "yes", "y"}
            )
            self._normalize_waypoint_orders(self.shared_state.markers, target.team)
            self._invalidate_routes_for_teams({target.team})
            self.refresh(push_map=True)
            if hasattr(self, "page_header"):
                label = "우선 조사 지점 지정" if target.route_priority else "우선 조사 해제"
                self.page_header.set_status(f"{target.name or target.point_id} · {label} · 경로 재분석 필요", "info")
            callback = getattr(self, "state_changed", None)
            if callable(callback):
                callback()
            return

        old_team = target.team
        affected_teams = {old_team}
        if data.get("team"):
            target.team = str(data["team"])
            affected_teams.add(target.team)

        requested_role = str(data.get("role") or "")
        if requested_role in {"시점", "종점"}:
            locked_endpoint = next((
                marker for marker in self.shared_state.markers
                if marker is not target and marker.team == target.team
                and marker.role == requested_role
                and bool(getattr(marker, "fixed_route_endpoint", False))
            ), None)
            if locked_endpoint is not None:
                if hasattr(self, "page_header"):
                    self.page_header.set_status(
                        f"{locked_endpoint.name or locked_endpoint.point_id}의 고정 출발·복귀지를 먼저 해제하세요.",
                        "warning",
                    )
                return
            for marker in self.shared_state.markers:
                if marker is not target and marker.team == target.team and marker.role == requested_role:
                    marker.role = "경유지"
                    marker.waypoint_order = 999999
            target.role = requested_role
            target.waypoint_order = 0
            target.visible = True
        elif requested_role:
            target.fixed_route_endpoint = False
            target.role = requested_role
            if requested_role == "경유지":
                if int(getattr(target, "waypoint_order", 0) or 0) <= 0:
                    target.waypoint_order = 999999
                target.visible = True
            else:
                target.waypoint_order = 0

        if "waypoint_move" in data and target.role == "경유지":
            self._normalize_waypoint_orders(self.shared_state.markers, target.team)
            waypoints = [m for m in self.shared_state.markers if m.team == target.team and m.role == "경유지" and m.visible]
            waypoints.sort(key=lambda m: int(getattr(m, "waypoint_order", 0) or 0))
            try:
                current = waypoints.index(target)
                destination = max(0, min(len(waypoints) - 1, current + int(data.get("waypoint_move") or 0)))
                if destination != current:
                    other = waypoints[destination]
                    target.waypoint_order, other.waypoint_order = other.waypoint_order, target.waypoint_order
            except (ValueError, TypeError):
                pass
        elif "waypoint_order" in data and target.role == "경유지":
            try:
                target.waypoint_order = max(1, int(data.get("waypoint_order") or 1))
            except (TypeError, ValueError):
                pass

        if "visible" in data:
            target.visible = bool(data["visible"])
        if "memo" in data:
            target.memo = str(data["memo"] or "")

        for team in affected_teams:
            self._normalize_waypoint_orders(self.shared_state.markers, team)
        self._invalidate_routes_for_teams(affected_teams)
        manual_mode = getattr(self, "set_manual_route_mode", None)
        if callable(manual_mode):
            manual_mode()
        self.refresh(push_map=True)
        if hasattr(self, "page_header"):
            try:
                self.page_header.set_status("마커 순서 변경 · 경로 재분석 필요", "warning")
            except Exception:
                pass
        callback = getattr(self, "state_changed", None)
        if callable(callback):
            callback()

    def _push_payload_to_map(self, kind: str, payload_obj, js_method: str, *, force: bool = False) -> bool:
        payload = json.dumps(payload_obj, ensure_ascii=False, separators=(",", ":"))
        signature = hashlib.sha256(payload.encode("utf-8", errors="replace")).hexdigest()
        if not force and self._map_payload_hashes.get(kind) == signature:
            return False
        self._map_payload_hashes[kind] = signature
        self._run_map_js(f"window.SunriseFinderMap && window.SunriseFinderMap.{js_method}({payload});")
        return True

    def _push_markers_to_map(self, *, force: bool = False) -> None:
        self._push_payload_to_map("markers", self._marker_payloads(), "setMarkers", force=force)

    def _push_routes_to_map(self, *, force: bool = False) -> None:
        self._push_payload_to_map("routes", self._route_payloads(), "setRoutes", force=force)

    def _push_overlays_to_map(self, *, force: bool = False) -> None:
        self._push_payload_to_map("overlays", self._overlay_payloads(), "setOverlays", force=force)

    def _push_vworld_layers_to_map(self, *, force: bool = False) -> None:
        payload = self._vworld_layer_payloads()
        self._push_payload_to_map("vworldLayers", payload, "setVWorldLayers", force=force)

    def _push_photos_to_map(self, *, force: bool = False) -> None:
        self._push_payload_to_map("photos", self._photo_payloads(), "setPhotos", force=force)

    def _schedule_map_push(self, *parts: str) -> None:
        if not self.map_ready:
            return
        self._pending_map_parts.update(parts or ("markers", "routes", "overlays", "photos", "vworldLayers"))
        self._map_push_timer.start()

    def _flush_pending_map_push(self) -> None:
        if not self.map_ready:
            self._pending_map_parts.clear()
            return
        parts = set(self._pending_map_parts)
        self._pending_map_parts.clear()
        if "markers" in parts: self._push_markers_to_map()
        if "routes" in parts: self._push_routes_to_map()
        if "overlays" in parts: self._push_overlays_to_map()
        if "photos" in parts: self._push_photos_to_map()
        if "vworldLayers" in parts: self._push_vworld_layers_to_map()

    def focus_photo(self, photo_id: str) -> None:
        self.ensure_map_initialized()
        if not self.map_ready:
            self._pending_photo_id = str(photo_id)
            return
        # 지도별 표시 상태 변경 직후에도 마커 payload를 먼저 확정한 뒤 팝업을 연다.
        # 썸네일은 localhost endpoint가 백그라운드에서 제공하며 WebChannel은 예비 경로다.
        self._push_photos_to_map(force=True)
        expression = "window.SunriseFinderMap && window.SunriseFinderMap.focusPhoto(%s);" % json.dumps(str(photo_id))
        QTimer.singleShot(80, lambda: self._run_map_js(expression))

    def on_photo_thumbnail_requested(self, photo_id: str) -> None:
        photo_id = str(photo_id or "")
        if not photo_id or photo_id in self._thumbnail_inflight:
            return
        photo = next((p for p in self.shared_state.photos if str(p.photo_id) == photo_id), None)
        if photo is None:
            return
        self._thumbnail_inflight.add(photo_id)
        try:
            payload = PhotoMetadataService.map_payload(photo, include_thumbnail=True)
            raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
            self._run_map_js(f"window.SunriseFinderMap && window.SunriseFinderMap.upsertPhoto({raw});")
        finally:
            self._thumbnail_inflight.discard(photo_id)
