# C4 · Alertas de Compras por hito: contrato de bandas y severidad

Desarrollo (Instinct), 27/12/2026. Contrato que fija la batería RED de la PR #1497. No implementa C4: describe qué debe cumplir cuando se implemente y concilia la instrucción de bandas proporcionales publicada en el hilo (`c4-bandas-proporcionales-20261226`) con ADR-037 D7.

## Qué se mide

Para cada hito de un paquete, el límite «comprar antes de» sale del plazo del paquete: fabricación + transporte + ciclo de compra en suministro; movilización + ciclo de contratación en subcontrato. El paquete crítico usa el camino crítico o el marcado manual.

## Bandas

Paquete **no comprado** y límite no pasado: los días restantes son estrictamente menores que `max(mínimo de días, porcentaje × plazo)`. Por defecto 25 %, 50 % en críticos, mínimo 3 días en ambos.

| Situación | Banda | Alerta | Severidad |
| --- | --- | --- | --- |
| Días restantes ≥ ventana | A tiempo | Ninguna | — |
| Días restantes < ventana | Justo | Abierta | ALTA |
| Límite pasado y no comprado | Tarde | Abierta, `DeadlineDisplayStatus.OVERDUE` | CRÍTICA |
| Comprado | Comprado | Ninguna | — |
| Sin plazo o sin estado de compra verificable | Sin evidencia | Abierta, con el motivo del dato que falta | MEDIA |

La igualdad con la ventana es «A tiempo», no «Justo». El día del límite (0 días) sigue siendo «Justo»; «Tarde» empieza el día siguiente. Un hito cumplido con fecha real y comentario cierra su alerta y no toca las demás.

La configuración de proyecto puede cambiar porcentaje y mínimo. Las bandas contractuales por días (`DeadlineThresholds`, 30 y 7 días) siguen siendo de Fase 1, de la comprobación de fecha en obra y de Salud: no se extrapolan a todos los hitos, y un plazo largo se juzga con su propia ventana.

La severidad la cerró Dirección el 27/12 a las 21:17: «Justo» alta, «Tarde» crítica, «Sin evidencia» media con el motivo del dato que falta, y «A tiempo» y «Comprado» sin alerta.

## Marcador de pendiente

Los casos RED usan `pending_c4`, que convierte en XFAIL solo la excepción `C4Pending` que lanza el guard de API ausente. Un `AssertionError` de comportamiento, un error de fixture o un `TypeError` inesperado fallan el caso. Si un caso empieza a pasar, falla a propósito: el marcador se retira junto con la implementación de ese caso. La prueba sintética de ambas rutas está en `apps/api/tests/unit/procurement/test_c4_pending_guard_contract.py`.
