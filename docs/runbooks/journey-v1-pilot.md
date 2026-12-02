# Journey V1 — piloto (A13, plan v3 del 29/11/2026)

## Destino y configuración
Solo proyecto `c2pro-projectgraph-pilot`, entorno `pilot`, servicios `C2Pro-Integrated-UAT-API` y `C2Pro-Integrated-UAT-Worker`. Solo L0 fusiona e indica despliegues; G2 ejecuta con L0. Sin producción, workers nuevos, migraciones manuales ni real_ai_governor.
Preparar variables sin aplicar ni provocar autodeploy antes del backup y la ventana acordada. Ambos servicios: `C2PRO_DOCKER_TARGET=uat` (ARG del Dockerfile; default production); verificar imagen con `scripts/run_uat_api.sh`. Conservar start commands API `bash scripts/run_uat_api.sh` y worker `bash scripts/run_worker.sh`.
Copiar `C2PRO_N4_*` del worker al API sin mostrar secretos ni sustituir referencias por valores resueltos; comparar ambos. Fijar en ambos:

| Variable | Valor |
|---|---|
| C2PRO_N4_GRAPH_LEDGER_ENABLED | 1 |
| C2PRO_N4_GRAPH_RUN_USD | ≤ 5, importe explícito aprobado |
| C2PRO_N4_GRAPH_WINDOW_USD | 0.40 |
| C2PRO_N4_GRAPH_PRIMARY_PROVIDER | openai |
| C2PRO_N12_MODE | off |
| C2PRO_AI_MOCK | 0 |
| C2PRO_SKIP_HITL | 0 |
| C2PRO_DIRECT_FALLBACK_ENABLED | 0 |
Conservar geometría/ruta aprobadas; confirmar tenant, presupuesto global y bucket TENANT del periodo UTC. No reiniciar gasto ni asumir crédito disponible; antes de C1, RUN_USD no puede superar el menor entre saldo total restante acreditado y crédito disponible del proveedor.

## Antes de CADA despliegue (también rollback)
Confirmar referencia efectiva PostgreSQL del API/worker. En equipo autorizado fuera de Railway con credenciales en entorno/PGPASSFILE protegido, ejecutar
`umask 077`, `pg_dump --format=custom --file="$BACKUP_PATH"` y
`pg_restore --list "$BACKUP_PATH" >/dev/null`. Verificar salida cero, tamaño no nulo, permisos y ubicación externa protegida. Registrar fecha, destino no secreto, commit y tamaño. Sin backup verificable, STOP.
No publicar dumps, DSN, tokens ni contenido de contratos en GitHub.

## Despliegue 0 (30/11, 13:00) y despliegue 1 (20:30)
L0 verifica CI ci-status integrado e indica GO. Desplegar solo esa composición, comprobar SUCCESS, start commands, health HTTP 200 y logs; dentro de cada contenedor desde /app:

```bash
python scripts/journey_v1_pilot_preflight.py --tenant-id "$PILOT_TENANT_ID"
```

Preflight de solo lectura: _limits, flags, Tesseract, Alembic, presupuesto sin duplicar UNKNOWN ni olvidar liquidaciones anteriores al reset. No acredita crédito real ni autoriza llamadas; B5 concilia consola/ledger y el owner reserva atómicamente. HOLD de preflight o configuración: detener llamadas facturables, corregir la causa sin rollback y repetir preflight. Solo un fallo de arranque o health autoriza rollback.

Rollback con L0 a 799ce53 (solo fallo de arranque o health): API `484e6996`, worker `f3716377` (verificar IDs completos/destino); restaurar configuración compatible, nunca degradar/restaurar BD automáticamente. Mock/skip siguen off. Health y aviso a Presidencia.

## Smoke real acotado (P0b)
Usar exclusivamente el PDF sintético P0b de 2 páginas con IA real OpenAI directa, autorizado por L0. Sin activar mock, saltar HITL ni habilitar N12. En ambos servicios, fijar temporalmente `C2PRO_JV1_PROFILE=smoke`, `C2PRO_N4_GRAPH_RUN_USD=0.10`, `C2PRO_N4_GRAPH_WINDOW_USD=0.092190` y `C2PRO_N4_GRAPH_WINDOW_CHARS=5000`. Confirmar los valores efectivos y ejecutar preflight antes de cualquier llamada. Si hay coste incierto, detener sin reintentar.

Comprobar waiting_for_review, los cuatro pins analysis_n4_run_id/revision_id/source_sha256/coverage, GET n4-findings 200, cobertura examined/gaps y coste liquidado en el ledger (máximo 0.10 USD). No aprobar automáticamente. Informar a L0 y restaurar en ambos servicios `C2PRO_JV1_PROFILE=pilot`, `C2PRO_N4_GRAPH_RUN_USD=5`, `C2PRO_N4_GRAPH_WINDOW_USD=0.40` y `C2PRO_N4_GRAPH_WINDOW_CHARS=12000`, verificando los valores efectivos; no ampliar presupuesto ni reintentar automáticamente.

## Datos reales y recuperación
01/12 08:30: C1 público, OpenAI directo, GO Presidencia y preflight/B5 conformes; coste por ventana a G5. 429/timeout incierto: UNCERTAIN_HOLD sin retry. USD 5 total.

Antes del 02/12 10:00 y C2–C6: prefijo R2 propio UAT, pg_dump cifrado fuera de Railway con clave aprobada, pg_restore real comprobado en BD aislada. `pg_restore --list` no basta. Si falta cualquiera, prohibido subir privados. Nunca guardar contratos/backups en repo.

### A6 — exact N4 model and attempt limit

- `C2PRO_N4_MODEL`: exact ID, not a tier or alias. Anthropic defaults explicitly to `claude-sonnet-4-6` and requires verified routing prices/capacity; OpenAI uses the already approved direct route, and an explicit ID must match it. Unknown/mismatched configurations fail before the runner.
- `C2PRO_N4_MAX_ATTEMPTS`: integer 1–10, default 2 on the governed bridge. Each permitted replay attempt still needs its own existing ledger reservation; there are no transport retries, no retry of uncertain charges, and no new budget authorization. Standalone direct transport defaults to attempt 1.
- Both findings reads expose the ledger's reserved and observed model per receipt; missing observations remain null.
