# Piloto T6: escalado de plazos contractuales

**Lo ejecuta G2.** Solo en un entorno de pruebas aislado, con una base de datos y un espacio de almacenamiento desechables, una organización de prueba y datos sintéticos. Nunca en producción, en una base compartida con proyectos reales ni con un contrato real. No cambies el reloj del sistema ni habilites el ajuste de fecha en los servicios de larga duración. Si no puedes confirmar qué base usa la API y cuál usará el comando, detente.

## 1. Preparar un proyecto aislado

1. Comprueba los commits desplegados: el backend debe incluir #1437 y la interfaz debe incluir #1438 (T5), conectada al API real del entorno, sin mocks del API de plazos. Pide la ventana de prueba habitual. Si preparar el documento requiere consumo de IA, obtén autorización para esa preparación antes de subirlo; este guion no autoriza gasto ni cambios de configuración de IA.
2. Entra en la organización de prueba y abre **Proyectos → Crear proyecto**. Usa un nombre único, como `Piloto T6 - Escalado`, un código de prueba único y un cliente ficticio. Tras crear el proyecto, copia el UUID que aparece en `/projects/<UUID>/documents`. No reutilices un proyecto ni subas un cronograma para este caso: así no se mezcla el estado por fecha con una propuesta del cronograma.
3. Usa como día 0 la **fecha UTC del servidor** (`date -u +%F`) y conserva esa fecha durante toda la prueba. Empieza la prueba y verifica que el primer paso termina el mismo día UTC. El contrato sintético debe tener una sola fecha contractual, exactamente día 0 + 31 días. Por ejemplo, genera este PDF de texto con ReportLab en el entorno Python del API:

   ```bash
   export T6_DAY_ZERO="$(date -u +%F)"
   export T6_FIXTURE_DIR="$(mktemp -d)"
   python - <<'PY'
   import os
   from datetime import date, timedelta
   from pathlib import Path
   from reportlab.pdfgen import canvas

   due = date.fromisoformat(os.environ["T6_DAY_ZERO"]) + timedelta(days=31)
   path = Path(os.environ["T6_FIXTURE_DIR"]) / "contrato-piloto-t6.pdf"
   pdf = canvas.Canvas(str(path))
   pdf.drawString(72, 760, "Contrato ficticio T6 - solo para pruebas")
   pdf.drawString(72, 720, "1. Finalización contractual")
   pdf.drawString(72, 700, f"Fecha de finalización: {due:%d/%m/%Y}.")
   pdf.save()
   print(path, f"fecha contractual: {due}")
   PY
   ```

4. Sube el PDF como **Contrato**, completa la revisión y aprueba la versión mediante el flujo habitual. En **Hitos y plazos** (`/projects/<UUID>/schedule/milestones`), localiza la cita y la fecha contractual. Comprueba que hay un único plazo para ese PDF, sin un estado manual. Si la versión no está aprobada, no hay plazo visible, la fecha no coincide o el navegador usa datos de demostración, detente. No insertes ni corrijas plazos a mano para hacer pasar la prueba.

## 2. Lanzar un paso y comprobarlo antes de avanzar

Abre una consola del **backend de pruebas** con la misma configuración efectiva de base de datos que el API de ese entorno. Trabaja desde `apps/api` (o `/app` en el contenedor). Conserva el valor de `T6_DAY_ZERO` calculado en la preparación; si usas otra consola, vuelve a asignar ese valor, no lo recalcules. Introduce el UUID comprobado del mismo proyecto:

```bash
read -r -p 'UUID del proyecto aislado: ' T6_PROJECT_ID
export T6_PROJECT_ID
```

Ejecuta este bloque una vez por fila de la tabla, cambiando `T6_STEP=0` por `20`, `27`, `31` y `32`, en ese orden. El comando llama a la tarea en primer plano, sin encolarla, y activa `C2PRO_ALLOW_AS_OF_OVERRIDE=1` solo para ese proceso. Sin esa variable no se acepta un `as_of` explícito. No omitas `project_id`: la tarea sin ese filtro reevalúa todos los proyectos activos.

```bash
C2PRO_ALLOW_AS_OF_OVERRIDE=1 T6_STEP=0 python - <<'PY'
import os
from datetime import UTC, date, datetime, timedelta
from uuid import UUID

from src.config import settings
from src.core.tasks.deadline_alerts import reevaluate_deadlines

if settings.is_production:
    raise SystemExit("T6 está prohibido con la configuración de producción")
project_id = str(UUID(os.environ["T6_PROJECT_ID"]))
day_zero = date.fromisoformat(os.environ["T6_DAY_ZERO"])
if datetime.now(UTC).date() != day_zero:
    raise SystemExit("Ha cambiado el día UTC: empieza de nuevo con un proyecto nuevo")
step = int(os.environ["T6_STEP"])
if step not in {0, 20, 27, 31, 32}:
    raise SystemExit("Paso T6 no válido")
as_of = (day_zero + timedelta(days=step)).isoformat()
result = reevaluate_deadlines(as_of=as_of, project_id=project_id)
if result != {"projects": 1, "deadlines": 1, "as_of": as_of}:
    raise SystemExit(f"Detén el piloto: resultado inesperado {result}")
print(result)
PY
```

Espera el resultado antes de recargar **Hitos y plazos**. En cada paso debe ser la misma tarjeta, con la misma fecha contractual y la misma cita. Si algo no coincide, registra el primer paso que falla y no avances. El contador de días lo devuelve el API: no se simula con el reloj del navegador.

| `T6_STEP` | Quedan | Gravedad en la tarjeta | Qué debe verse |
| --- | ---: | --- | --- |
| `0` | 31 días | baja (`low`) | «Quedan 31 días»; «Sin validar». |
| `20` | 11 días | media (`medium`) | «Quedan 11 días»; «Sin validar». |
| `27` | 4 días | alta (`high`) | «Quedan 4 días»; «Sin validar». |
| `31` | 0 días | crítica (`critical`) | «Vence hoy»; todavía no debe decir «Vencido sin confirmar». |
| `32` | −1 día | crítica (`critical`) | «Venció hace 1 día» y «Vencido sin confirmar» (`vencido_sin_confirmar`). |

Si hay una discrepancia, contrasta el GET `/api/v1/projects/<UUID>/deadlines` del navegador autenticado: revisa `id`, `due_date`, `as_of`, `days_remaining`, `severity` y `display_status`. No guardes tokens ni cabeceras. El vencimiento no se oculta si el estado manual es «En plazo» o «En riesgo». Como comprobación final, después de registrar el paso `32`, marca ese mismo plazo «Cumplido» con un comentario sintético: debe verse «Cumplido» y dejar de mostrarse «Vencido sin confirmar».

## 3. Cerrar el piloto

Registra el entorno, los commits de API e interfaz, el UUID del proyecto de prueba, la fecha base y, por paso, el `as_of`, los días, la gravedad y el texto observado. Cuando se pueda, añade una captura recortada de la tarjeta. Guarda la evidencia fuera del repositorio, sin credenciales ni contenido ajeno al caso. Anota por separado el resultado del piloto de G2 y las pruebas automáticas.

El reloj de evaluación persistido solo avanza; desactivar la variable **no** devuelve el proyecto al día 0. Para repetir, crea un proyecto nuevo. Al acabar, descarta los recursos aislados por el procedimiento del entorno y comprueba que `C2PRO_ALLOW_AS_OF_OVERRIDE` no haya quedado activada en la configuración de ningún servicio.
