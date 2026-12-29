-- 053: Covering and composite indexes for bitemporal parameter resolution.
-- Supports Index-Only chapter visibility checks in resolve_parameters() and
-- selective (param_key, dimension, jurisdiction_code) filtering on parameters.

CREATE INDEX IF NOT EXISTS idx_policy_chapters_id_recorded
    ON policy_chapters (chapter_id)
    INCLUDE (recorded_period);

CREATE INDEX IF NOT EXISTS idx_parameters_key_dim_jur
    ON parameters (param_key, dimension, jurisdiction_code);
