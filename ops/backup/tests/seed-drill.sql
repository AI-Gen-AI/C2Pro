-- Esquema y datos sintéticos para el ensayo de restauración de ops/backup.
-- Nada de datos reales: identificadores y textos inventados.
-- Incluye RLS para comprobar que las políticas sobreviven al ciclo copia/restauración.

create table tenants (
  id uuid primary key,
  name text not null,
  created_at timestamptz not null default '2026-12-01T00:00:00Z'::timestamptz
);

create table documents (
  id uuid primary key,
  tenant_id uuid not null references tenants (id),
  title text not null,
  sha256 text not null,
  content_text text not null
);

create table analyses (
  id uuid primary key,
  document_id uuid not null references documents (id),
  status text not null,
  findings jsonb not null default '{}'::jsonb
);

create table alembic_version (version_num varchar(32) primary key);
insert into alembic_version (version_num) values ('20260403_0003');

alter table documents enable row level security;
create policy documents_tenant_isolation on documents
  using (tenant_id = current_setting('app.tenant_id', true)::uuid);

alter table analyses enable row level security;
create policy analyses_tenant_isolation on analyses
  using (
    exists (
      select 1
      from documents d
      where d.id = analyses.document_id
        and d.tenant_id = current_setting('app.tenant_id', true)::uuid
    )
  );

insert into tenants (id, name) values
  ('11111111-1111-4111-8111-111111111111', 'Constructora Sintética Uno'),
  ('22222222-2222-4222-8222-222222222222', 'EPC de Ensayo Dos');

insert into documents (id, tenant_id, title, sha256, content_text) values
  ('aaaaaaaa-0000-4000-8000-000000000001', '11111111-1111-4111-8111-111111111111',
   'Contrato sintético de ensayo', repeat('a', 64),
   'Contrato de obra sintético para el ensayo de restauración. Sin datos reales.'),
  ('aaaaaaaa-0000-4000-8000-000000000002', '11111111-1111-4111-8111-111111111111',
   'Cronograma sintético de ensayo', repeat('b', 64),
   'Cronograma de hitos inventado para el ensayo de restauración.'),
  ('aaaaaaaa-0000-4000-8000-000000000003', '22222222-2222-4222-8222-222222222222',
   'Presupuesto sintético de ensayo', repeat('c', 64),
   'Presupuesto por capítulos inventado para el ensayo de restauración.'),
  ('aaaaaaaa-0000-4000-8000-000000000004', '22222222-2222-4222-8222-222222222222',
   'Adenda sintética de ensayo', repeat('d', 64),
   'Adenda inventada para el ensayo de restauración.');

insert into analyses (id, document_id, status, findings) values
  ('bbbbbbbb-0000-4000-8000-000000000001', 'aaaaaaaa-0000-4000-8000-000000000001',
   'analizado', '{"plazos": 2, "importes": 3}'),
  ('bbbbbbbb-0000-4000-8000-000000000002', 'aaaaaaaa-0000-4000-8000-000000000003',
   'analizado', '{"capitulos": 5}'),
  ('bbbbbbbb-0000-4000-8000-000000000003', 'aaaaaaaa-0000-4000-8000-000000000004',
   'pendiente', '{}');
