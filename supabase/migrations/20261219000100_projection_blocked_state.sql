-- Mirror of 20261219_0001_projection_blocked_state.py
ALTER TABLE system_recovery.trusted_projection_index ADD COLUMN projection_detail jsonb NULL;

ALTER TABLE system_recovery.trusted_projection_index DROP CONSTRAINT ck_trusted_projection_index_state;

ALTER TABLE system_recovery.trusted_projection_index ADD CONSTRAINT ck_trusted_projection_index_state CHECK (projection_state IN ('pending','projected','obsolete','blocked'));
