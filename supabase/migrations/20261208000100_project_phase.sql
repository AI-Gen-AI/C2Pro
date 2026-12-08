-- Mirror of 20261208_0001_project_phase.py
ALTER TABLE public.projects ADD COLUMN project_phase varchar(32) NULL;

ALTER TABLE public.projects ADD CONSTRAINT ck_projects_project_phase CHECK (project_phase IS NULL OR project_phase IN ('OFERTA', 'NEGOCIACION', 'FIRMADO', 'EJECUCION'));
