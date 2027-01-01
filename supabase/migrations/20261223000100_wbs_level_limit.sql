-- Mirror of 20261223_0001_wbs_level_limit.py
ALTER TABLE public.projects ADD COLUMN wbs_max_levels smallint NOT NULL DEFAULT 4;

ALTER TABLE public.projects ADD CONSTRAINT ck_projects_wbs_max_levels CHECK (wbs_max_levels BETWEEN 1 AND 5);
