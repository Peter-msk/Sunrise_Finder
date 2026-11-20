(function (global) {
  'use strict';

  function text(value) {
    return value === undefined || value === null ? '' : String(value);
  }

  function finiteText(value) {
    if (value === undefined || value === null || value === '') return '';
    const n = Number(value);
    return Number.isFinite(n) ? String(value) : '';
  }

  function finiteNumber(value, fallback) {
    const n = Number(value);
    return Number.isFinite(n) ? n : fallback;
  }

  function normalizeMarker(raw) {
    const value = raw && typeof raw === 'object' ? raw : {};
    return {
      point_id: value.point_id,
      name: text(value.name),
      x: finiteText(value.x),
      y: finiteText(value.y),
      address: text(value.address),
      role: text(value.role || '미지정'),
      team: text(value.team || '1팀'),
      visible: value.visible !== false,
      memo: text(value.memo),
      fixed_team_assignment: value.fixed_team_assignment === true,
      fixed_route_endpoint: value.fixed_route_endpoint === true,
      route_priority: value.route_priority === true
    };
  }

  function normalizePhoto(raw) {
    const value = raw && typeof raw === 'object' ? raw : {};
    const longitude = finiteText(value.longitude !== undefined ? value.longitude : value.x);
    const latitude = finiteText(value.latitude !== undefined ? value.latitude : value.y);
    return {
      photo_id: text(value.photo_id),
      file_name: text(value.file_name),
      captured_at: text(value.captured_at),
      x: longitude,
      y: latitude,
      longitude: longitude,
      latitude: latitude,
      altitude_m: finiteText(value.altitude_m),
      direction_deg: finiteText(value.direction_deg),
      camera: text(value.camera),
      memo: text(value.memo),
      thumbnail: text(value.thumbnail),
      thumbnail_url: text(value.thumbnail_url),
      gps_status: text(value.gps_status),
      linked_point_id: Number.isFinite(Number(value.linked_point_id)) ? Number(value.linked_point_id) : 0,
      location_source: text(value.location_source)
    };
  }

  function normalizeRoute(raw) {
    const value = raw && typeof raw === 'object' ? raw : {};
    const waypoints = Array.isArray(value.waypoints) ? value.waypoints.map(text) : [];
    const path = Array.isArray(value.path) ? value.path : [];
    const segments = Array.isArray(value.segments) ? value.segments : [];
    return Object.assign({}, value, {
      route_id: text(value.route_id),
      team: text(value.team),
      route_option: text(value.route_option),
      start: text(value.start),
      waypoints: waypoints,
      end: text(value.end),
      path: path,
      segments: segments,
      status: text(value.status),
      provider: text(value.provider || 'TMAP')
    });
  }

  function normalizeOverlayFeature(raw) {
    const value = raw && typeof raw === 'object' ? raw : {};
    const kind = text(value.kind || value.type).toLowerCase();
    return Object.assign({}, value, {
      kind: kind,
      name: text(value.name),
      coordinates: Array.isArray(value.coordinates) ? value.coordinates : [],
      properties: value.properties && typeof value.properties === 'object' ? value.properties : {}
    });
  }

  function normalizeOverlay(raw) {
    const value = raw && typeof raw === 'object' ? raw : {};
    const features = Array.isArray(value.features) ? value.features.map(normalizeOverlayFeature) : [];
    return {
      id: text(value.id || value.layer_id),
      layer_id: text(value.layer_id || value.id),
      name: text(value.name),
      color: text(value.color || '#e11d48'),
      visible: value.visible !== false,
      analysis_role: text(value.analysis_role),
      source_layer_id: text(value.source_layer_id),
      buffer_distance_m: finiteNumber(value.buffer_distance_m, 0),
      features: features
    };
  }

  function normalizeVWorldLayer(raw) {
    const value = raw && typeof raw === 'object' ? raw : {};
    const code = text(value.code).toLowerCase();
    return {
      code: code,
      name: text(value.name),
      category: text(value.category),
      visible: value.visible !== false,
      analysis_enabled: value.analysis_enabled !== false,
      opacity: Math.max(0, Math.min(1, finiteNumber(value.opacity, 0.55))),
      wms_code: text(value.wms_code || code).toLowerCase(),
      wfs_code: text(value.wfs_code || code).toLowerCase(),
      style: text(value.style || value.style_code || '').toLowerCase(),
      title: text(value.title || value.name),
      sld_body: text(value.sld_body),
      note: text(value.note)
    };
  }

  function normalizeArray(kind, values) {
    const source = Array.isArray(values) ? values : [];
    let fn = normalizeMarker;
    if (kind === 'photos') fn = normalizePhoto;
    else if (kind === 'routes') fn = normalizeRoute;
    else if (kind === 'overlays') fn = normalizeOverlay;
    else if (kind === 'vworldLayers') fn = normalizeVWorldLayer;
    return source.map(fn);
  }

  global.SunriseFinderContracts = {
    normalizeArray: normalizeArray,
    normalizeMarker: normalizeMarker,
    normalizePhoto: normalizePhoto,
    normalizeRoute: normalizeRoute,
    normalizeOverlay: normalizeOverlay,
    normalizeOverlayFeature: normalizeOverlayFeature,
    normalizeVWorldLayer: normalizeVWorldLayer
  };
})(window);
