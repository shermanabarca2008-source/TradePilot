# TradePilot — Fase 5.3.1: validación operativa Paper (solo consultas)

Actualización incremental sobre Fase 5.2 (259 pruebas informadas). No activa órdenes,
no crea permisos de ejecución, no altera el capital de XTB, no crea stops ni envía
notificaciones push. El reconocimiento de una propuesta sigue siendo una revisión.

## Instalación en CachyOS

Detén Uvicorn con Ctrl+C. En otra terminal, verifica que el árbol esté limpio y que
la rama anterior y sus cambios estén disponibles:

```bash
cd ~/Proyectos/TradePilot
git status
git switch develop
git pull --ff-only origin develop
git merge --no-ff feature/paper-proposals -m "merge: integrar propuestas paper"
git push origin develop
git switch -c feature/paper-preflight
```

Si hay conflictos o cambios inesperados, detenerse y revisar. Si el archivo se
descargó en otra ubicación, ajustar la ruta. Desde la raíz:

```bash
unzip -n ~/Descargas/TradePilot_fase5_3_1_preflight.zip
```

Añade **una sola vez** al final de `backend/app/main.py`, sin borrar lo anterior:

```python
from app.paper_preflight.routes import router as preflight_router
app.include_router(preflight_router)
```

Reutiliza las claves ALPACA_PAPER_KEY_ID y ALPACA_PAPER_SECRET_KEY del .env
existente. No necesitas dependencias nuevas, otra cuenta ni otro plan para el feed
IEX si está disponible para tus credenciales. Nunca compartas las claves.

```bash
cd ~/Proyectos/TradePilot/backend
~/Proyectos/TradePilot/.venv/bin/python -m pytest -v
~/Proyectos/TradePilot/.venv/bin/python -m scripts.demo_preflight
```

Objetivo: 301 pruebas aprobadas (259 anteriores + 42 nuevas). Las 42 nuevas se
probaron con unittest en una copia reconstruida, igual que 201 pruebas de módulos
anteriores. No se comprobó el repositorio privado ni las credenciales del usuario.
El ejemplo devuelve SYNTHETIC_CHECKS_PASS y synthetic_data=true con precios
inventados. No constituye una propuesta ni consulta un proveedor.

## Consultas

Ejecuta el servidor en una terminal y déjala abierta:

