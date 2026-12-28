# TradePilot — Fase 5.5: evaluación del rendimiento Paper

Esta fase es de lectura. No envía órdenes, no modifica la política de riesgo,
no activa automatización ni necesita una propuesta abierta. Puede instalarse
fuera del horario de mercado. La primera orden Paper controlada sigue pendiente.

## Completar la fase anterior

Detener Uvicorn y cualquier monitor con Ctrl+C. Si todavía no se ejecutaron
las 398 pruebas esperadas de la fase 5.4, comprobar primero:

```bash
cd ~/Proyectos/TradePilot/backend
~/Proyectos/TradePilot/.venv/bin/python -m pytest -v
```

Si hay cambios de la fase 5.4 sin publicar, y estás en feature/paper-tracking:

```bash
cd ~/Proyectos/TradePilot
git status
git add backend/app/paper_tracking backend/app/main.py backend/scripts/demo_paper_tracking.py backend/scripts/track_paper_orders.py backend/tests/test_paper_tracking.py LEEME_FASE5_4.md
git commit -m "feat(paper): seguimiento persistente y conciliacion avanzada de ordenes"
git push -u origin feature/paper-tracking
```

Si ya está limpio y publicado, no repetir ese commit. Si alguna ruta o rama
es distinta, confirmar su nombre con git status y git branch -a antes de seguir.

## Instalar fase 5.5

```bash
cd ~/Proyectos/TradePilot
git switch develop
git pull --ff-only origin develop
git merge --no-ff feature/paper-tracking -m "merge: integrar seguimiento paper"
git push origin develop
git switch -c feature/paper-performance
unzip -n ~/Descargas/TradePilot_fase5_5_performance.zip
```

Si hay conflictos, detenerse. No sobrescribir archivos ni borrar la base de
datos existente. Ajustar ubicación del ZIP si no está en Descargas.

Añadir UNA sola vez al final de backend/app/main.py:

```python
from app.paper_performance.routes import router as performance_router
app.include_router(performance_router)
```

No se necesitan dependencias, cuentas ni claves nuevas. Se reutiliza el .env.
Conservar TRADEPILOT_PAPER_SUBMISSION_ENABLED=false para esta fase.

## Pruebas

```bash
cd ~/Proyectos/TradePilot/backend
~/Proyectos/TradePilot/.venv/bin/python -m pytest -v
~/Proyectos/TradePilot/.venv/bin/python -m scripts.demo_paper_performance
```

Total esperado: 444 pruebas (398 + 46). En la copia reconstruida se ejecutaron
386 pruebas con unittest (46 nuevas y 340 de fases 4.1–5.4); todas pasaron.
Se comprobó que OpenAPI contiene los cuatro endpoints con el nuevo router.
No se ejecutó el pytest completo del repositorio privado ni se accedió a
la cuenta del usuario.

El demo es totalmente ficticio: synthetic_demo_only=true,
real_network_used=false, real_database_used=false. Empareja cantidades de
dos compras y una venta por FIFO: coste 61 USD, importe de venta 72 USD,
resultado bruto ilustrativo 11 USD, retorno sobre coste emparejado 18.0328%.
No es rentabilidad de la cuenta ni de la estrategia; el demo usa SQLite
temporal y un bróker falso. El ejemplo de cartera tiene un flujo de 10 USD,
por lo que 5% de variación bruta del equity no puede llamarse rendimiento
ajustado por flujos.

## FastAPI

