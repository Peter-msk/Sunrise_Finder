(function () {
  'use strict';
  const state = {
    config: {}, map: null, pyBridge: null, initialized: false, olLoading: false,
    markers: [], routes: [], overlays: [], photos: [], vworldLayers: [],
    selectedPointId: null, focusedRouteId: null, focusedRouteTeam: null,
    baseLayers: {}, thematicLayers: [], sources: {}, layers: {}, popup: null,
    wmsLoadState: {requested: 0, loaded: 0, failed: 0}, pendingInit: null,
    pendingBridgeCalls: [], lastPopupMarkerId: null, activePhotoId: null,
    photoThumbnailStatus: {}, photoThumbnailRetries: {}, basemapFallbackApplied: false,
    basemapHealth: {}, thematicLayerMap: {}, pointerMoveLastAt: 0, pointerMoveTimer: null
  };

  function byId(id) { return document.getElementById(id); }
  function safeText(v) { return v === undefined || v === null ? '' : String(v); }
  function escapeHtml(v) { return safeText(v).replace(/[&<>'"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;',"'":'&#39;','"':'&quot;'})[c]); }
  function numberValue(v) { const n = Number(v); return Number.isFinite(n) ? n : null; }
  function status(text) {
    const el = byId('statusText'); if (el) el.textContent = text;
    try { if (state.pyBridge && state.pyBridge.log) state.pyBridge.log(text); } catch (e) {}
  }
  function normalizePayload(kind, values) {
    try { if (window.SunriseFinderContracts && window.SunriseFinderContracts.normalizeArray) return window.SunriseFinderContracts.normalizeArray(kind, values); } catch (e) {}
    return Array.isArray(values) ? values : [];
  }

  function loadScript(url) {
    return new Promise((resolve, reject) => {
      const s = document.createElement('script'); s.src = url; s.async = true;
      s.onload = resolve; s.onerror = reject; document.head.appendChild(s);
    });
  }
  function loadCss(url) {
    const l = document.createElement('link'); l.rel = 'stylesheet'; l.href = url; document.head.appendChild(l);
  }
  function ensureOpenLayers(callback) {
    if (window.ol && window.ol.Map) { callback(); return; }
    if (state.olLoading) { window.setTimeout(() => ensureOpenLayers(callback), 100); return; }
    state.olLoading = true; status('OpenLayers 로딩 중');
    loadCss('https://cdn.jsdelivr.net/npm/ol@10.6.1/ol.css');
    loadScript('https://cdn.jsdelivr.net/npm/ol@10.6.1/dist/ol.js')
      .catch(() => { loadCss('https://unpkg.com/ol@10.6.1/ol.css'); return loadScript('https://unpkg.com/ol@10.6.1/dist/ol.js'); })
      .then(() => { state.olLoading = false; callback(); })
      .catch(() => {
        state.olLoading = false; status('OpenLayers 로딩 실패');
        const map = byId('map'); if (map) map.innerHTML = '<div class="placeholder"><h2>지도 엔진 로딩 실패</h2><p>인터넷 연결 또는 CDN 접근을 확인하세요.</p></div>';
      });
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

  function vworldTileUrl(layer, ext, fast) { return '/vworld/' + (fast ? 'wmts-fast' : 'wmts') + '/' + layer + '/{z}/{x}/{y}.' + ext; }
  function baseHealth(layer) {
    if (!state.basemapHealth[layer]) state.basemapHealth[layer] = {errors:[], fallback:false, retryAt:0, successes:0};
    return state.basemapHealth[layer];
  }
  function noteBaseTileSuccess(layer) {
    const health=baseHealth(layer); health.successes+=1;
    if (health.errors.length) health.errors=health.errors.slice(-1);
  }
  function noteBaseTileError(layer) {
    const health=baseHealth(layer); const now=Date.now();
    health.errors=health.errors.filter(value=>now-value<=8000); health.errors.push(now);
    if (!health.fallback && health.errors.length>=4) switchBaseLayersToProxy(layer);
  }
  function makeBaseSource(layer, ext, fast) {
    const source = new ol.source.XYZ({
      url: vworldTileUrl(layer, ext, fast), maxZoom: 19,
      tilePixelRatio: 1, transition: 80, wrapX: false
    });
    if (fast) {
      source.on('tileloaderror',()=>noteBaseTileError(layer));
      source.on('tileloadend',()=>noteBaseTileSuccess(layer));
    }
    return source;
  }
  function makeBaseLayer(layer, ext, visible) {
    const mapLayer = new ol.layer.Tile({
      visible: !!visible, preload: 1, useInterimTilesOnError: true,
      source: makeBaseSource(layer, ext, true)
    });
    mapLayer.set('base_layer_name', layer);
    mapLayer.set('base_layer_ext', ext);
    return mapLayer;
  }
  function findBaseLayer(layerName) {
    return Object.values(state.baseLayers).find(layer=>safeText(layer.get('base_layer_name'))===safeText(layerName)) || null;
  }
  function restoreBaseLayerDirect(layerName) {
    const health=baseHealth(layerName); const layer=findBaseLayer(layerName);
    if (!health.fallback || !layer || Date.now()<health.retryAt) return;
    const ext=layer.get('base_layer_ext');
    health.fallback=false; health.errors=[]; health.successes=0;
    layer.setSource(makeBaseSource(layerName,ext,true));
    status('VWorld '+layerName+' 직접 타일 경로 재시도');
  }
  function switchBaseLayersToProxy(layerName) {
    const name=safeText(layerName); const layer=findBaseLayer(name); if(!layer)return;
    const health=baseHealth(name); if(health.fallback)return;
    health.fallback=true; health.retryAt=Date.now()+45000; state.basemapFallbackApplied=true;
    layer.setSource(makeBaseSource(name,layer.get('base_layer_ext'),false));
    status('VWorld '+name+' 직접 타일 연속 오류 · 해당 지도만 안전 프록시로 전환');
    window.setTimeout(()=>restoreBaseLayerDirect(name),45500);
  }
  function createSourcesAndLayers() {
    state.baseLayers.base = makeBaseLayer('Base', 'png', true);
    state.baseLayers.satellite = makeBaseLayer('Satellite', 'jpeg', false);
    state.baseLayers.hybrid = makeBaseLayer('Hybrid', 'png', false);
    state.sources.overlays = new ol.source.Vector();
    state.sources.routes = new ol.source.Vector();
    state.sources.markers = new ol.source.Vector();
    state.sources.photos = new ol.source.Vector();
    state.layers.overlays = new ol.layer.Vector({source: state.sources.overlays, style: overlayStyle, zIndex:20});
    state.layers.routes = new ol.layer.Vector({source: state.sources.routes, style: routeStyle, zIndex:30});
    state.layers.markers = new ol.layer.Vector({source: state.sources.markers, style: markerStyle, declutter: true, zIndex:40});
    state.layers.photos = new ol.layer.Vector({source: state.sources.photos, style: photoStyle, declutter: true, zIndex:50});
  }
  function ensureMap() {
    if (state.map) return true;
    if (!(window.ol && ol.Map)) return false;
    const container = byId('map'); container.innerHTML = '';
    createSourcesAndLayers();
    state.map = new ol.Map({
      target: 'map',
      pixelRatio: 1,
      layers: [state.baseLayers.base, state.baseLayers.satellite, state.baseLayers.hybrid, state.layers.overlays, state.layers.routes, state.layers.markers, state.layers.photos],
      view: new ol.View({center: ol.proj.fromLonLat([127.75, 36.35]), zoom: 7, minZoom: 3, maxZoom: 19, constrainResolution: true}),
      loadTilesWhileAnimating: true,
      loadTilesWhileInteracting: false,
      controls: (typeof ol.control.defaults === 'function' ? ol.control.defaults({attribution: true, zoom: true, rotate: false}) : ol.control.defaults.defaults({attribution: true, zoom: true, rotate: false}))
    });
    state.popup = new ol.Overlay({element: byId('popup'), autoPan: {animation: {duration: 180}}, offset: [0, -14]});
    state.map.addOverlay(state.popup);
    state.map.on('singleclick', onMapClick);
    state.map.on('pointermove', evt => {
      const now=Date.now(); const elapsed=now-state.pointerMoveLastAt;
      const apply=()=>{state.pointerMoveTimer=null;state.pointerMoveLastAt=Date.now();state.map.getTargetElement().style.cursor=state.map.hasFeatureAtPixel(evt.pixel,{layerFilter:layer=>layer===state.layers.markers||layer===state.layers.routes||layer===state.layers.overlays||layer===state.layers.photos})?'pointer':'';};
      if(elapsed>=70)apply(); else if(!state.pointerMoveTimer)state.pointerMoveTimer=window.setTimeout(apply,70-elapsed);
    });
    return true;
  }

  const teamColors = ['#2563eb','#dc2626','#16a34a','#9333ea','#ea580c','#0891b2','#be123c','#4f46e5','#65a30d','#0f766e'];
  function teamColor(team) { const m = safeText(team).match(/(\d+)/); const n = m ? Number(m[1]) : 1; return teamColors[(Math.max(1,n)-1)%teamColors.length]; }
  const pinIconCache = {};
  const markerStyleCache = {}, routeStyleCache = {}, overlayStyleCache = {};
  let photoStyleCache = null;
  function roleLabel(role) { return role === '시점' ? '시점' : role === '종점' ? '종점' : role === '경유지' ? '경유' : '지점'; }
  function roleFill(role) { return role === '시점' ? '#16a34a' : role === '종점' ? '#dc2626' : role === '경유지' ? '#f97316' : role === '제외' ? '#6b7280' : '#2563eb'; }
  function pinIcon(fill) {
    if (pinIconCache[fill]) return pinIconCache[fill];
    const svg = '<svg xmlns="http://www.w3.org/2000/svg" width="38" height="48" viewBox="0 0 38 48"><path d="M19 1C9.6 1 2 8.6 2 18c0 12.5 17 28.5 17 28.5S36 30.5 36 18C36 8.6 28.4 1 19 1z" fill="'+fill+'" stroke="white" stroke-width="2"/><circle cx="19" cy="18" r="6" fill="white"/><circle cx="19" cy="18" r="2.4" fill="'+fill+'"/></svg>';
    pinIconCache[fill] = 'data:image/svg+xml;charset=UTF-8,' + encodeURIComponent(svg);
    return pinIconCache[fill];
  }
  function markerStyle(feature) {
    const role=feature.get('role')||'미지정'; const fill=roleFill(role);
    const dim=!!state.focusedRouteTeam&&safeText(feature.get('team'))!==safeText(state.focusedRouteTeam);
    const selected=safeText(feature.get('point_id'))===safeText(state.selectedPointId);
    const key=[role,dim?'1':'0',selected?'1':'0'].join('|');
    if(markerStyleCache[key])return markerStyleCache[key];
    markerStyleCache[key]=new ol.style.Style({
      image:new ol.style.Icon({src:pinIcon(fill),anchor:[0.5,1],scale:selected?1.05:0.84,opacity:dim?0.34:1}),
      text:new ol.style.Text({text:roleLabel(role),offsetY:11,font:'bold 10px Malgun Gothic',fill:new ol.style.Fill({color:'#fff'}),backgroundFill:new ol.style.Fill({color:'rgba(11,39,66,.92)'}),backgroundStroke:new ol.style.Stroke({color:'#fff',width:1}),padding:[2,5,2,5]}),
      zIndex:dim?5:selected?36:30
    });
    return markerStyleCache[key];
  }
  function routeStyle(feature) {
    const team=feature.get('team')||'1팀'; const color=teamColor(team);
    const focused=!state.focusedRouteId||safeText(feature.get('route_id'))===safeText(state.focusedRouteId);
    const key=color+'|'+(focused?'1':'0'); if(routeStyleCache[key])return routeStyleCache[key];
    const opacity=focused?1:0.27;
    routeStyleCache[key]=[
      new ol.style.Style({stroke:new ol.style.Stroke({color:'rgba(255,255,255,'+opacity+')',width:focused?10:5}),zIndex:focused?19:9}),
      new ol.style.Style({stroke:new ol.style.Stroke({color:hexAlpha(color,opacity),width:focused?6:3}),zIndex:focused?20:10}),
      new ol.style.Style({text:new ol.style.Text({text:'❯❯',placement:'line',repeat:120,keepUpright:false,rotateWithView:true,font:'bold 13px Segoe UI Symbol',fill:new ol.style.Fill({color:color}),stroke:new ol.style.Stroke({color:'#fff',width:3})}),zIndex:focused?21:11})
    ];
    return routeStyleCache[key];
  }
  function overlayStyle(feature) {
    const color=feature.get('color')||'#e11d48'; const role=feature.get('analysis_role')||''; const key=color+'|'+role;
    if(overlayStyleCache[key])return overlayStyleCache[key];
    const fill=role==='buffer'?'rgba(245,158,11,.14)':role==='vworld_result'?'rgba(14,165,233,.15)':hexAlpha(color,.10);
    overlayStyleCache[key]=new ol.style.Style({stroke:new ol.style.Stroke({color:color,width:role==='project_boundary'?4:2,lineDash:role==='buffer'?[8,6]:undefined}),fill:new ol.style.Fill({color:fill}),image:new ol.style.Circle({radius:6,fill:new ol.style.Fill({color:color}),stroke:new ol.style.Stroke({color:'#fff',width:1})})});
    return overlayStyleCache[key];
  }
  function photoStyle() { if(!photoStyleCache)photoStyleCache=new ol.style.Style({image:new ol.style.Circle({radius:8,fill:new ol.style.Fill({color:'#7c3aed'}),stroke:new ol.style.Stroke({color:'#fff',width:2})}),text:new ol.style.Text({text:'📷',offsetY:-18,font:'12px Segoe UI Emoji'})});return photoStyleCache; }
  function hexAlpha(hex, alpha) { const h = safeText(hex).replace('#',''); if (h.length !== 6) return 'rgba(225,29,72,'+alpha+')'; const n=parseInt(h,16); return 'rgba('+((n>>16)&255)+','+((n>>8)&255)+','+(n&255)+','+alpha+')'; }

  function addCustomGeometry(feature, source, props) {
    const kind = safeText(feature.kind || feature.type).toLowerCase(); const coords = feature.coordinates || [];
    let geom = null;
    if (kind === 'point' && coords.length) { const p = Array.isArray(coords[0]) ? coords[0] : coords; if (p.length >= 2) geom = new ol.geom.Point(ol.proj.fromLonLat([Number(p[0]), Number(p[1])])); }
    else if (kind === 'line' || kind === 'linestring') geom = new ol.geom.LineString(coords.map(c => ol.proj.fromLonLat([Number(c[0]),Number(c[1])])));
    else if (kind === 'polygon') {
      const ring = Array.isArray(coords[0] && coords[0][0]) ? coords[0] : coords;
      geom = new ol.geom.Polygon([ring.map(c => ol.proj.fromLonLat([Number(c[0]),Number(c[1])]))]);
    }
    if (geom) {
      const f = new ol.Feature(geom);
      Object.keys(props || {}).forEach(k => f.set(k, props[k]));
      Object.keys(feature.properties || {}).forEach(k => f.set(k, feature.properties[k]));
      if (source) source.addFeature(f);
      return f;
    }
    return null;
  }

  function drawMarkers() {
    if (!ensureMap()) return; state.sources.markers.clear();
    state.markers.forEach(m => {
      if (m.visible === false || m.role === '제외') return;
      const x=numberValue(m.x), y=numberValue(m.y); if (x===null || y===null) return;
      const f=new ol.Feature(new ol.geom.Point(ol.proj.fromLonLat([x,y]))); f.setProperties(Object.assign({kind:'marker'},m)); state.sources.markers.addFeature(f);
    });
  }
  function drawRoutes() {
    if (!ensureMap()) return; state.sources.routes.clear();
    state.routes.forEach(r => {
      const path=Array.isArray(r.path)?r.path:[]; if(path.length<2)return;
      const geom=new ol.geom.LineString(path.map(c=>ol.proj.fromLonLat([Number(c[0]),Number(c[1])])));
      const f=new ol.Feature(geom); f.setProperties(Object.assign({kind:'route'},r)); state.sources.routes.addFeature(f);
    });
  }
  function drawOverlays() {
    if (!ensureMap()) return;
    const source = state.sources.overlays; source.clear();
    const rows = [];
    state.overlays.forEach(layer => {
      if(layer.visible===false)return;
      (layer.features||[]).forEach(item => {
        const feature = addCustomGeometry(item,null,{kind:'overlay',layer_id:layer.id||layer.layer_id,layer_name:layer.name,color:layer.color,analysis_role:layer.analysis_role||''});
        if (feature) rows.push(feature);
      });
    });
    if (rows.length) source.addFeatures(rows);
  }
  function drawPhotos() {
    if (!ensureMap()) return; state.sources.photos.clear();
    state.photos.forEach(p=>{ const x=numberValue(p.longitude),y=numberValue(p.latitude); if(x===null||y===null)return; const f=new ol.Feature(new ol.geom.Point(ol.proj.fromLonLat([x,y]))); f.setProperties(Object.assign({kind:'photo'},p)); state.sources.photos.addFeature(f); });
  }

  function formatDistance(v){const n=Number(v);return Number.isFinite(n)&&n>0?(n/1000).toFixed(1)+'km':'0.0km';}
  function formatDuration(v){const n=Number(v);if(!Number.isFinite(n)||n<=0)return '0분';return Math.round(n/60)+'분';}
  function formatMoney(v){const n=Number(v);return Number.isFinite(n)&&n>0?Math.round(n).toLocaleString('ko-KR')+'원':'0원';}
  function markerPopup(m) {
    const teams=Array.from(new Set(state.markers.map(x=>safeText(x.team)).filter(Boolean))).sort();
    const roleButtons=['시점','경유지','종점','제외'].map(r=>'<button onclick="SunriseFinderMap.markerAction('+JSON.stringify(m.point_id)+',\'role\',\''+r+'\')">'+roleLabel(r)+'</button>').join('');
    const teamButtons=teams.map(t=>'<button onclick="SunriseFinderMap.markerAction('+JSON.stringify(m.point_id)+',\'team\','+JSON.stringify(t)+')">'+escapeHtml(displayTeam(t))+'</button>').join('');
    return '<div class="sf-marker-popup"><div class="popup-head"><div><div class="title">'+escapeHtml(m.name||'지점')+'</div><div class="addr">'+escapeHtml(m.address||'')+'</div></div><button class="popup-close" onclick="SunriseFinderMap.closeMarkerInfo()">×</button></div><div class="badges"><span class="badge">'+escapeHtml(m.role?roleLabel(m.role):'미지정')+'</span><span class="badge">'+escapeHtml(displayTeam(m.team))+'</span></div><div class="popup-actions"><div class="action-section"><div class="action-title">역할</div><div class="action-buttons role-buttons">'+roleButtons+'</div></div><div class="action-section"><div class="action-title">팀</div><div class="action-buttons team-buttons">'+teamButtons+'</div></div></div></div>';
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
    const id=safeText(photo.photo_id); const src=safePhotoDataUri(photo.thumbnail)||safePhotoThumbnailUrl(photo);
    const loadState=safeText(state.photoThumbnailStatus[id]);
    let media='';
    if(src){
      media='<div class="photo-popup-media"><img class="photo-popup-image" data-sf-photo-image="1" src="'+escapeHtml(src)+'" alt="'+escapeHtml(photo.file_name||'현장사진')+'"><div class="photo-popup-image-loading">사진 불러오는 중…</div></div>';
    }else if(loadState==='error'){
      media='<div class="photo-popup-empty">사진 원본을 찾지 못했거나 썸네일을 만들 수 없습니다.</div>';
    }else{
      media='<div class="photo-popup-empty photo-popup-loading"><span class="photo-loading-dot"></span>사진 불러오는 중…</div>';
    }
    const direction=safeText(photo.direction_deg); const altitude=safeText(photo.altitude_m);
    const coordinate=[safeText(photo.latitude),safeText(photo.longitude)].filter(Boolean).join(', ');
    const memo=safeText(photo.memo) ? '<div class="photo-popup-memo">'+escapeHtml(photo.memo)+'</div>' : '';
    return '<div class="sf-photo-popup"><div class="photo-popup-head"><div><strong>'+escapeHtml(photo.file_name||'현장사진')+'</strong><span>'+escapeHtml(photo.captured_at||'촬영시각 없음')+'</span></div><button class="popup-close" onclick="SunriseFinderMap.closePhotoInfo()">×</button></div>'+media+'<div class="photo-popup-meta"><span>카메라</span><b>'+escapeHtml(photo.camera||'-')+'</b><span>좌표</span><b>'+escapeHtml(coordinate||'-')+'</b><span>고도</span><b>'+escapeHtml(altitude ? altitude+' m' : '-')+'</b><span>촬영방향</span><b>'+escapeHtml(direction ? direction+'°' : '-')+'</b><span>위치 출처</span><b>'+escapeHtml(photo.location_source||photo.gps_status||'-')+'</b></div>'+memo+'</div>';
  }
  function bindPhotoPopupMedia(element,photo){
    const id=safeText(photo&&photo.photo_id);const image=element&&element.querySelector('[data-sf-photo-image]');if(!image)return;
    let settled=false;
    const markLoaded=()=>{if(settled)return;settled=true;state.photoThumbnailStatus[id]='ready';const loading=element.querySelector('.photo-popup-image-loading');if(loading)loading.remove();image.style.display='block';};
    const markFailed=()=>{
      if(settled)return;settled=true;
      const direct=isLocalPhotoThumbnailUrl(image.getAttribute('src')||image.src);
      if(direct){image.remove();const loading=element.querySelector('.photo-popup-image-loading');if(loading){loading.className='photo-popup-empty photo-popup-loading';loading.innerHTML='<span class="photo-loading-dot"></span>사진 불러오는 중…';}state.photoThumbnailStatus[id]='';requestPhotoThumbnail(id);}
      else{state.photoThumbnailStatus[id]='error';const f=state.sources.photos.getFeatures().find(x=>safeText(x.get('photo_id'))===id);if(f&&state.activePhotoId===id)showPhotoPopup(f.getProperties(),f.getGeometry().getCoordinates(),false);}
    };
    image.addEventListener('load',markLoaded,{once:true});
    image.addEventListener('error',markFailed,{once:true});
    if(image.complete){window.setTimeout(()=>{if(image.naturalWidth>0)markLoaded();else markFailed();},0);}
  }
  function requestPhotoThumbnail(photoId) {
    const id=safeText(photoId); if(!id)return;
    const photo=state.photos.find(x=>safeText(x.photo_id)===id);
    if(photo && safePhotoDataUri(photo.thumbnail)){state.photoThumbnailStatus[id]='ready';return;}
    if(state.photoThumbnailStatus[id]==='ready'||state.photoThumbnailStatus[id]==='loading')return;
    if(state.pyBridge&&state.pyBridge.requestPhotoThumbnail){
      state.photoThumbnailStatus[id]='loading'; state.photoThumbnailRetries[id]=0;
      try{state.pyBridge.requestPhotoThumbnail(id);return;}catch(e){state.photoThumbnailStatus[id]='';}
    }
    const retry=Number(state.photoThumbnailRetries[id]||0);
    if(retry<20){state.photoThumbnailRetries[id]=retry+1;window.setTimeout(()=>requestPhotoThumbnail(id),120);}
    else{state.photoThumbnailStatus[id]='error';if(state.activePhotoId===id){const f=state.sources.photos.getFeatures().find(x=>safeText(x.get('photo_id'))===id);if(f)showPhotoPopup(f.getProperties(),f.getGeometry().getCoordinates(),false);}}
  }
  function showPhotoPopup(photo,coord,requestThumbnail){
    const id=safeText(photo&&photo.photo_id); if(!id)return;
    state.activePhotoId=id; state.lastPopupMarkerId=null;
    showPopup(coord,photoPopupHtml(photo),element=>bindPhotoPopupMedia(element,photo));
    if(requestThumbnail!==false&&!safePhotoDataUri(photo.thumbnail))requestPhotoThumbnail(id);
  }
  function routePopup(r){const stops=[r.start].concat(r.waypoints||[]).concat([r.end]).filter(Boolean);return '<div class="sf-route-popup"><div class="route-popup-head"><div><div class="route-popup-team">'+escapeHtml(displayTeam(r.team))+'</div><div class="route-popup-option">'+escapeHtml(r.route_option||'')+' · '+escapeHtml(r.provider||'')+'</div></div><button class="popup-close" onclick="SunriseFinderMap.closeRouteInfo()">×</button></div><div class="route-metrics"><div><span>거리</span><strong>'+formatDistance(r.total_distance_m)+'</strong></div><div><span>시간</span><strong>'+formatDuration(r.total_duration_sec)+'</strong></div><div><span>비용</span><strong>'+formatMoney(r.toll_cost)+'</strong></div></div><ol class="route-stop-list">'+stops.map((s,i)=>'<li><span class="stop-order">'+(i+1)+'</span><span class="stop-name">'+escapeHtml(s)+'</span></li>').join('')+'</ol></div>';}
  function displayTeam(t){const m=safeText(t).match(/(\d+)/);return m?String(Number(m[1])).padStart(2,'0')+'팀':safeText(t||'-');}
  function onMapClick(evt){
    const f=state.map.forEachFeatureAtPixel(evt.pixel,x=>x,{hitTolerance:8}); if(!f){closePopup();return;}
    const kind=f.get('kind'); const coord=f.getGeometry().getClosestPoint(evt.coordinate);
    if(kind==='marker'){state.activePhotoId=null;state.selectedPointId=f.get('point_id');state.lastPopupMarkerId=f.get('point_id');showPopup(coord,markerPopup(f.getProperties()));state.layers.markers.changed();}
    else if(kind==='route'){state.activePhotoId=null;focusRoute(f.get('route_id'),false);showPopup(coord,routePopup(f.getProperties()));}
    else if(kind==='photo'){showPhotoPopup(f.getProperties(),coord,true);}
    else if(kind==='overlay'){state.activePhotoId=null;showPopup(coord,'<div class="sf-marker-popup"><div class="popup-head"><div><div class="title">'+escapeHtml(f.get('layer_name')||'공간레이어')+'</div><div class="addr">'+escapeHtml(f.get('name')||f.get('label')||'')+'</div></div><button class="popup-close" onclick="SunriseFinderMap.closeMarkerInfo()">×</button></div></div>');}
  }
  function showPopup(coord,html,bindActions){const el=byId('popup');el.innerHTML=html;el.style.display='block';el.style.visibility='visible';el.style.opacity='1';el.style.pointerEvents='auto';el.style.zIndex='10000';state.popup.setPosition(coord);if(typeof bindActions==='function')bindActions(el);}
  function closePopup(){const el=byId('popup');if(el){el.style.display='none';el.innerHTML='';}if(state.popup)state.popup.setPosition(undefined);state.lastPopupMarkerId=null;state.activePhotoId=null;}

  function stableHash(value){let hash=2166136261;const text=safeText(value);for(let i=0;i<text.length;i++){hash^=text.charCodeAt(i);hash=Math.imul(hash,16777619);}return (hash>>>0).toString(16);}
  function thematicKey(item,includeSld){const code=safeText(item.wms_code||item.code).toLowerCase();const style=safeText(item.style||'').toLowerCase();return code+'|'+style+'|'+(includeSld?'label:'+stableHash(item.sld_body||''):'shape');}
  function makeWmsSource(entry,fast){
    const options={
      url:fast?'/vworld/wms-fast?':'/vworld/wms?', params:entry.params,
      projection:'EPSG:3857', hidpi:false, ratio:1.08, interpolate:true
    };
    // The direct redirect behaves like a native GIS WMS request. The same-origin
    // Python proxy remains available when the provider rejects browser loading.
    if(!fast)options.crossOrigin='anonymous';
    const source=new ol.source.ImageWMS(options);
    source.on('imageloadend',()=>{
      entry.direct=fast; entry.errorCount=0;
      if(!entry.loaded){entry.loaded=true;state.wmsLoadState.loaded+=1;}
      status('WMS 표시 성공: '+entry.label+' · '+(fast?'직접':'안전 프록시')+' ('+state.wmsLoadState.loaded+'/'+state.wmsLoadState.requested+')');
    });
    source.on('imageloaderror',()=>{
      entry.errorCount=(entry.errorCount||0)+1;
      if(fast){switchWmsToProxy(entry);return;}
      if(!entry.failed){entry.failed=true;state.wmsLoadState.failed+=1;status('WMS 표시 실패: '+entry.label+' · API 키 WMS 권한·등록 도메인·레이어 코드를 확인하세요.');}
    });
    return source;
  }
  function restoreWmsDirect(entry){
    if(!entry||!entry.layer||!entry.directEligible||!entry.proxy||Date.now()<(entry.retryAt||0))return;
    entry.proxy=false;entry.failed=false;entry.errorCount=0;entry.layer.setSource(makeWmsSource(entry,true));
    status('WMS 직접경로 재시도: '+entry.label);
  }
  function switchWmsToProxy(entry){
    if(!entry||!entry.layer||entry.proxy)return;
    entry.proxy=true;entry.retryAt=Date.now()+45000;entry.errorCount=0;
    entry.layer.setSource(makeWmsSource(entry,false));
    status('WMS 직접경로 오류 · '+entry.label+'만 Python 프록시로 전환');
    window.setTimeout(()=>restoreWmsDirect(entry),45500);
  }
  function createWmsEntry(item,includeSld,zIndex,key){
    const wmsCode=safeText(item.wms_code||item.code).toLowerCase(); const styleCode=safeText(item.style||'').toLowerCase(); const label=safeText(item.title||item.name||wmsCode);
    const params={LAYERS:wmsCode,FORMAT:'image/png',TRANSPARENT:'TRUE',VERSION:'1.3.0',CRS:'EPSG:900913',EXCEPTIONS:'text/xml',TITLE:label};
    if(styleCode)params.STYLES=styleCode; if(includeSld&&item.sld_body)params.SLD_BODY=item.sld_body;
    const directEligible=!includeSld&&!item.sld_body;
    const entry={key:key,item:item,includeSld:includeSld,label:label,params:params,loaded:false,failed:false,proxy:!directEligible,direct:directEligible,directEligible:directEligible,errorCount:0,retryAt:0,source:null,layer:null};
    entry.source=makeWmsSource(entry,directEligible);
    entry.layer=new ol.layer.Image({opacity:includeSld?1:Number(item.opacity||0.55),source:entry.source,visible:true,zIndex:zIndex});
    entry.layer.set('vworld_code',wmsCode); entry.layer.set('vworld_name',label+(includeSld?' 라벨':'')); state.map.addLayer(entry.layer); return entry;
  }
  function setVWorldLayers(values){
    state.vworldLayers=normalizePayload('vworldLayers',values); if(!ensureMap())return;
    const visibleItems=state.vworldLayers.filter(item=>item.visible!==false&&safeText(item.wms_code||item.code)); const desired={};
    visibleItems.forEach((item,index)=>{const shapeKey=thematicKey(item,false);desired[shapeKey]={item:item,includeSld:false,zIndex:5+index*2};if(item.sld_body){const labelKey=thematicKey(item,true);desired[labelKey]={item:item,includeSld:true,zIndex:6+index*2};}});
    let removed=0,retained=0,added=0;
    Object.keys(state.thematicLayerMap).forEach(key=>{if(desired[key])return;const entry=state.thematicLayerMap[key];if(entry&&entry.layer)state.map.removeLayer(entry.layer);delete state.thematicLayerMap[key];removed+=1;});
    const additions=[];
    Object.keys(desired).forEach(key=>{const spec=desired[key];const existing=state.thematicLayerMap[key];if(existing){existing.item=spec.item;existing.layer.setOpacity(spec.includeSld?1:Number(spec.item.opacity||0.55));existing.layer.setZIndex(spec.zIndex);retained+=1;}else additions.push([key,spec]);});
    state.wmsLoadState={requested:additions.length,loaded:0,failed:0};
    additions.forEach(pair=>{const key=pair[0],spec=pair[1];state.thematicLayerMap[key]=createWmsEntry(spec.item,spec.includeSld,spec.zIndex,key);added+=1;});
    state.thematicLayers=Object.values(state.thematicLayerMap).map(entry=>entry.layer);
    if(!visibleItems.length){status('WMS 지도 레이어 선택 없음 · 기존 '+removed+'개 제거');return;}
    if(!added){status('WMS 레이어 유지 '+retained+'개 · 제거 '+removed+'개 · 재요청 없음');return;}
    status('WMS 레이어 유지 '+retained+'개 · 추가 '+added+'개 · 제거 '+removed+'개');
  }

  function setMapType(type){if(!ensureMap())return;const t=safeText(type).toUpperCase();state.baseLayers.base.setVisible(t==='BASE'||t==='ROADMAP');state.baseLayers.satellite.setVisible(t==='SATELLITE'||t==='SKYVIEW'||t==='HYBRID');state.baseLayers.hybrid.setVisible(t==='HYBRID');status('VWorld '+(t==='HYBRID'?'하이브리드':t==='SATELLITE'||t==='SKYVIEW'?'위성':'일반')+' 지도');}
  function fitBounds(){if(!ensureMap())return;const extent=ol.extent.createEmpty();let count=0;Object.values(state.sources).forEach(src=>src.getFeatures().forEach(f=>{ol.extent.extend(extent,f.getGeometry().getExtent());count++;}));if(count)state.map.getView().fit(extent,{padding:[50,50,50,50],maxZoom:16,duration:220});}
  function resizeMap(){if(state.map&&state.map.updateSize){try{state.map.updateSize();}catch(e){}}}
  function focusMarker(pointId,openInfo){if(!ensureMap())return false;const f=state.sources.markers.getFeatures().find(x=>safeText(x.get('point_id'))===safeText(pointId));if(!f)return false;state.selectedPointId=f.get('point_id');state.layers.markers.changed();state.map.getView().animate({center:f.getGeometry().getCoordinates(),zoom:Math.max(16,state.map.getView().getZoom()||0),duration:220});if(openInfo!==false)showPopup(f.getGeometry().getCoordinates(),markerPopup(f.getProperties()));status(safeText(f.get('name')||'지점')+' 위치로 이동');return true;}
  function focusOverlay(layerId){if(!ensureMap())return false;const features=state.sources.overlays.getFeatures().filter(x=>safeText(x.get('layer_id'))===safeText(layerId));if(!features.length)return false;const extent=ol.extent.createEmpty();features.forEach(f=>ol.extent.extend(extent,f.getGeometry().getExtent()));state.map.getView().fit(extent,{padding:[55,55,55,55],maxZoom:17,duration:220});status(safeText(features[0].get('layer_name')||'사업구간')+' 레이어 표시');return true;}
  function focusRoute(routeId,fit){if(!ensureMap())return false;const f=state.sources.routes.getFeatures().find(x=>safeText(x.get('route_id'))===safeText(routeId));if(!f)return false;state.focusedRouteId=f.get('route_id');state.focusedRouteTeam=f.get('team');state.layers.routes.changed();state.layers.markers.changed();if(fit!==false)state.map.getView().fit(f.getGeometry().getExtent(),{padding:[70,70,70,70],maxZoom:16,duration:220});status(displayTeam(f.get('team'))+' 경로 강조');return true;}
  function clearRouteFocus(){state.focusedRouteId=null;state.focusedRouteTeam=null;if(state.layers.routes)state.layers.routes.changed();if(state.layers.markers)state.layers.markers.changed();closePopup();status('전체 팀 경로 표시');}
  function markerAction(pointId,key,value){
    const payload={point_id:pointId};payload[key]=value;
    const marker=state.markers.find(x=>safeText(x.point_id)===safeText(pointId));
    if(marker){
      marker[key]=value;
      state.selectedPointId=marker.point_id;
      state.lastPopupMarkerId=marker.point_id;
      drawMarkers();
      const feature=state.sources.markers.getFeatures().find(x=>safeText(x.get('point_id'))===safeText(pointId));
      if(feature)showPopup(feature.getGeometry().getCoordinates(),markerPopup(marker));
    }
    if(state.pyBridge&&state.pyBridge.markerAction){
      try{state.pyBridge.markerAction(JSON.stringify(payload));status('지점 설정 반영: '+safeText(value));}
      catch(e){state.pendingBridgeCalls.push(payload);status('지점 설정 전달 재시도 중');}
    }else{
      state.pendingBridgeCalls.push(payload);
      window.setTimeout(flushBridgeCalls,120);
      status('지점 설정 연결 준비 중');
    }
  }
  function focusPhoto(photoId){if(!ensureMap())return;const id=safeText(photoId);const f=state.sources.photos.getFeatures().find(x=>safeText(x.get('photo_id'))===id);if(!f)return;const coord=f.getGeometry().getCoordinates();state.map.getView().animate({center:coord,zoom:17,duration:220});showPhotoPopup(f.getProperties(),coord,true);}
  function upsertPhoto(photo){
    const normalized=normalizePayload('photos',[photo])[0]||photo||{};const id=safeText(normalized.photo_id);if(!id)return;
    const idx=state.photos.findIndex(x=>safeText(x.photo_id)===id);if(idx>=0)state.photos[idx]=normalized;else state.photos.push(normalized);
    state.photoThumbnailStatus[id]=safePhotoDataUri(normalized.thumbnail)?'ready':'error';
    let f=state.sources.photos&&state.sources.photos.getFeatures().find(x=>safeText(x.get('photo_id'))===id);
    if(f){f.setProperties(Object.assign({kind:'photo'},normalized));state.layers.photos.changed();}
    else{drawPhotos();f=state.sources.photos.getFeatures().find(x=>safeText(x.get('photo_id'))===id);}
    if(state.activePhotoId===id&&f)showPhotoPopup(f.getProperties(),f.getGeometry().getCoordinates(),false);
  }

  function applyConfig(config){state.config=config||{};state.markers=normalizePayload('markers',state.config.markers);state.routes=normalizePayload('routes',state.config.routes);state.overlays=normalizePayload('overlays',state.config.overlays);state.photos=normalizePayload('photos',state.config.photos);state.vworldLayers=normalizePayload('vworldLayers',state.config.vworldLayers);if(!ensureMap())return;drawOverlays();drawRoutes();drawMarkers();drawPhotos();state.initialized=true;fitBounds();window.setTimeout(()=>setVWorldLayers(state.vworldLayers),120);status(state.config.contentMode==='spatial'?'VWorld 공간분석 지도 준비 · 레이어 '+state.overlays.length:'VWorld 경로 지도 준비 · 지점 '+state.markers.length+' · 경로 '+state.routes.length);}
  function init(config){state.pendingInit=config||{};ensureOpenLayers(()=>applyConfig(state.pendingInit));}

  window.SunriseFinderMap={
    init:init,setMapType:setMapType,fitBounds:fitBounds,resizeMap:resizeMap,
    setMarkers:v=>{state.markers=normalizePayload('markers',v);drawMarkers();},
    setRoutes:v=>{state.routes=normalizePayload('routes',v);drawRoutes();},
    setOverlays:v=>{state.overlays=normalizePayload('overlays',v);drawOverlays();},
    setPhotos:v=>{state.photos=normalizePayload('photos',v);drawPhotos();},
    setVWorldLayers:setVWorldLayers,upsertPhoto:upsertPhoto,focusPhoto:focusPhoto,
    focusMarker:focusMarker,focusOverlay:focusOverlay,focusRoute:focusRoute,clearRouteFocus:clearRouteFocus,
    openMarkerInfo:id=>{const f=state.sources.markers&&state.sources.markers.getFeatures().find(x=>safeText(x.get('point_id'))===safeText(id));if(f){state.activePhotoId=null;showPopup(f.getGeometry().getCoordinates(),markerPopup(f.getProperties()));}},
    closeMarkerInfo:closePopup,closeRouteInfo:closePopup,closePhotoInfo:closePopup,
    markerAction:markerAction
  };
  initWebChannel();
})();
