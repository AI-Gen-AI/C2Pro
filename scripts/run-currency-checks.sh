#!/usr/bin/env bash
# Comprobaciones de la moneda por línea de coste (PR de la moneda por línea).
#
# Ejecuta, en este orden y sobre el checkout donde se lance:
#   1. pytest unitario de la API (sin base de datos ni proveedores)
#   2. vitest del componente de costes
#   3. tsc --noEmit y eslint de la web
#   4. generate:api:check (orval + prettier + git diff --exit-code)
#
# Devuelve 0 solo si todo pasa. Uso:  ./scripts/run-currency-checks.sh
# Variables: SKIP_PROVISION=1 para no instalar dependencias (falla si faltan).

set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

FAILED=()
PASSED=()

step() {
  local name="$1"; shift
  echo
  echo "=== $name"
  if "$@"; then
    PASSED+=("$name")
  else
    echo "--- FALLO: $name" >&2
    FAILED+=("$name")
  fi
}

provision_api() {
  local api="$ROOT/apps/api"
  if [ -x "$api/.venv/bin/python" ]; then return 0; fi
  if [ "${SKIP_PROVISION:-0}" = "1" ]; then
    echo "Falta $api/.venv y SKIP_PROVISION=1" >&2
    return 1
  fi
  echo "Creando el entorno de la API en apps/api/.venv"
  python3 -m venv "$api/.venv" || return 1
  "$api/.venv/bin/python" -m pip install -q --upgrade pip || return 1
  "$api/.venv/bin/python" -m pip install -q -r "$api/requirements.txt" || return 1
  # thinc/spacy rompen la cadena de importación con numpy 2.x
  "$api/.venv/bin/python" -m pip install -q "numpy<2" || return 1
}

provision_web() {
  local web="$ROOT/apps/web"
  if [ -d "$web/node_modules" ]; then return 0; fi
  if [ "${SKIP_PROVISION:-0}" = "1" ]; then
    echo "Falta $web/node_modules y SKIP_PROVISION=1" >&2
    return 1
  fi
  ( cd "$web" && pnpm install --frozen-lockfile ) || return 1
}

api_tests() {
  (
    cd "$ROOT/apps/api" || exit 1
    export ENVIRONMENT=test DEBUG=true \
      DATABASE_URL="postgresql://nonsuperuser:test@localhost:5433/c2pro_test" \
      SUPABASE_URL="https://test.supabase.co" SUPABASE_ANON_KEY=test \
      SUPABASE_SERVICE_ROLE_KEY=test \
      JWT_SECRET_KEY="test-secret-key-min-32-chars-required-for-testing-purposes-only" \
      JWT_ALGORITHM=HS256
    .venv/bin/python -m pytest tests/unit/procurement/test_adr037_moneda_acreditada.py -q --no-header
  )
}

web_component_tests() {
  ( cd "$ROOT/apps/web" && pnpm exec vitest run --config vitest.config.mts components/features/procurement/ProcurementPackageCosts.test.tsx )
}

web_typecheck() {
  ( cd "$ROOT/apps/web" && pnpm typecheck )
}

web_lint() {
  ( cd "$ROOT/apps/web" && pnpm lint )
}

web_api_drift() {
  ( cd "$ROOT/apps/web" && pnpm generate:api:check )
}

echo "Comprobaciones de la moneda por línea — $(git rev-parse --short HEAD 2>/dev/null || echo 'sin git')"

if ! provision_api; then FAILED+=("aprovisionar la API"); fi
if ! provision_web; then FAILED+=("aprovisionar la web"); fi

if [ ${#FAILED[@]} -eq 0 ]; then
  step "pytest: moneda por línea (API)" api_tests
  step "vitest: ProcurementPackageCosts" web_component_tests
  step "tsc --noEmit" web_typecheck
  step "eslint" web_lint
  step "generate:api:check" web_api_drift
fi

echo
echo "=== Resumen"
for name in "${PASSED[@]:-}"; do [ -n "$name" ] && echo "  OK      $name"; done
for name in "${FAILED[@]:-}"; do [ -n "$name" ] && echo "  FALLA   $name"; done

if [ ${#FAILED[@]} -ne 0 ]; then
  echo
  echo "Hay ${#FAILED[@]} comprobación(es) que no pasan." >&2
  exit 1
fi
echo
echo "Todo pasa."
