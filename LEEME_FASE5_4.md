# TradePilot — Fase 5.4: seguimiento y conciliación avanzada Paper

Puede instalarse y probarse fuera del horario de mercado. La primera orden
en tu cuenta Alpaca Paper sigue pendiente y no es requisito para instalar
esta fase. Las pruebas de bróker son sintéticas, no demuestran rentabilidad.

## Instalación

Detener Uvicorn y los monitores con Ctrl+C. Si falta comprobar las 352
pruebas de la fase 5.3.2, hacerlo primero. Si faltan commit y push de esa fase:

```bash
cd ~/Proyectos/TradePilot
git status
git add backend/app/paper_submission backend/scripts/paper_order.py backend/scripts/demo_paper_order.py backend/tests/test_paper_submission.py LEEME_FASE5_3_2.md
git commit -m "feat(paper): envio manual con reserva persistente y reconciliacion"
git push -u origin feature/paper-submission
```

Si ya está limpio y publicado, no repetir commit. Luego:

```bash
cd ~/Proyectos/TradePilot
git switch develop
git pull --ff-only origin develop
git merge --no-ff feature/paper-submission -m "merge: integrar envio controlado paper"
git push origin develop
git switch -c feature/paper-tracking
unzip -n ~/Descargas/TradePilot_fase5_4_tracking.zip
```

Si hay conflictos detenerse; no sobrescribir trabajo local. Ajustar la ruta
del ZIP si estás usando otro directorio de descargas.

Añadir una sola vez al final de backend/app/main.py, preservando lo anterior:

```python
from app.paper_tracking.routes import router as tracking_router
app.include_router(tracking_router)
```

No hay dependencias nuevas ni cambios en .env. Se reutiliza la cuenta Paper.
La escritura al bróker sigue desactivada por defecto. Este nuevo módulo no
implementa ninguna llamada de envío, cancelación ni reemplazo.

## Pruebas

```bash
cd ~/Proyectos/TradePilot/backend
~/Proyectos/TradePilot/.venv/bin/python -m pytest -v
~/Proyectos/TradePilot/.venv/bin/python -m scripts.demo_paper_tracking
~/Proyectos/TradePilot/.venv/bin/python -m scripts.track_paper_orders
```

Total esperado: 398 pruebas (352 + 46). Se probaron 46 nuevas y 294 anteriores
en una copia reconstruida con unittest. No se ejecutó pytest completo del
repositorio privado ni ninguna operación con las claves del usuario.

El demo usa SQLite temporal y bróker falso. Debe mostrar:
synthetic_data=true, network_used=false, actual_orders_sent=0;
not_found_preserved_block=true, partial_execution.lifecycle=PARTIAL_OPEN,
partial_execution.progress_pct=33.38, duplicate_snapshot_status=UNCHANGED,
final_execution.lifecycle=COMPLETE, final_execution.progress_pct=100.00,
final_order_block=false, after_terminal=NO_PENDING_SUBMISSIONS.
Los precios y cantidades son ficticios. No modifica el diario de la cuenta.

El monitor directo, sin Uvicorn, devuelve NO_PENDING_SUBMISSIONS si aún no
hay órdenes registradas por TradePilot. Esto es correcto. No consume cuota
ni consulta Alpaca en ese caso.

## API local