```bash
~/Proyectos/TradePilot/.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

Desde otra terminal:

```bash
curl -s "http://127.0.0.1:8000/paper/performance/status" | python -m json.tool
curl -s -X POST "http://127.0.0.1:8000/paper/performance/refresh" | python -m json.tool
curl -s "http://127.0.0.1:8000/paper/performance/status" | python -m json.tool
curl -s "http://127.0.0.1:8000/paper/performance/history" | python -m json.tool
curl -s "http://127.0.0.1:8000/paper/performance/trades" | python -m json.tool
```

Las cuatro rutas funcionan localmente. Solo POST /refresh realiza red:
GET fijo a https://paper-api.alpaca.markets/v2/account y GET fijo a
https://paper-api.alpaca.markets/v2/account/portfolio/history con period=1M,
timeframe=1D, cashflow_types=ALL. No realiza POST a Alpaca. Presupuesto local
compartido con preflight, seguimiento y envío controlado: 2 operaciones por
minuto y 24 por día UTC; cada refresh intenta hasta dos GET. El resto de
rutas no consume créditos de proveedores. No hay automatización ni nuevo
servidor. Consultar: https://docs.alpaca.markets/reference/getaccountportfoliohistory

Antes del primer refresh, account_report y portfolio_history serán null
y /history devolverá NO_SNAPSHOT. Si la cuenta no tiene ventas emparejadas,
matched_gross_pnl_usd y complete_local_gross_pnl_estimate_usd serán null.
Es correcto. Si refresh devuelve SNAPSHOT_SAVED, consultar las tres rutas
GET. Si devuelve BLOCKED, compartir reason (sin claves). No borrar SQLite,
forzar el reloj, desactivar seguridad ni activar órdenes para intentar
obtener un resultado. Un error HTTP 429 significa esperar la cuota local.

## Significado de los datos

- local_fifo: usa exclusivamente promedios de ejecuciones terminales del
  diario paper_submissions. Las reservas son serializadas; el orden FIFO
  equivale al orden de reserva dentro de esta versión del sistema. Una orden
  cancelada con ejecución parcial computa solo su cantidad ejecutada; una
  orden aún no terminal no se usa. No se presume coste cero para inventario
  comprado fuera de TradePilot. Los huecos o inconsistencias bloquean el
  uso de órdenes posteriores; las ventas parcialmente emparejadas no se
  cuentan para la tasa de aciertos ni como ventas plenamente conciliadas.
- matched_gross_pnl_usd: importe bruto estimado de ventas emparejadas menos
  coste bruto estimado, solo la parte identificada. null si no hay ventas.
- complete_local_gross_pnl_estimate_usd: cifra solo cuando no se detectan
  limitaciones internas del emparejamiento; no representa el P&L neto real.
- account_report: último efectivo/equity/poder de compra de Alpaca, USD,
  comparación descriptiva con referencia inicial $300 y cierre anterior.
  No asume que la referencia coincida con una aportación verificada.
- portfolio_history: última ventana diaria solicitada de un mes. Conserva
  huecos y los flujos que el proveedor informe. Las cifras provider_profit_loss
  son las que entrega Alpaca; las ratios se convierten a porcentaje. El
  drawdown y la variación bruta se calculan únicamente en puntos de equity
  disponibles, desde el primer punto positivo; no están ajustados por flujos,
  no son retornos validados y pueden omitir caídas intradía.
- No se reconcilian comisiones, transferencias, impuestos, fills individuales,
  splits, dividendos, órdenes externas o bases fiscales. El resultado neto
  y el rendimiento ajustado por aportes quedan null. Las lecturas de cuenta e
  historial son sucesivas, no un snapshot atómico del bróker.
- Guarda snapshots en la tabla paper_performance_snapshots de la misma
  SQLite. No guarda credenciales ni expone la huella de cuenta; no mezcla
  cuentas. Las consultas locales conservan el último informe bueno; la marca
  snapshot_stale se activa a los 15 minutos. El informe de cartera no vale
  como autorización de ninguna operación.
- Se usa la BD de las fases previas, no se elimina ni modifica su historial.
  No subir datos SQLite a GitHub. Mantener el servidor local (127.0.0.1);
  no hay autenticación multiusuario en esta etapa.

## Publicar

Después de verificar pruebas, demo y endpoints:

```bash
cd ~/Proyectos/TradePilot
git status
git add backend/app/paper_performance backend/app/main.py backend/scripts/demo_paper_performance.py backend/tests/test_paper_performance.py LEEME_FASE5_5.md
git diff --cached --stat
git commit -m "feat(paper): agregar evaluacion descriptiva del rendimiento"
git push -u origin feature/paper-performance
```

La cuenta virtual no demuestra rentabilidad real; preservar controles,
notificación y pruebas antes de cualquier automatización.
