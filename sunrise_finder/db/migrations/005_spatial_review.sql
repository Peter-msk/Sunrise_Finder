CREATE TABLE IF NOT EXISTS project_overlays (
    layer_id TEXT PRIMARY KEY,
    name TEXT NOT NULL DEFAULT '',
    analysis_role TEXT NOT NULL DEFAULT 'reference',
    source_layer_id TEXT NOT NULL DEFAULT '',
    buffer_distance_m REAL NOT NULL DEFAULT 0,
    payload_json TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS vworld_layer_selection (
    code TEXT PRIMARY KEY,
    name TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT '',
    visible INTEGER NOT NULL DEFAULT 1,
    analysis_enabled INTEGER NOT NULL DEFAULT 1,
    opacity REAL NOT NULL DEFAULT 0.55,
    memo TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS spatial_analysis_results (
    result_id TEXT PRIMARY KEY,
    source_layer_id TEXT NOT NULL DEFAULT '',
    vworld_layer_code TEXT NOT NULL DEFAULT '',
    vworld_layer_name TEXT NOT NULL DEFAULT '',
    feature_name TEXT NOT NULL DEFAULT '',
    relation TEXT NOT NULL DEFAULT '',
    distance_m REAL NOT NULL DEFAULT 0,
    intersection_area_sqm REAL NOT NULL DEFAULT 0,
    added_to_points INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT '',
    memo TEXT NOT NULL DEFAULT '',
    geometry_json TEXT NOT NULL DEFAULT '{}',
    properties_json TEXT NOT NULL DEFAULT '{}'
);

CREATE INDEX IF NOT EXISTS idx_spatial_results_layer ON spatial_analysis_results(vworld_layer_code);
CREATE INDEX IF NOT EXISTS idx_spatial_results_relation ON spatial_analysis_results(relation);