```bash
~/Proyectos/TradePilot/.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

Desde otra terminal:

```bash
curl -s http://127.0.0.1:8000/paper/preflight/status | python -m json.tool
curl -s 'http://127.0.0.1:8000/paper/preflight/instrument?symbol=AAPL' | python -m json.tool
```

INSTRUMENT_CHECKS_PASS confirma solo metadatos y cotización reciente. Si el
mercado está cerrado es normal recibir BLOCKED con quote_stale_or_future, o una
cotización incompleta. No equivale a validar la sesión de mercado. Ante 401/403,
revisar acceso al feed IEX con las claves Paper; no contratar un plan ni cambiar
a SIP automáticamente. La cuota propia es 2 operaciones por minuto y 24 por día
(UTC), compartida entre instrument, reconcile y check. Se reserva antes de
consultar. Una operación de validación puede usar hasta 7 GET de Alpaca y las
consultas existentes a otros proveedores. No es un contador de créditos de Alpaca.
No reutiliza cotizaciones. El control de créditos previo continúa vigente.

## Comprobar una propuesta existente

Solo durante una sesión de mercado abierta, con datos vigentes, usa el flujo
existente de shadow y propuestas. No hay que fabricar candidatos ni forzar señales.

```bash
cd ~/Proyectos/TradePilot/backend
~/Proyectos/TradePilot/.venv/bin/python -m scripts.prepare_proposal
curl -s 'http://127.0.0.1:8000/paper/proposals?state=PENDING_REVIEW' | python -m json.tool
```

Si hay una propuesta reciente, revisa los detalles y reemplaza ID por el número
real de esa propuesta en estas direcciones. `acknowledge` no es autorización
de una orden. No ejecutar las consultas si no hay propuesta:

```bash
curl -s -X POST 'http://127.0.0.1:8000/paper/proposals/ID/review?action=acknowledge' | python -m json.tool
curl -s -X POST 'http://127.0.0.1:8000/paper/preflight/check?proposal_id=ID' | python -m json.tool
curl -s 'http://127.0.0.1:8000/paper/preflight/reconcile?proposal_id=ID' | python -m json.tool
```

Espera hasta el siguiente minuto si la cuota devuelve 429. El diagnóstico
CHECKS_PASS_REVIEW_ONLY no es una orden ni garantiza que una futura orden será
válida. BLOCKED es un resultado esperado cuando las condiciones no se cumplen.
La propuesta puede expirar en 5 minutos desde la observación; la deduplicación
de la fase anterior impide otra propuesta sobre la misma vela. No desactives la
protección para obtener una respuesta positiva. La simulación aislada basta
para verificar el camino feliz sin condiciones reales favorables.

## Criterios provisionales

- Solo acciones y ETF del catálogo elegible, USD, posición larga; sin margen.
- Nueva lectura de cuenta, posiciones, órdenes abiertas y reloj; riesgo y
  estrategia recalculados contra la misma vela diaria cerrada.
- Cotización reciente IEX: bid/ask positivos, spread máximo 0.50%, antigüedad
  máxima 30 segundos, deriva de precio de entrada máxima 5% respecto del cierre
  histórico. No usar el feed como representación de todo el mercado.
- Bloquear si faltan menos de 60 segundos para cierre, datos incoherentes,
  propuesta expirada/superada, pausa activa, orden encontrada o señal distinta.
- Usar el menor presupuesto aplicable de los límites históricos y nuevos,
  efectivo, poder de compra, exposición y riesgo. Cantidades con Decimal,
  reserva hipotética de 10 puntos básicos de deslizamiento y 5 de costes por lado,
  límite de volumen visible y verificación de si admite fracciones.
- Referencia estable de conciliación (hash del símbolo y vela) para consultar
  órdenes. Un 404 indica solo que no se encontró en esa consulta; no prueba
  ausencia definitiva. No se reserva una orden ni se escribe un registro de
  envío. Una eventual fase de ejecución requerirá su propio registro durable.
- Salidas: estimación basada en posición larga observada y bid; cantidad
  disponible real para vender sin confirmar. No es una orden de liquidación.
- Vigencia diagnóstica hasta el primero de: vencimiento de propuesta, 30 s
  de cotización/snapshot, margen de cierre. Las fuentes no son transaccionales.

Estos umbrales son decisiones iniciales de ingeniería, no parámetros calibrados.
La pérdida calculada al stop hipotético no es un límite garantizado. El simulador
no cubre por completo gaps, profundidad, deslizamiento ni costes reales. No
se activa ejecución real ni simulada en esta fase. Solo una comprobación.
La siguiente fase propuesta, 5.3.2, requerirá autorización independiente, controles
de idempotencia persistente, reconciliación, revalidación y un mecanismo Paper
de envío controlado. Las rutas de escritura se deben proteger antes de exponerlas
fuera de localhost.

Documentación de Alpaca:
- https://docs.alpaca.markets/us/reference/stocklatestquotesingle-1
- https://docs.alpaca.markets/us/reference/get-v2-assets-symbol_or_asset_id
- https://docs.alpaca.markets/us/reference/getorderbyclientorderid

## Guardar los cambios

```bash
cd ~/Proyectos/TradePilot
git status
git add backend/app/paper_preflight backend/tests/test_paper_preflight.py backend/scripts/demo_preflight.py backend/app/main.py LEEME_FASE5_3_1.md
git commit -m "feat(paper): validar prepropuestas con cotizaciones y reconciliacion"
git push -u origin feature/paper-preflight
```

No subir credenciales, almacenamiento SQLite ni logs.
