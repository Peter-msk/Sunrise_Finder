(function () {
  'use strict';

  const state = {
    config: {}, map: null, pyBridge: null, sdkLoading: false, initialized: false,
    markers: [], routes: [], overlays: [], photos: [], vworldLayers: [],
    markerItems: [], routeItems: [], overlayItems: [], photoItems: [],
    olLoading: false, wmsMap: null, wmsLayers: [], wmsSyncTimer: null, wmsRevealTimer: null, wmsVisible: true,
    infoOverlay: null, activeMapType: 'ROADMAP',
    focusedRouteId: null, focusedRouteTeam: null,
    pendingInit: null, fallbackStarted: false,
    pendingBridgeCalls: [], lastPopupMarkerId: null, popupElement: null,
    activePhotoId: null, photoThumbnailStatus: {}, photoThumbnailRetries: {},
    analysisMode: 'both', popupCloseBlockedUntil: 0, lastPhotoActivationAt: 0
  };

  function byId(id) { return document.getElementById(id); }
  function safeText(value) { return value === undefined || value === null ? '' : String(value); }
  function escapeHtml(value) {
    return safeText(value).replace(/[&<>'"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;',"'":'&#39;','"':'&quot;'})[c]);
  }
  function numberValue(value) { const n = Number(value); return Number.isFinite(n) ? n : null; }
  function normalizePayload(kind, values) {
    try {
      if (window.SunriseFinderContracts && window.SunriseFinderContracts.normalizeArray) {
        return window.SunriseFinderContracts.normalizeArray(kind, values);
      }
    } catch (e) {}
    return Array.isArray(values) ? values : [];
  }
  function status(text) {
    const el = byId('statusText');
    if (el) el.textContent = text;
    try { if (state.pyBridge && state.pyBridge.log) state.pyBridge.log(text); } catch (e) {}
  }
  function flushBridgeCalls() {
    if (!state.pyBridge || !state.pyBridge.markerAction) return;
    const calls = state.pendingBridgeCalls.splice(0);
    calls.forEach(payload => {
      try { state.pyBridge.markerAction(JSON.stringify(payload)); } catch (e) {}
    });
  }
  function initWebChannel() {
    if (typeof QWebChannel === 'undefined' || typeof qt === 'undefined' || !qt.webChannelTransport) return;
    new QWebChannel(qt.webChannelTransport, channel => {
      state.pyBridge = channel.objects.sunriseBridge || null;
      flushBridgeCalls();
    });
  }

  function sdkFallback(reason) {
    if (state.fallbackStarted) return;
    state.fallbackStarted = true;
    status('카카오 기본지도 연결 실패 · VWorld 지도로 전환');
    try { if (state.pyBridge && state.pyBridge.log) state.pyBridge.log('KAKAO_MAP_FALLBACK:' + safeText(reason)); } catch (e) {}
    window.setTimeout(() => window.location.replace('/map.html?fallback=kakao-spatial'), 120);
  }

  function ensureKakao(config, callback) {
    if (window.kakao && window.kakao.maps) {
      window.kakao.maps.load(callback);
      return;
    }
    if (state.sdkLoading) {
      window.setTimeout(() => ensureKakao(config, callback), 60);
      return;
    }
    const key = safeText(config && config.kakaoJsKey).trim();
    if (!key) {
      sdkFallback('missing-key');
      return;
    }
    state.sdkLoading = true;
    status('카카오 지도 SDK 로딩 중');
    const script = document.createElement('script');
    script.async = true;
    script.src = 'https://dapi.kakao.com/v2/maps/sdk.js?autoload=false&appkey=' + encodeURIComponent(key);
    script.onload = () => {
      state.sdkLoading = false;
      if (!(window.kakao && window.kakao.maps)) {
        sdkFallback('sdk-unavailable');
        return;
      }
      window.kakao.maps.load(callback);
    };
    script.onerror = () => {
      state.sdkLoading = false;
      sdkFallback('sdk-load-error');
    };
    document.head.appendChild(script);
  }

  function loadScript(url) {
    return new Promise((resolve, reject) => {
      const script = document.createElement('script');
      script.src = url; script.async = true; script.onload = resolve; script.onerror = reject;
      document.head.appendChild(script);
    });
  }
  function loadCss(url) {
    if (document.querySelector('link[data-sf-ol="1"]')) return;
    const link = document.createElement('link'); link.rel = 'stylesheet'; link.href = url; link.dataset.sfOl = '1'; document.head.appendChild(link);
  }
  function ensureOpenLayers(callback) {
    if (window.ol && window.ol.Map) { callback(); return; }
    if (state.olLoading) { window.setTimeout(() => ensureOpenLayers(callback), 80); return; }
    state.olLoading = true;
    status('WMS 오버레이 엔진 준비 중');
    loadCss('https://cdn.jsdelivr.net/npm/ol@10.6.1/ol.css');
    loadScript('https://cdn.jsdelivr.net/npm/ol@10.6.1/dist/ol.js')
      .catch(() => { loadCss('https://unpkg.com/ol@10.6.1/ol.css'); return loadScript('https://unpkg.com/ol@10.6.1/dist/ol.js'); })
      .then(() => { state.olLoading = false; callback(); })
      .catch(() => { state.olLoading = false; status('WMS 오버레이 엔진 로딩 실패'); });
  }
  function ensureWmsMap() {
    if (state.wmsMap) return true;
    if (!(window.ol && ol.Map)) return false;
    const target = byId('wmsOverlay');
    if (!target) return false;
    target.innerHTML = '';
    state.wmsMap = new ol.Map({
      target: target,
      pixelRatio: 1,
      layers: [],
      view: new ol.View({center: ol.proj.fromLonLat([127.75, 36.35]), zoom: 7, minZoom: 3, maxZoom: 20}),
      controls: [], interactions: []
    });
    return true;
  }
  function analysisRing() {
    const preferredRole = state.analysisMode === 'internal' ? 'project_boundary' : 'buffer';
    const roles = preferredRole === 'buffer' ? ['buffer', 'project_boundary'] : ['project_boundary'];
    for (const role of roles) {
      for (const layer of state.overlays) {
        if (layer.visible === false || layer.analysis_role !== role) continue;
        for (const feature of (layer.features || [])) {
          if (safeText(feature.kind).toLowerCase() !== 'polygon') continue;
          const coords = Array.isArray(feature.coordinates) ? feature.coordinates : [];
          const ring = Array.isArray(coords[0] && coords[0][0]) ? coords[0] : coords;
          if (ring.length >= 3) return ring;
        }
      }
    }
    return [];
  }
  function bufferRing() { return analysisRing(); }
  function bufferExtent3857() {
    const ring = analysisRing();
    if (!ring.length || !(window.ol && ol.proj)) return null;
    const extent = ol.extent.createEmpty();
    ring.forEach(coord => {
      const x = numberValue(coord && coord[0]), y = numberValue(coord && coord[1]);
      if (x !== null && y !== null) ol.extent.extendCoordinate(extent, ol.proj.fromLonLat([x, y]));
    });
    return ol.extent.isEmpty(extent) ? null : extent;
  }
  function updateWmsClip() {
    const target = byId('wmsOverlay');
    if (!target || !state.map) return;
    const ring = analysisRing();
    const projection = state.map.getProjection && state.map.getProjection();
    if (!ring.length || !projection || !projection.pointFromCoords) {
      target.style.clipPath = 'none'; target.style.webkitClipPath = 'none'; return;
    }
    const width = Math.max(1, target.clientWidth), height = Math.max(1, target.clientHeight);
    const step = Math.max(1, Math.ceil(ring.length / 180));
    const points = [];
    for (let i = 0; i < ring.length; i += step) {
      const coord = ring[i];
      const x = numberValue(coord && coord[0]), y = numberValue(coord && coord[1]);
      if (x === null || y === null) continue;
      const point = projection.pointFromCoords(new kakao.maps.LatLng(y, x));
      if (!point) continue;
      points.push((point.x / width * 100).toFixed(3) + '% ' + (point.y / height * 100).toFixed(3) + '%');
    }
    if (points.length >= 3) {
      const value = 'polygon(' + points.join(',') + ')';
      target.style.clipPath = value; target.style.webkitClipPath = value;
    } else {
      target.style.clipPath = 'none'; target.style.webkitClipPath = 'none';
    }
  }
  function syncWmsView() {
    if (!state.map || !state.wmsMap || !(window.ol && ol.proj)) return;
    const bounds = state.map.getBounds();
    const center = state.map.getCenter();
    const target = byId('wmsOverlay');
    if (!bounds || !center || !target) return;
    state.wmsMap.updateSize();
    const sw = bounds.getSouthWest(), ne = bounds.getNorthEast();
    const swm = ol.proj.fromLonLat([sw.getLng(), sw.getLat()]);
    const nem = ol.proj.fromLonLat([ne.getLng(), ne.getLat()]);
    const resolution = Math.max(Math.abs(nem[0]-swm[0]) / Math.max(1,target.clientWidth), Math.abs(nem[1]-swm[1]) / Math.max(1,target.clientHeight));
    const view = state.wmsMap.getView();
    view.setCenter(ol.proj.fromLonLat([center.getLng(), center.getLat()]));
    if (Number.isFinite(resolution) && resolution > 0) view.setResolution(resolution);
    updateWmsClip();
    target.style.opacity = '0';
    if (state.wmsRevealTimer) window.clearTimeout(state.wmsRevealTimer);
    let revealed = false;
    const reveal = () => {
      if (revealed) return;
      revealed = true;
      if (state.wmsRevealTimer) window.clearTimeout(state.wmsRevealTimer);
      target.style.opacity = state.wmsVisible ? '1' : '0';
    };
    try { state.wmsMap.once('rendercomplete', reveal); } catch (e) {}
    state.wmsMap.renderSync();
    state.wmsRevealTimer = window.setTimeout(reveal, 1200);
  }
  function scheduleWmsSync(delay) {
    if (state.wmsSyncTimer) window.clearTimeout(state.wmsSyncTimer);
    state.wmsSyncTimer = window.setTimeout(syncWmsView, Number.isFinite(delay) ? delay : 100);
  }
  function pauseWmsOverlay() {
    const target = byId('wmsOverlay');
    if (target) target.style.opacity = '0';
  }
  function clearWmsLayers() {
    if (!state.wmsMap) return;
    state.wmsLayers.forEach(layer => { try { state.wmsMap.removeLayer(layer); } catch (e) {} });
    state.wmsLayers = [];
  }
  function setVWorldLayers(values) {
    state.vworldLayers = normalizePayload('vworldLayers', values);
    const visibleItems = state.vworldLayers.filter(item => item.visible !== false && safeText(item.wms_code || item.code));
    if (!visibleItems.length) {
      clearWmsLayers();
      const target = byId('wmsOverlay'); if (target) target.style.opacity = '0';
      status('WMS 지도 레이어 선택 없음');
      return;
    }
    ensureOpenLayers(() => {
      if (!ensureWmsMap()) return;
      clearWmsLayers();
      state.wmsVisible = true;
      const extent = bufferExtent3857();
      let index = 0, loaded = 0, failed = 0;
      status('카카오 기본지도 유지 · WMS ' + visibleItems.length + '개 대기 로딩');
      const addNext = () => {
        if (index >= visibleItems.length) { scheduleWmsSync(40); return; }
        const item = visibleItems[index++];
        const code = safeText(item.wms_code || item.code).toLowerCase();
        const style = safeText(item.style || code).toLowerCase();
        const label = safeText(item.title || item.name || code);
        const params = {LAYERS:code, FORMAT:'image/png', TRANSPARENT:'TRUE', VERSION:'1.3.0', CRS:'EPSG:900913', EXCEPTIONS:'text/xml', TITLE:label, TILED:'TRUE'};
        if(style) params.STYLES=style;
        const source = new ol.source.TileWMS({url:'/vworld/wms?', params, projection:'EPSG:3857', crossOrigin:'anonymous', hidpi:false, transition:0, wrapX:false});
        let settled = false;
        source.on('tileloadend', () => { if (settled) return; settled = true; loaded += 1; status('WMS 표시: ' + label + ' (' + loaded + '/' + visibleItems.length + ')'); });
        source.on('tileloaderror', () => { if (settled) return; settled = true; failed += 1; status('WMS 실패: ' + label + ' · 권한·도메인·레이어 코드를 확인하세요.'); });
        const layer = new ol.layer.Tile({source, opacity:Number(item.opacity || 0.55), visible:true, preload:0, extent:extent || undefined, updateWhileAnimating:false, updateWhileInteracting:false});
        layer.setZIndex(5 + index);
        state.wmsMap.addLayer(layer); state.wmsLayers.push(layer);
        if (item.sld_body) {
          const labelParams = Object.assign({}, params, {SLD_BODY:item.sld_body});
          const labelSource = new ol.source.TileWMS({url:'/vworld/wms?', params:labelParams, projection:'EPSG:3857', crossOrigin:'anonymous', hidpi:false, transition:0, wrapX:false});
          const labelLayer = new ol.layer.Tile({source:labelSource, opacity:1, visible:true, preload:0, extent:extent || undefined, updateWhileAnimating:false, updateWhileInteracting:false});
          labelLayer.setZIndex(100 + index); state.wmsMap.addLayer(labelLayer); state.wmsLayers.push(labelLayer);
        }
        window.setTimeout(addNext, 50);
      };
      addNext();
      scheduleWmsSync(80);
    });
  }

  function bindMapEvents() {
    kakao.maps.event.addListener(state.map, 'click', () => {
      if (Date.now() < Number(state.popupCloseBlockedUntil || 0)) return;
      closePopup();
    });
    kakao.maps.event.addListener(state.map, 'zoom_start', pauseWmsOverlay);
    kakao.maps.event.addListener(state.map, 'dragstart', pauseWmsOverlay);
    kakao.maps.event.addListener(state.map, 'idle', () => scheduleWmsSync(70));
    kakao.maps.event.addListener(state.map, 'tilesloaded', () => scheduleWmsSync(30));
  }

  function createMap(mapTypeId, center, level) {
    if (!(window.kakao && window.kakao.maps)) return false;
    const container = byId('kakaoMap');
    container.innerHTML = '';
    const resolvedType = mapTypeId || kakao.maps.MapTypeId.ROADMAP;
    state.map = new kakao.maps.Map(container, {
      center: center || new kakao.maps.LatLng(36.35, 127.75),
      level: Number.isFinite(level) ? level : 12,
      tileAnimation: false,
      mapTypeId: resolvedType
    });
    state.map.setMapTypeId(resolvedType);
    state.map.relayout();
    state.map.setZoomable(true);
    state.map.setDraggable(true);
    bindMapEvents();
    return true;
  }

  function ensureMap() {
    if (state.map) return true;
    return createMap(kakao.maps.MapTypeId.ROADMAP);
  }

  function rebuildMap(mapTypeId, label) {
    if (!ensureMap()) return;
    const oldMap = state.map;
    const center = oldMap.getCenter();
    const level = oldMap.getLevel();
    destroyPopup(true);
    clearItems(state.markerItems); clearItems(state.routeItems); clearItems(state.overlayItems); clearItems(state.photoItems);
    state.map = null;
    createMap(mapTypeId, center, level);
    drawOverlays(); drawRoutes(); drawMarkers(); drawPhotos();
    scheduleWmsSync(30);
    status(label);
  }

  const teamColors = ['#2563eb','#dc2626','#16a34a','#9333ea','#ea580c','#0891b2','#be123c','#4f46e5','#65a30d','#0f766e'];
  function teamColor(team) {
    const match = safeText(team).match(/(\d+)/);
    const number = match ? Number(match[1]) : 1;
    return teamColors[(Math.max(1, number) - 1) % teamColors.length];
  }
  function displayTeam(team) {
    const match = safeText(team).match(/(\d+)/);
    return match ? String(Number(match[1])).padStart(2, '0') + '팀' : safeText(team || '-');
  }
  function roleColor(role) {
    return role === '시점' ? '#16a34a' : role === '종점' ? '#dc2626' : role === '경유지' ? '#f97316' : '#2563eb';
  }
  function waypointOrder(marker) { const value = Number(marker && marker.waypoint_order); return Number.isFinite(value) && value > 0 ? Math.trunc(value) : 0; }
  function roleLabel(role, marker) {
    return role === '시점' ? '시점' : role === '종점' ? '종점' : role === '경유지' ? '경유' + (waypointOrder(marker) || '') : '지점';
  }
  function roleIcon(role, marker) {
    return role === '시점' ? 'S' : role === '종점' ? 'E' : role === '경유지' ? String(waypointOrder(marker) || '·') : '+';
  }
  function clearItems(items) {
    items.forEach(item => {
      try { if (item.overlay) item.overlay.setMap(null); } catch (e) {}
      try { if (item.polyline) item.polyline.setMap(null); } catch (e) {}
      try { if (item.casing) item.casing.setMap(null); } catch (e) {}
      try { if (item.polygon) item.polygon.setMap(null); } catch (e) {}
      (item.arrows || []).forEach(arrow => { try { arrow.setMap(null); } catch (e) {} });
    });
    items.length = 0;
  }

  function markerElement(marker) {
    const el = document.createElement('button');
    el.type = 'button';
    el.className = 'sf-role-marker role-' + (marker.role === '시점' ? 'start' : marker.role === '종점' ? 'end' : marker.role === '경유지' ? 'waypoint' : 'unset');
    el.style.setProperty('--marker-color', roleColor(marker.role));
    el.title = safeText(marker.name || marker.address || '지점');
    el.innerHTML = '<span class="sf-role-marker-symbol" aria-hidden="true">' + escapeHtml(roleIcon(marker.role, marker)) + '</span>' +
      '<span class="sf-role-marker-label">' + escapeHtml(roleLabel(marker.role, marker)) + '</span>';
    el.addEventListener('click', event => {
      event.preventDefault(); event.stopPropagation();
        if (window.kakao && kakao.maps && kakao.maps.event && kakao.maps.event.preventMap) kakao.maps.event.preventMap();
      showMarkerPopup(marker);
    });
    return el;
  }

  function drawMarkers() {
    if (!ensureMap()) return;
    clearItems(state.markerItems);
    state.markers.forEach(marker => {
      if (marker.visible === false || marker.role === '제외') return;
      const x = numberValue(marker.x), y = numberValue(marker.y);
      if (x === null || y === null) return;
      const position = new kakao.maps.LatLng(y, x);
      const element = markerElement(marker);
      const overlay = new kakao.maps.CustomOverlay({map: state.map, position, content: element, xAnchor: 0.5, yAnchor: 0.78, zIndex: 30, clickable: true});
      state.markerItems.push({data: marker, overlay, position, element});
    });
    applyRouteFocusVisuals();
  }

  function pathLatLng(route) {
    const path = Array.isArray(route.path) ? route.path : [];
    return path.map(coord => {
      const x = numberValue(coord && coord[0]), y = numberValue(coord && coord[1]);
      return x === null || y === null ? null : new kakao.maps.LatLng(y, x);
    }).filter(Boolean);
  }

  function haversineMeters(a, b) {
    const r = 6371008.8;
    const p1 = a.getLat() * Math.PI / 180, p2 = b.getLat() * Math.PI / 180;
    const dp = (b.getLat() - a.getLat()) * Math.PI / 180;
    const dl = (b.getLng() - a.getLng()) * Math.PI / 180;
    const h = Math.sin(dp / 2) ** 2 + Math.cos(p1) * Math.cos(p2) * Math.sin(dl / 2) ** 2;
    return 2 * r * Math.asin(Math.min(1, Math.sqrt(h)));
  }

  function interpolateLatLng(a, b, ratio) {
    return new kakao.maps.LatLng(
      a.getLat() + (b.getLat() - a.getLat()) * ratio,
      a.getLng() + (b.getLng() - a.getLng()) * ratio
    );
  }

  function routeArrowOverlays(path, color) {
    const arrows = [];
    if (path.length < 2) return arrows;
    const segments = [];
    let total = 0;
    for (let i = 1; i < path.length; i += 1) {
      const length = haversineMeters(path[i - 1], path[i]);
      if (length > 0) { segments.push({from:path[i - 1], to:path[i], start:total, length}); total += length; }
    }
    if (total <= 0) return arrows;
    const spacing = Math.max(700, Math.min(18000, total / 13));
    const first = Math.min(spacing * 0.65, total * 0.18);
    for (let distance = first; distance < total - spacing * 0.25 && arrows.length < 18; distance += spacing) {
      const seg = segments.find(item => distance >= item.start && distance <= item.start + item.length);
      if (!seg) continue;
      const ratio = Math.max(0, Math.min(1, (distance - seg.start) / seg.length));
      const position = interpolateLatLng(seg.from, seg.to, ratio);
      const dy = seg.to.getLat() - seg.from.getLat();
      const dx = (seg.to.getLng() - seg.from.getLng()) * Math.cos((seg.from.getLat() + seg.to.getLat()) * Math.PI / 360);
      const angle = Math.atan2(dy, dx) * 180 / Math.PI;
      const element = document.createElement('span');
      element.className = 'sf-route-chevron';
      element.style.setProperty('--route-color', color);
      element.style.transform = 'rotate(' + (-angle) + 'deg)';
      element.innerHTML = '<svg viewBox="0 0 28 18" aria-hidden="true"><path class="outline" d="M3 3 L13 9 L3 15 M12 3 L22 9 L12 15"/><path class="core" d="M3 3 L13 9 L3 15 M12 3 L22 9 L12 15"/></svg>';
      arrows.push(new kakao.maps.CustomOverlay({map:state.map, position, content:element, xAnchor:0.5, yAnchor:0.5, zIndex:25}));
    }
    return arrows;
  }

  function drawRoutes() {
    if (!ensureMap()) return;
    clearItems(state.routeItems);
    state.routes.forEach(route => {
      const path = pathLatLng(route);
      if (path.length < 2) return;
      const color = teamColor(route.team);
      const casing = new kakao.maps.Polyline({
        map:state.map, path, strokeWeight:10, strokeColor:'#ffffff',
        strokeOpacity:0.96, strokeStyle:'solid', zIndex:19
      });
      const polyline = new kakao.maps.Polyline({
        map:state.map, path, strokeWeight:6, strokeColor:color,
        strokeOpacity:0.94, strokeStyle:'solid', zIndex:20, clickable:true
      });
      kakao.maps.event.addListener(polyline, 'click', mouseEvent => {
        focusRoute(route.route_id, false);
        showRoutePopup(route, mouseEvent.latLng || path[Math.floor(path.length / 2)]);
      });
      const arrows = routeArrowOverlays(path, color);
      state.routeItems.push({data:route, casing, polyline, path, arrows});
    });
    applyRouteFocusVisuals();
  }

  function featurePath(feature) {
    const coords = Array.isArray(feature && feature.coordinates) ? feature.coordinates : [];
    return coords.map(coord => {
      const x = numberValue(coord && coord[0]), y = numberValue(coord && coord[1]);
      return x === null || y === null ? null : new kakao.maps.LatLng(y, x);
    }).filter(Boolean);
  }

  function drawOverlays() {
    if (!ensureMap()) return;
    clearItems(state.overlayItems);
    state.overlays.forEach(layer => {
      if (layer.visible === false) return;
      const color = safeText(layer.color || '#e11d48');
      (Array.isArray(layer.features) ? layer.features : []).forEach(feature => {
        const path = featurePath(feature);
        if (!path.length) return;
        if (feature.kind === 'polygon' && path.length >= 3) {
          const polygon = new kakao.maps.Polygon({
            map:state.map, path, strokeWeight:layer.analysis_role === 'project_boundary' ? 4 : 2,
            strokeColor:color, strokeOpacity:0.96, strokeStyle:'solid',
            fillColor:color, fillOpacity:layer.analysis_role === 'project_boundary' ? 0.12 : 0.07, zIndex:14
          });
          state.overlayItems.push({data:layer, polygon, path});
        } else if (feature.kind === 'line' && path.length >= 2) {
          const polyline = new kakao.maps.Polyline({
            map:state.map, path, strokeWeight:layer.analysis_role === 'project_boundary' ? 4 : 2,
            strokeColor:color, strokeOpacity:0.94, strokeStyle:'solid', zIndex:14
          });
          state.overlayItems.push({data:layer, polyline, path});
        } else {
          path.forEach(position => {
            const element = document.createElement('span');
            element.className = 'sf-overlay-point';
            element.style.setProperty('--overlay-color', color);
            const overlay = new kakao.maps.CustomOverlay({map:state.map, position, content:element, xAnchor:0.5, yAnchor:0.5, zIndex:15});
            state.overlayItems.push({data:layer, overlay, path:[position]});
          });
        }
      });
    });
  }

  function photoElement(photo) {
    const el = document.createElement('button');
    el.type = 'button';
    el.className = 'sf-kakao-photo';
    el.dataset.photoId = safeText(photo.photo_id);
    el.setAttribute('aria-label', safeText(photo.file_name || '현장사진') + ' 보기');
    el.textContent = '📷';
    el.title = safeText(photo.file_name || photo.photo_id || '현장사진');
    const activatePhoto = event => {
      if (event && event.type === 'keydown' && event.key !== 'Enter' && event.key !== ' ') return;
      if (event) { event.preventDefault(); event.stopPropagation(); }
      if (window.kakao && kakao.maps && kakao.maps.event && kakao.maps.event.preventMap) kakao.maps.event.preventMap();
      const now = Date.now();
      if (now - Number(state.lastPhotoActivationAt || 0) < 180) return;
      state.lastPhotoActivationAt = now;
      state.popupCloseBlockedUntil = now + 1200;
      const id = safeText(el.dataset.photoId);
      window.requestAnimationFrame(() => {
        const item = state.photoItems.find(entry => safeText(entry.data.photo_id) === id);
        if (item) showPhotoPopup(item.data, true);
      });
    };
    el.addEventListener('pointerup', activatePhoto);
    el.addEventListener('click', activatePhoto);
    el.addEventListener('keydown', activatePhoto);
    ['pointerdown', 'mousedown', 'touchstart'].forEach(type => {
      el.addEventListener(type, event => {
        state.popupCloseBlockedUntil = Date.now() + 1200;
        event.stopPropagation();
        if (window.kakao && kakao.maps && kakao.maps.event && kakao.maps.event.preventMap) kakao.maps.event.preventMap();
      }, {passive: false});
    });
    return el;
  }
  function openDelegatedPhotoMarker(event) {
    const target = event && event.target instanceof Element ? event.target.closest('.sf-kakao-photo[data-photo-id]') : null;
    if (!target) return;
    if (event.type === 'keydown' && event.key !== 'Enter' && event.key !== ' ') return;
    event.preventDefault(); event.stopPropagation();
    if (window.kakao && kakao.maps && kakao.maps.event && kakao.maps.event.preventMap) kakao.maps.event.preventMap();
    const id = safeText(target.dataset.photoId);
    const now = Date.now();
    if (now - Number(state.lastPhotoActivationAt || 0) < 180) return;
    state.lastPhotoActivationAt = now;
    state.popupCloseBlockedUntil = now + 1200;
    window.requestAnimationFrame(() => {
      const item = state.photoItems.find(entry => safeText(entry.data.photo_id) === id);
      if (item) showPhotoPopup(item.data, true);
    });
  }
  document.addEventListener('click', openDelegatedPhotoMarker, true);
  document.addEventListener('keydown', openDelegatedPhotoMarker, true);
  function drawPhotos() {
    if (!ensureMap()) return;
    clearItems(state.photoItems);
    state.photos.forEach(photo => {
      const x = numberValue(photo.longitude), y = numberValue(photo.latitude);
      if (x === null || y === null) return;
      const position = new kakao.maps.LatLng(y, x);
      const overlay = new kakao.maps.CustomOverlay({map: state.map, position, content: photoElement(photo), yAnchor: 0.5, zIndex: 28, clickable: true});
      state.photoItems.push({data: photo, overlay, position});
    });
  }

  function formatDistance(value) { const n = Number(value); return Number.isFinite(n) && n > 0 ? (n / 1000).toFixed(1) + 'km' : '0.0km'; }
  function formatDuration(value) { const n = Number(value); return Number.isFinite(n) && n > 0 ? Math.round(n / 60) + '분' : '0분'; }
  function formatMoney(value) { const n = Number(value); return Number.isFinite(n) && n > 0 ? Math.round(n).toLocaleString('ko-KR') + '원' : '0원'; }
  function markerPopupHtml(marker) {
    const teams = Array.from(new Set(state.markers.map(item => safeText(item.team)).filter(Boolean))).sort();
    const roleButtons = ['시점','경유지','종점','제외'].map(role =>
      '<button type="button" data-sf-marker-role="' + escapeHtml(role) + '">' + escapeHtml(role === '경유지' ? '경유지' : roleLabel(role, marker)) + '</button>'
    ).join('');
    const teamButtons = teams.map(team =>
      '<button type="button" data-sf-marker-team="' + escapeHtml(team) + '">' + escapeHtml(displayTeam(team)) + '</button>'
    ).join('');
    const orderButtons = marker.role === '경유지'
      ? '<div class="action-section"><div class="action-title">경유 순서</div><div class="action-buttons"><button type="button" data-sf-waypoint-move="-1">앞으로</button><button type="button" data-sf-waypoint-move="1">뒤로</button></div></div>'
      : '';
    return '<div class="sf-marker-popup"><div class="popup-head"><div><div class="title">' + escapeHtml(marker.name || '지점') + '</div><div class="addr">' + escapeHtml(marker.address || '') + '</div></div><button type="button" class="popup-close" data-sf-popup-close="1">×</button></div><div class="badges"><span class="badge">' + escapeHtml(marker.role ? roleLabel(marker.role, marker) : '미지정') + '</span><span class="badge">' + escapeHtml(displayTeam(marker.team)) + '</span></div><div class="popup-actions"><div class="action-section"><div class="action-title">역할</div><div class="action-buttons role-buttons">' + roleButtons + '</div></div>' + orderButtons + '<div class="action-section"><div class="action-title">팀</div><div class="action-buttons team-buttons">' + teamButtons + '</div></div></div><div class="popup-hint">변경하면 기존 팀 경로는 초기화됩니다. 선택팀 재분석으로 새 순서를 계산하세요.</div></div>';
  }

  function routePopupHtml(route) {
    const stops = [route.start].concat(route.waypoints || []).concat([route.end]).filter(Boolean);
    return '<div class="sf-route-popup"><div class="route-popup-head"><div><div class="route-popup-team">' + escapeHtml(displayTeam(route.team)) + '</div><div class="route-popup-option">' + escapeHtml(route.route_option || '') + ' · ' + escapeHtml(route.provider || '') + '</div></div><button type="button" class="popup-close" data-sf-popup-close="1">×</button></div><div class="route-metrics"><div><span>거리</span><strong>' + formatDistance(route.total_distance_m) + '</strong></div><div><span>시간</span><strong>' + formatDuration(route.total_duration_sec) + '</strong></div><div><span>비용</span><strong>' + formatMoney(route.toll_cost) + '</strong></div></div><ol class="route-stop-list">' + stops.map((stop, index) => '<li><span class="stop-order">' + (index + 1) + '</span><span class="stop-name">' + escapeHtml(stop) + '</span></li>').join('') + '</ol></div>';
  }
  function safePhotoDataUri(value) {
    const text=safeText(value).trim();
    return /^data:image\/(?:jpeg|jpg|png|webp);base64,[A-Za-z0-9+/=\s]+$/i.test(text) ? text : '';
  }
  function safePhotoThumbnailUrl(photo) {
    const id=safeText(photo&&photo.photo_id).trim();
    const configured=safeText(photo&&photo.thumbnail_url).trim();
    const fallback=id ? '/api/photo-thumbnail/'+encodeURIComponent(id) : '';
    try {
      const candidate=new URL(configured||fallback, window.location.origin);
      const sameOrigin=candidate.origin===window.location.origin;
      const safePath=/^\/api\/photo-thumbnail\/[A-Za-z0-9_-]{6,80}$/.test(candidate.pathname);
      return sameOrigin&&safePath ? candidate.href : '';
    } catch (e) { return ''; }
  }
  function isLocalPhotoThumbnailUrl(value) {
    try {
      const candidate=new URL(safeText(value), window.location.origin);
      return candidate.origin===window.location.origin && /^\/api\/photo-thumbnail\/[A-Za-z0-9_-]{6,80}$/.test(candidate.pathname);
    } catch (e) { return false; }
  }
  function photoPopupHtml(photo) {
    const id=safeText(photo.photo_id);const src=safePhotoDataUri(photo.thumbnail)||safePhotoThumbnailUrl(photo);
    const loadState=safeText(state.photoThumbnailStatus[id]);let media='';
    if(src)media='<div class="photo-popup-media"><img class="photo-popup-image" data-sf-photo-image="1" src="'+escapeHtml(src)+'" alt="'+escapeHtml(photo.file_name||'현장사진')+'"><div class="photo-popup-image-loading">사진 불러오는 중…</div></div>';
    else if(loadState==='error')media='<div class="photo-popup-empty">사진 원본을 찾지 못했거나 썸네일을 만들 수 없습니다.</div>';
    else media='<div class="photo-popup-empty photo-popup-loading"><span class="photo-loading-dot"></span>사진 불러오는 중…</div>';
    const direction=safeText(photo.direction_deg),altitude=safeText(photo.altitude_m);
    const coordinate=[safeText(photo.latitude),safeText(photo.longitude)].filter(Boolean).join(', ');
    const memo=safeText(photo.memo)?'<div class="photo-popup-memo">'+escapeHtml(photo.memo)+'</div>':'';
    return '<div class="sf-photo-popup"><div class="photo-popup-head"><div><strong>'+escapeHtml(photo.file_name||'현장사진')+'</strong><span>'+escapeHtml(photo.captured_at||'촬영시각 없음')+'</span></div><button type="button" class="popup-close" data-sf-popup-close="1">×</button></div>'+media+'<div class="photo-popup-meta"><span>카메라</span><b>'+escapeHtml(photo.camera||'-')+'</b><span>좌표</span><b>'+escapeHtml(coordinate||'-')+'</b><span>고도</span><b>'+escapeHtml(altitude?altitude+' m':'-')+'</b><span>촬영방향</span><b>'+escapeHtml(direction?direction+'°':'-')+'</b><span>위치 출처</span><b>'+escapeHtml(photo.location_source||photo.gps_status||'-')+'</b></div>'+memo+'</div>';
  }
  function bindPhotoPopupMedia(element, photo) {
    const id=safeText(photo&&photo.photo_id);
    const image=element&&element.querySelector('[data-sf-photo-image]');
    if(!image)return;
    let settled=false;
    const markLoaded=()=>{
      if(settled)return; settled=true;
      state.photoThumbnailStatus[id]='ready';
      const loading=element.querySelector('.photo-popup-image-loading');
      if(loading)loading.remove();
      image.style.display='block';
    };
    const markFailed=()=>{
      if(settled)return; settled=true;
      const direct=isLocalPhotoThumbnailUrl(image.getAttribute('src')||image.src);
      if(direct){
        image.remove();
        const loading=element.querySelector('.photo-popup-image-loading');
        if(loading){loading.className='photo-popup-empty photo-popup-loading';loading.innerHTML='<span class="photo-loading-dot"></span>사진 불러오는 중…';}
        state.photoThumbnailStatus[id]='';
        requestPhotoThumbnail(id);
      }else{
        state.photoThumbnailStatus[id]='error';
        const item=state.photoItems.find(entry=>safeText(entry.data.photo_id)===id);
        if(item&&state.activePhotoId===id)showPhotoPopup(item.data,false);
      }
    };
    image.addEventListener('load',markLoaded,{once:true});
    image.addEventListener('error',markFailed,{once:true});
    // 캐시된 localhost JPEG는 이벤트 연결 전에 로드가 끝날 수 있다.
    if(image.complete){
      window.setTimeout(()=>{
        if(image.naturalWidth>0)markLoaded(); else markFailed();
      },0);
    }
  }
  function requestPhotoThumbnail(photoId){
    const id=safeText(photoId);if(!id)return;const photo=state.photos.find(item=>safeText(item.photo_id)===id);
    if(photo&&safePhotoDataUri(photo.thumbnail)){state.photoThumbnailStatus[id]='ready';return;}
    if(state.photoThumbnailStatus[id]==='ready'||state.photoThumbnailStatus[id]==='loading')return;
    if(state.pyBridge&&state.pyBridge.requestPhotoThumbnail){state.photoThumbnailStatus[id]='loading';state.photoThumbnailRetries[id]=0;try{state.pyBridge.requestPhotoThumbnail(id);return;}catch(e){state.photoThumbnailStatus[id]='';}}
    const retry=Number(state.photoThumbnailRetries[id]||0);
    if(retry<20){state.photoThumbnailRetries[id]=retry+1;window.setTimeout(()=>requestPhotoThumbnail(id),120);}
    else{state.photoThumbnailStatus[id]='error';const item=state.photoItems.find(entry=>safeText(entry.data.photo_id)===id);if(item&&state.activePhotoId===id)showPhotoPopup(item.data,false);}
  }
  function destroyPopup(resetMarkerId) {
    if (state.infoOverlay) {
      try { state.infoOverlay.setMap(null); } catch (e) {}
    }
    state.infoOverlay = null;
    if (state.popupElement && state.popupElement.parentNode) {
      try { state.popupElement.parentNode.removeChild(state.popupElement); } catch (e) {}
    }
    state.popupElement = null;
    if (resetMarkerId !== false) { state.lastPopupMarkerId = null; state.activePhotoId = null; }
  }
  function showPopup(position, html, bindActions) {
    if (!state.map) return;
    destroyPopup(false);
    const element = document.createElement('div');
    element.className = 'sf-popup-host';
    element.style.display = 'block';
    element.style.visibility = 'visible';
    element.style.opacity = '1';
    element.style.pointerEvents = 'auto';
    element.style.zIndex = '10000';
    element.innerHTML = html;
    element.addEventListener('click', event => {
      event.stopPropagation();
      if (window.kakao && kakao.maps && kakao.maps.event && kakao.maps.event.preventMap) kakao.maps.event.preventMap();
    });
    element.querySelectorAll('[data-sf-popup-close]').forEach(button => {
      button.addEventListener('click', event => { event.preventDefault(); event.stopPropagation(); closePopup(); });
    });
    if (typeof bindActions === 'function') bindActions(element);
    state.popupElement = element;
    state.infoOverlay = new kakao.maps.CustomOverlay({
      map: state.map, position, content: element, clickable: true, zIndex: 10000, xAnchor: 0.5, yAnchor: 1.08
    });
    try { state.infoOverlay.setMap(state.map); } catch (e) {}
  }
  function closePopup() { destroyPopup(true); }
  function bindMarkerPopupActions(element, marker) {
    element.querySelectorAll('[data-sf-marker-role]').forEach(button => {
      button.addEventListener('click', event => {
        event.preventDefault(); event.stopPropagation();
        markerAction(marker.point_id, 'role', button.getAttribute('data-sf-marker-role'));
      });
    });
    element.querySelectorAll('[data-sf-marker-team]').forEach(button => {
      button.addEventListener('click', event => {
        event.preventDefault(); event.stopPropagation();
        markerAction(marker.point_id, 'team', button.getAttribute('data-sf-marker-team'));
      });
    });
    element.querySelectorAll('[data-sf-waypoint-move]').forEach(button => {
      button.addEventListener('click', event => {
        event.preventDefault(); event.stopPropagation();
        markerAction(marker.point_id, 'waypoint_move', Number(button.getAttribute('data-sf-waypoint-move')) || 0);
      });
    });
  }
  function showMarkerPopup(marker) {
    const item = state.markerItems.find(entry => safeText(entry.data.point_id) === safeText(marker.point_id));
    if (item) {
      state.lastPopupMarkerId = marker.point_id;
      showPopup(item.position, markerPopupHtml(marker), element => bindMarkerPopupActions(element, marker));
    }
  }
  function showRoutePopup(route, position) { state.activePhotoId=null;showPopup(position, routePopupHtml(route)); }
  function showPhotoPopup(photo,requestThumbnail){
    const id=safeText(photo&&photo.photo_id);if(!id)return;
    const item=state.photoItems.find(entry=>safeText(entry.data.photo_id)===id);if(!item)return;
    state.activePhotoId=id;state.lastPopupMarkerId=null;
    state.popupCloseBlockedUntil = Date.now() + 1200;
    try{state.map.panTo(item.position);}catch(e){}
    showPopup(item.position,photoPopupHtml(photo),element=>bindPhotoPopupMedia(element,photo));
    status('현장사진 표시 · ' + safeText(photo.file_name || id));
    if(requestThumbnail!==false&&!safePhotoDataUri(photo.thumbnail))requestPhotoThumbnail(id);
  }

  function applyRouteFocusVisuals() {
    state.routeItems.forEach(item => {
      const focused = !state.focusedRouteId || safeText(item.data.route_id) === safeText(state.focusedRouteId);
      try { item.casing.setOptions({strokeWeight:focused ? 10 : 5, strokeOpacity:focused ? 0.96 : 0.22, zIndex:focused ? 23 : 11}); } catch (e) {}
      try { item.polyline.setOptions({strokeWeight:focused ? 6 : 3, strokeOpacity:focused ? 0.95 : 0.26, zIndex:focused ? 24 : 12}); } catch (e) {}
      item.arrows.forEach(arrow => { try { arrow.setMap(focused ? state.map : null); } catch (e) {} });
    });
    state.markerItems.forEach(item => {
      const dimmed = state.focusedRouteTeam && safeText(item.data.team) !== safeText(state.focusedRouteTeam);
      item.element.style.opacity = dimmed ? '0.35' : '1';
    });
  }

  function fitBounds() {
    if (!ensureMap()) return;
    const bounds = new kakao.maps.LatLngBounds();
    let count = 0;
    state.markerItems.forEach(item => { bounds.extend(item.position); count += 1; });
    state.routeItems.forEach(item => item.path.forEach(position => { bounds.extend(position); count += 1; }));
    state.overlayItems.forEach(item => (item.path || []).forEach(position => { bounds.extend(position); count += 1; }));
    state.photoItems.forEach(item => { bounds.extend(item.position); count += 1; });
    if (count > 0) state.map.setBounds(bounds, 50, 50, 50, 50);
  }
  function resizeMap() {
    if (state.map && window.kakao && kakao.maps) {
      let center = null;
      try { center = state.map.getCenter(); } catch (e) {}
      try { kakao.maps.event.trigger(state.map, 'resize'); } catch (e) {}
      if (center) { try { state.map.setCenter(center); } catch (e) {} }
    }
    if (state.wmsMap && state.wmsMap.updateSize) {
      try { state.wmsMap.updateSize(); } catch (e) {}
    }
    scheduleWmsSync(20);
  }
  function setMapType(type) {
    if (!ensureMap()) return;
    const value = safeText(type).toUpperCase();
    if (value === 'SKYVIEW' || value === 'SATELLITE') {
      state.activeMapType = 'SKYVIEW';
      rebuildMap(kakao.maps.MapTypeId.SKYVIEW, '카카오 위성 지도');
    } else if (value === 'HYBRID') {
      state.activeMapType = 'HYBRID';
      rebuildMap(kakao.maps.MapTypeId.HYBRID, '카카오 하이브리드 지도 · 위성+도로명');
    } else {
      state.activeMapType = 'ROADMAP';
      rebuildMap(kakao.maps.MapTypeId.ROADMAP, '카카오 일반 지도');
    }
  }
  function focusMarker(pointId, openInfo) {
    if (!ensureMap()) return false;
    const item = state.markerItems.find(entry => safeText(entry.data.point_id) === safeText(pointId));
    if (!item) return false;
    state.map.setLevel(Math.min(4, state.map.getLevel()));
    state.map.panTo(item.position);
    item.element.classList.remove('sf-map-pin-pulse');
    void item.element.offsetWidth;
    item.element.classList.add('sf-map-pin-pulse');
    window.setTimeout(() => item.element.classList.remove('sf-map-pin-pulse'), 1100);
    if (openInfo !== false) showMarkerPopup(item.data);
    status(safeText(item.data.name || '지점') + ' 위치로 이동');
    return true;
  }

  function focusOverlay(layerId) {
    if (!ensureMap()) return false;
    const items = state.overlayItems.filter(entry => safeText(entry.data.id) === safeText(layerId));
    if (!items.length) return false;
    const bounds = new kakao.maps.LatLngBounds(); let count = 0;
    items.forEach(item => (item.path || []).forEach(position => { bounds.extend(position); count += 1; }));
    if (count) state.map.setBounds(bounds, 55, 55, 55, 55);
    status(safeText(items[0].data.name || '사업구간') + ' 레이어 표시');
    return true;
  }

  function focusRoute(routeId, fit) {
    if (!ensureMap()) return false;
    const item = state.routeItems.find(entry => safeText(entry.data.route_id) === safeText(routeId));
    if (!item) return false;
    state.focusedRouteId = item.data.route_id;
    state.focusedRouteTeam = item.data.team;
    applyRouteFocusVisuals();
    if (fit !== false) {
      const bounds = new kakao.maps.LatLngBounds();
      item.path.forEach(position => bounds.extend(position));
      state.map.setBounds(bounds, 70, 70, 70, 70);
    }
    status(displayTeam(item.data.team) + ' 경로 강조');
    return true;
  }
  function clearRouteFocus() {
    state.focusedRouteId = null;
    state.focusedRouteTeam = null;
    applyRouteFocusVisuals();
    closePopup();
    status('전체 팀 경로 표시');
  }
  function markerAction(pointId, key, value) {
    const payload = {point_id: pointId};
    payload[key] = value;
    const marker = state.markers.find(item => safeText(item.point_id) === safeText(pointId));
    if (marker && key !== 'waypoint_move') {
      marker[key] = value;
      if (key === 'role' && value === '제외') closePopup();
    }
    if (state.pyBridge && state.pyBridge.markerAction) {
      try {
        state.pyBridge.markerAction(JSON.stringify(payload));
        status('지점 설정 반영 · 경로 재분석 필요');
      } catch (e) {
        state.pendingBridgeCalls.push(payload);
        status('지점 설정 전달 재시도 중');
      }
    } else {
      state.pendingBridgeCalls.push(payload);
      window.setTimeout(flushBridgeCalls, 120);
      status('지점 설정 연결 준비 중');
    }
  }
  function focusPhoto(photoId) {
    if (!ensureMap()) return;
    const item = state.photoItems.find(entry => safeText(entry.data.photo_id) === safeText(photoId));
    if (!item) return;
    state.map.setLevel(3, {anchor: item.position});
    state.map.panTo(item.position);
    showPhotoPopup(item.data,true);
  }
  function upsertPhoto(photo) {
    const normalized=normalizePayload('photos',[photo])[0]||photo||{};
    const id = safeText(normalized.photo_id);
    const index = state.photos.findIndex(item => safeText(item.photo_id) === id);
    if (index >= 0) state.photos[index] = normalized; else state.photos.push(normalized);
    state.photoThumbnailStatus[id]=safePhotoDataUri(normalized.thumbnail)?'ready':'error';
    let item=state.photoItems.find(entry=>safeText(entry.data.photo_id)===id);
    if(item){item.data=normalized;}else{drawPhotos();item=state.photoItems.find(entry=>safeText(entry.data.photo_id)===id);}
    if(item&&state.activePhotoId===id)showPhotoPopup(item.data,false);
  }

  function applyConfig(config) {
    state.config = config || {};
    state.markers = normalizePayload('markers', state.config.markers);
    state.routes = normalizePayload('routes', state.config.routes);
    state.overlays = normalizePayload('overlays', state.config.overlays);
    state.photos = normalizePayload('photos', state.config.photos);
    state.vworldLayers = normalizePayload('vworldLayers', state.config.vworldLayers);
    state.analysisMode = safeText(state.config.analysisMode || 'both').toLowerCase();
    if (!ensureMap()) return;
    drawOverlays();
    drawRoutes();
    drawMarkers();
    drawPhotos();
    state.initialized = true;
    fitBounds();
    window.setTimeout(() => setVWorldLayers(state.vworldLayers), 120);
    status('카카오 공간분석 지도 준비 · 사업구간 ' + state.overlays.length + ' · 지점 ' + state.markers.length);
  }
  function init(config) {
    state.pendingInit = config || {};
    ensureKakao(state.pendingInit, () => applyConfig(state.pendingInit));
  }

  window.SunriseFinderMap = {
    init, setMapType, fitBounds, resizeMap,
    setAnalysisMode: value => {
      state.analysisMode = safeText(value || 'both').toLowerCase();
      scheduleWmsSync(20);
    },
    setMarkers: values => {
      const reopenId = state.lastPopupMarkerId;
      state.markers = normalizePayload('markers', values);
      drawMarkers();
      if (reopenId !== null && reopenId !== undefined) {
        const refreshed = state.markers.find(item => safeText(item.point_id) === safeText(reopenId));
        if (refreshed) window.setTimeout(() => showMarkerPopup(refreshed), 0);
      }
    },
    setRoutes: values => { state.routes = normalizePayload('routes', values); drawRoutes(); },
    setOverlays: values => {
      state.overlays = normalizePayload('overlays', values);
      drawOverlays();
      if (state.vworldLayers.length) setVWorldLayers(state.vworldLayers);
      else scheduleWmsSync(30);
    },
    setPhotos: values => { state.photos = normalizePayload('photos', values); drawPhotos(); },
    setVWorldLayers, upsertPhoto, focusPhoto,
    focusMarker, focusOverlay, focusRoute, clearRouteFocus,
    openMarkerInfo: id => {
      const item = state.markerItems.find(entry => safeText(entry.data.point_id) === safeText(id));
      if (item) showMarkerPopup(item.data);
    },
    closeMarkerInfo: closePopup, closeRouteInfo: closePopup, closePhotoInfo: closePopup,
    markerAction
  };

  initWebChannel();
})();
