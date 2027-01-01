-- Mirror of apps/api/alembic/versions/20261227_0001_project_ai_authorization_operator.py
--
-- Records which operator ran the audited project AI consent command. Additive and nullable: the
-- consent event already carries the administrator who decided (actor_id); the operator who ran
-- the one-shot command can be a different person.

ALTER TABLE public.project_ai_authorization_events
    ADD COLUMN operator_identity text NULL;

ALTER TABLE public.project_ai_authorization_events
    ADD CONSTRAINT ck_project_ai_operator_identity
    CHECK (operator_identity IS NULL
           OR length(btrim(operator_identity)) BETWEEN 1 AND 128);
