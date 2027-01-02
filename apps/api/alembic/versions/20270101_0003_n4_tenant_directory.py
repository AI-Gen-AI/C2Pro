"""Directorio de clientes para el barrido mensual de topes N4.

`public.tenants` lleva RLS desde `20260205_0001_enable_rls_policies.py` y su política
de SELECT es fail-closed desde `20260318_0002_fix_rls_policies_fail_closed.py`
(`id = NULLIF(current_setting('app.current_tenant', true), '')::uuid`). El barrido de
topes tiene que enumerar clientes justo ANTES de fijar contexto, así que con un rol de
mínimo privilegio no ve ninguno y devuelve `no_tenants_visible`: no provisiona nada y
lo dice. Con el rol dueño de la tabla funciona, porque `tenants` no lleva FORCE RLS.

Esta migración da al barrido una vía limpia para enumerar sin abrir la tabla: una
función SECURITY DEFINER que devuelve SOLO los identificadores, como las de
`auth_bootstrap` en `20260319_0001_add_auth_bootstrap_functions.py`.

No se relaja nada de `public.tenants`: la tabla sigue con su RLS y su política
fail-closed, y nadie gana acceso a sus columnas. La función no acepta filtros, no
devuelve más que el id y no escribe.

`n4_ops` es un esquema de solo lectura: sin USAGE para PUBLIC, sin EXECUTE para
PUBLIC y con EXECUTE únicamente para el rol del worker, que se concede aquí si el rol
existe (el arranque del despliegue lo provisiona; esta migración no crea roles).
"""

from alembic import op

revision = "20270101_0003"
down_revision = "20270101_0002"
branch_labels = None
depends_on = None

SUPABASE_MIRROR = "20270101000300_n4_tenant_directory.sql"

#: Rol de la aplicación y del worker; si no existe, el arranque del despliegue lo
#: crea y esta migración no inventa roles.
_WORKER_ROLE = "c2pro_app"

_UPGRADE_SCHEMA = (
    "CREATE SCHEMA IF NOT EXISTS n4_ops",
    "REVOKE ALL ON SCHEMA n4_ops FROM PUBLIC",
)

_UPGRADE_FUNCTION = (
    """CREATE OR REPLACE FUNCTION n4_ops.list_tenant_ids()
RETURNS TABLE (tenant_id uuid)
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
    SELECT t.id AS tenant_id
      FROM public.tenants AS t
     ORDER BY t.id
$$""",
    """COMMENT ON FUNCTION n4_ops.list_tenant_ids() IS
    'Identificadores de cliente para el barrido de topes N4; SECURITY DEFINER, solo id, sin escritura'""",
    "REVOKE ALL ON FUNCTION n4_ops.list_tenant_ids() FROM PUBLIC",
)

#: EXECUTE solo para el rol del worker, y solo si el rol existe ya.
_UPGRADE_GRANTS = (
    f"""DO $do$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{_WORKER_ROLE}') THEN
        EXECUTE 'GRANT USAGE ON SCHEMA n4_ops TO {_WORKER_ROLE}';
        EXECUTE 'GRANT EXECUTE ON FUNCTION n4_ops.list_tenant_ids() TO {_WORKER_ROLE}';
    END IF;
END $do$""",
)

UPGRADE_STATEMENTS = _UPGRADE_SCHEMA + _UPGRADE_FUNCTION + _UPGRADE_GRANTS

DOWNGRADE_STATEMENTS = (
    "DROP FUNCTION IF EXISTS n4_ops.list_tenant_ids()",
    "DROP SCHEMA IF EXISTS n4_ops",
)


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for statement in DOWNGRADE_STATEMENTS:
        op.execute(statement)


def supabase_sql() -> str:
    return (
        "-- Mirror of 20270101_0003_n4_tenant_directory.py\n"
        + "\n\n".join(statement.strip() + ";" for statement in UPGRADE_STATEMENTS)
        + "\n"
    )