```bash
~/Proyectos/TradePilot/.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

En otra terminal:

```bash
curl -s "http://127.0.0.1:8000/paper/tracking/status" | python -m json.tool
curl -s "http://127.0.0.1:8000/paper/tracking/orders" | python -m json.tool
curl -s -X POST "http://127.0.0.1:8000/paper/tracking/sync" | python -m json.tool
```

POST /sync significa lectura explícita de Alpaca y actualización del diario
local; NO envía órdenes. Si no hay una reserva pendiente, devuelve
NO_PENDING_SUBMISSIONS y network_used=false. El status y la lista son locales.

Cuando tengas una orden Paper registrada:
- GET /paper/tracking/orders/{submission_id}: detalle, última observación y métricas.
- GET /paper/tracking/orders/{submission_id}/events?limit=30: historial paginado.
- POST /paper/tracking/sync?submission_id=ID: conciliación individual.
- GET /paper/tracking/orders?unresolved_only=true: reservas no terminales.
Reemplazar ID por el submission.id real del diario de envíos (no el de
propuesta). No crear IDs o datos ficticios en la base real.

## Monitoreo de sesión acotado

Desde backend puedes ejecutar sin Uvicorn:

```bash
~/Proyectos/TradePilot/.venv/bin/python -m scripts.track_paper_orders --cycles 3 --interval 60
```

Elige la reserva pendiente más antigua, o añade --submission-id ID si tienes
una orden concreta. Cada ciclo realiza máximo dos GET (cuenta y orden)
y una reserva de cuota local compartida con preflight (2 operaciones/minuto,
24/día UTC). Se detiene si no hay pendientes, hay un estado terminal, un
error de consulta, conflicto o 404. Máximo seis ciclos, intervalo 60 a 300 s.
No hay servicio de fondo ni scheduler automático. Puedes detener con Ctrl+C.
No ejecutar varios monitores simultáneamente.

## Qué hace el seguimiento

- Usa exclusivamente las rutas GET de Alpaca Paper y el client_order_id existente,
  con huella de la cuenta, sin guardar credenciales ni número de cuenta.
- Compara identidad, clase de activo, lado, tipo, cantidad, vigencia, precio,
  marcas temporales y cantidades acumuladas. No interpreta ausencia como cero.
- La información verificada actualiza paper_submissions y registra el evento
  en paper_tracking_events dentro de una misma transacción SQLite.
  Las fases anteriores conservan su esquema y sus datos.
- Una ejecución parcial (partially_filled) mantiene el bloqueo, y el total
  ejecutado (filled), la cancelación (canceled), expiración (expired) o rechazo
  (rejected) coherentes liberan la barrera global de envíos. Nunca se reutiliza
  la misma reserva/propuesta. Un terminal puede tener ejecución parcial real.
- Ante 404, desconexión, estado desconocido, cuenta distinta, discrepancia de
  identidad o regresión de datos se conserva el último estado válido y el
  bloqueo. No se repite la orden, ni se trata una orden sustituida como terminal.
  Un reemplazo, o una corrección de promedio sin aumento de cantidad requiere
  revisión manual. No se concilian posibles reemplazos automáticamente.
- Las órdenes terminales conservadas se omiten en nuevas sincronizaciones.
  No se reabren ni se revocan terminales ya registrados en fases anteriores.
- Las métricas describen la última observación de cada orden local. remaining_qty
  significa cantidad no ejecutada (no implica que siga pendiente en bolsa).
  orders_with_partial_execution cuenta las órdenes cuya última observación
  tiene cantidad parcial, incluyendo terminal cancelado con llenado parcial.
  El historial conserva observaciones anteriores aunque termine llena.
- Los importes brutos de compra/venta son cantidad acumulada por precio medio,
  no P&L, no retorno y no cartera completa. No se calculan comisiones ni lotes
  de ejecución individuales, ni se infiere la rentabilidad real. Fase 5.5.
- No hay notificaciones push ni stop loss automático. Consultar órdenes funciona
  independientemente del horario, si Alpaca responde. El envío original
  continúa sujeto a los controles de mercado y autorización.

Los umbrales temporales (tolerancia a creación previa máxima 60 s y futuro
máximo 5 s, comparación de acumulados con tolerancia de centavo) son decisiones
de ingeniería conservadoras, no verificadas con órdenes reales. Los estados
no reconocidos o datos no coherentes requieren revisión, no reintento de envío.
Esta etapa tampoco implementa desbloqueo manual de casos inciertos sin
evidencia. No borrar las bases SQLite para desbloquear: se perdería la
protección de idempotencia. Mantener el backend solo en localhost.

Documentación consultada:
- https://docs.alpaca.markets/us/docs/orders-at-alpaca
- https://docs.alpaca.markets/us/reference/getorderbyclientorderid

## Guardar

```bash
cd ~/Proyectos/TradePilot
git status
git add backend/app/paper_tracking backend/app/main.py backend/scripts/demo_paper_tracking.py backend/scripts/track_paper_orders.py backend/tests/test_paper_tracking.py LEEME_FASE5_4.md
git commit -m "feat(paper): seguimiento persistente y conciliacion avanzada de ordenes"
git push -u origin feature/paper-tracking
```

No agregar .env, archivos SQLite, logs ni credenciales.
