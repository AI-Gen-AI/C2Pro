<!-- Plantilla de PR de C2Pro. Rellena los apartados; no borres los encabezados. -->

## Qué cambia

<!-- Una o dos frases, en español y sin jerga interna. -->

## Qué ve el usuario y dónde

<!-- Obligatorio. Marca UNA de las dos casillas y complétala. Si no marcas ninguna, la PR no está lista para revisión. -->

- [ ] **Pantalla:** página y acción concreta.
  - Página: 
  - Acción: 
- [ ] **Pieza interna:** la conecta la PR #<!-- número de la PR que la usará -->.

## Cómo comprobarlo

1. 
2. 

## Alcance

- Actividad o tarea: 
- ¿Toca permisos, privacidad, autenticación o migraciones destructivas? Sí / No. Si es Sí, pasa por G5.
- ¿Cambia el contrato de la API? Sí / No. Si es Sí, `make openapi` y el cliente de Orval regenerado, nunca a mano.

## Pruebas

- [ ] Pruebas añadidas o actualizadas (Vitest para la web, pytest con PostgreSQL para el backend).
- [ ] `data-testid` existentes sin cambios.
- [ ] CI en verde: Actions, Codecov ≥ 80 % y SonarCloud.

## Capturas (si cambia la interfaz)

<!-- Escritorio y móvil. -->
