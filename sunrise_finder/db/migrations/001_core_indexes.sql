CREATE INDEX IF NOT EXISTS idx_survey_points_name ON survey_points(name);
CREATE INDEX IF NOT EXISTS idx_survey_points_xy ON survey_points(x, y);
CREATE INDEX IF NOT EXISTS idx_route_plans_team_status ON route_plans(team, status);
CREATE INDEX IF NOT EXISTS idx_building_registers_point ON building_registers(point_id);
CREATE INDEX IF NOT EXISTS idx_photo_records_filename ON photo_records(file_name);
CREATE INDEX IF NOT EXISTS idx_photo_records_captured_at ON photo_records(captured_at);
