-- Mirror of 20270101_0003_n4_tenant_directory.py
CREATE SCHEMA IF NOT EXISTS n4_ops;

REVOKE ALL ON SCHEMA n4_ops FROM PUBLIC;

CREATE OR REPLACE FUNCTION n4_ops.list_tenant_ids()
RETURNS TABLE (tenant_id uuid)
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
    SELECT t.id AS tenant_id
      FROM public.tenants AS t
     ORDER BY t.id
$$;

COMMENT ON FUNCTION n4_ops.list_tenant_ids() IS
    'Identificadores de cliente para el barrido de topes N4; SECURITY DEFINER, solo id, sin escritura';

REVOKE ALL ON FUNCTION n4_ops.list_tenant_ids() FROM PUBLIC;

DO $do$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'c2pro_app') THEN
        EXECUTE 'GRANT USAGE ON SCHEMA n4_ops TO c2pro_app';
        EXECUTE 'GRANT EXECUTE ON FUNCTION n4_ops.list_tenant_ids() TO c2pro_app';
    END IF;
END $do$;
