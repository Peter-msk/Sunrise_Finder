CREATE TABLE IF NOT EXISTS photo_file_index (
    fingerprint TEXT NOT NULL,
    fingerprint_engine TEXT NOT NULL,
    file_path TEXT NOT NULL,
    file_name TEXT NOT NULL,
    file_size_bytes INTEGER NOT NULL DEFAULT 0,
    modified_ns INTEGER NOT NULL DEFAULT 0,
    indexed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (fingerprint, fingerprint_engine, file_path)
);

CREATE INDEX IF NOT EXISTS idx_photo_file_index_name_size
    ON photo_file_index(file_name, file_size_bytes);
CREATE INDEX IF NOT EXISTS idx_photo_file_index_fingerprint
    ON photo_file_index(fingerprint, fingerprint_engine);
CREATE INDEX IF NOT EXISTS idx_photo_records_fingerprint
    ON photo_records(fingerprint, fingerprint_engine);
CREATE INDEX IF NOT EXISTS idx_photo_records_linked_point
    ON photo_records(linked_point_id);

DROP VIEW IF EXISTS v_photo_point_summary;
CREATE VIEW v_photo_point_summary AS
SELECT
    p.photo_id,
    p.file_name,
    p.captured_at,
    p.longitude,
    p.latitude,
    p.direction_deg,
    p.location_source,
    p.status AS photo_status,
    s.point_id,
    s.name AS point_name,
    COALESCE(s.jibun_address, s.road_address, s.original_input) AS point_address
FROM photo_records AS p
LEFT JOIN survey_points AS s ON s.point_id = p.linked_point_id;
