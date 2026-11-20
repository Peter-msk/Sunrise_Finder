-- TM 좌표 컬럼은 ProjectDatabase._apply_compatibility_columns에서 기존 DB에 안전하게 추가한다.
CREATE INDEX IF NOT EXISTS idx_survey_points_tm_zone ON survey_points(tm_zone, tm_crs);
