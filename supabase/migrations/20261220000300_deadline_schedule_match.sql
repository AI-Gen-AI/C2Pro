ALTER TABLE contract_deadlines ADD COLUMN schedule_match jsonb
        CHECK (schedule_match IS NULL OR jsonb_typeof(schedule_match) = 'object');
