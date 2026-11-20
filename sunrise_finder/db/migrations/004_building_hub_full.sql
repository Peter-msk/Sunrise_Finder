-- 건축HUB 10종 상세기능 컬럼은 ProjectDatabase._apply_compatibility_columns에서 안전하게 추가한다.
CREATE INDEX IF NOT EXISTS idx_building_registers_status ON building_registers(status);
