# Piloto: auditoría de alertas antiguas de plazos (A6)

G2 ejecuta este inventario **después** del despliegue y del health del piloto, dentro de la ventana autorizada del [runbook](./journey-v1-pilot-release-checklist.md). El script no despliega, no recalcula y no borra, retira ni cambia ninguna alerta.

1. Verifica el entorno, el tenant y el proyecto sintético del piloto. Usa una credencial de solo lectura ya aprovisionada para el piloto, inyectada como `PILOT_AUDIT_DATABASE_URL`; no la pases como argumento ni la saques de su almacenamiento protegido. El rol debe poder leer el proyecto y sus alertas y proyecciones bajo RLS. No uses credenciales de producción.
2. Recupera del registro del despliegue la hora efectiva en que la API del piloto empezó a servir la corrección G5-02. No la sustituyas por la hora de fusión ni por el comienzo de la ventana. Si falta el dato, consulta a G2 antes de interpretar el informe. El filtro es estricto: `created_at < --before`; no usa la fecha de vencimiento para determinar antigüedad.
3. Desde `apps/api`, con las dependencias instaladas y la variable cargada por el entorno, usa los identificadores y el corte verificados. Conserva la salida como archivo privado, no en GitHub ni en logs públicos.

```bash
umask 077
python -m scripts.journey_v1_audit_stale_deadline_alerts \
  --tenant "$PILOT_TENANT_ID" --project "$PILOT_PROJECT_ID" \
  --before "$G5_02_FIX_LIVE_AT" > auditoria-alertas-piloto.json
```

`G5_02_FIX_LIVE_AT` acepta fecha y hora ISO 8601 con desplazamiento, por ejemplo `2026-12-23T18:00:00+01:00` (solo ilustrativo). El script termina con error si el proyecto no se ve con el tenant indicado, si el esquema no se puede leer o si se supera el límite de 10.000 filas. En esos casos no emite un informe parcial.

## Interpretación

- `proponer_revision_para_limpieza`: hay fecha guardada y la cita da indicios de garantía, oferta, penalización o un hecho pasado, pero el extractor actual no reconoce una obligación. Revisa en privado la cláusula de origen. El informe no autoriza una limpieza ni indica que sea seguro borrar el registro.
- `conservar`: el extractor aún reconoce la fecha de la obligación en la cita, incluso si la fecha ya pasó.
- `revisar`: hay otra obligación en la cita, falta evidencia o la causa no está clara; no se propone limpiar.
- `ya_retirada`: la proyección ya está retirada y no se propone otra acción.

La salida incluye identificadores, fechas y motivos, no el texto de contratos ni la conexión. Un resultado vacío significa que no hay alertas de la regla de plazos visibles con esos límites y esa credencial; verifica el ámbito declarado y la visibilidad antes de darlo por definitivo. Comunica a L0 el recuento y la evidencia revisada; cualquier limpieza posterior requiere su propia decisión y ejecución.
