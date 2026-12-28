# TradePilot — Fase 5.1: monitoreo en modo sombra

Siguiente paso después de fase 4.4 (192 pruebas confirmadas).
El objetivo es registrar prospectivamente las evaluaciones del sistema antes de
conectar cualquier ejecución, incluso Paper Trading. No se recibieron aquí los
resultados numéricos de AAPL/SPY; no se ha validado rentabilidad ni elegido una
estrategia ganadora. No se cambia Alpaca, XTB, Flutter, APIs, dependencias ni claves.

## Instalar

Con feature/backtesting guardada y el árbol de trabajo limpio:

```bash
cd ~/Proyectos/TradePilot
git switch develop
git pull --ff-only origin develop
git merge --no-ff feature/backtesting -m "merge: integrar backtesting"
git push origin develop
git switch -c feature/shadow-monitor
unzip -n ~/Descargas/TradePilot_fase5_1_shadow.zip
```

Si ya existe la rama feature/shadow-monitor, usar git switch feature/shadow-monitor.
Si falla un comando, no continuar hasta resolverlo. unzip -n no sobreescribe archivos.

En backend/app/main.py junto a los otros routers:

```python
from app.shadow.routes import router as shadow_router
```

Al final, después de crear app:

```python
app.include_router(shadow_router)
```

Conservar todas las configuraciones anteriores.

## Pruebas

```bash
cd ~/Proyectos/TradePilot/backend
~/Proyectos/TradePilot/.venv/bin/python -m pytest -v
```

Total esperado: **227 pruebas** (192 + 35 nuevas). Se verificaron las 35 nuevas,
40 de backtesting, 46 de riesgo, 29 de estrategia y 19 de indicadores (169 en
total) mediante unittest sobre una reconstrucción de módulos anteriores en
Python 3.12, con APIs simuladas. No se corrió la suite completa en ese entorno
por falta de pytest; comprobar las 227 en la computadora del usuario.

## Consultar y registrar

Iniciar Uvicorn desde backend:

```bash
~/Proyectos/TradePilot/.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

En otra terminal:

```bash
curl -s "http://127.0.0.1:8000/shadow/status" | python -m json.tool
curl -s -X POST "http://127.0.0.1:8000/shadow/evaluate?symbol=AAPL" | python -m json.tool
curl -s "http://127.0.0.1:8000/shadow/events?limit=10" | python -m json.tool
```

POST significa "crear un registro local de evaluación", no enviar una orden a
Alpaca. Cualquier decisión, incluso BLOCKED por market_closed, es un resultado
válido. Si se repite inmediatamente el mismo símbolo en el mismo estado de
pausa, debe obtenerse el mismo id de evento, reused_historical_observation=true,
evaluated_now=false; no se vuelve a consultar ningún proveedor. No reutilizar
esa observación como autorización para una orden.

Reiniciar Uvicorn y comprobar que GET /shadow/events conserva los registros.

### Selección dinámica

El endpoint sin símbolo selecciona el primer stock o ETF vigente dentro de los
15 candidatos del scanner existente; omite Forex y cripto. No ejecuta el escáner
por sí mismo. Si no hay candidatos, HTTP 409 sin consultas externas.
Después de reiniciar Uvicorn, el scanner en memoria debe alimentarse otra vez:

```bash
curl -s -X POST "http://127.0.0.1:8000/market/scanner/scan?batch_size=3" | python -m json.tool
curl -s "http://127.0.0.1:8000/market/scanner/selected" | python -m json.tool
curl -s -X POST "http://127.0.0.1:8000/shadow/evaluate" | python -m json.tool
```

Si apenas se hizo otra evaluación sobre otro símbolo, esperar al menos 60 segundos.
Si devuelve 429, no repetir continuamente; revisar status. El scanner conserva
su cuota propia. La evaluación usa la previsualización de riesgo existente,
que reutiliza los clientes y cachés anteriores cuando son necesarios.

## Monitor desde terminal

Con Uvicorn en ejecución, desde backend:

```bash
~/Proyectos/TradePilot/.venv/bin/python scripts/monitor_shadow.py --symbol AAPL
```

Por defecto realiza un solo intento. Para realizar tres evaluaciones, con una
pausa de 15 minutos entre ellas:

```bash
~/Proyectos/TradePilot/.venv/bin/python scripts/monitor_shadow.py --symbol AAPL --cycles 3 --interval-minutes 15
```

Omitir --symbol para elegir el candidato vigente del scanner en cada ciclo.
No actualiza automáticamente el scanner. Se necesitan candidatos si no se
especifica símbolo. El monitor tarda el tiempo de cada evaluación más el intervalo
entre ciclos, y puede interrumpirse con Ctrl+C. No instala servicios ni
programa tareas ocultas. Límite de argumentos: 1–24 ciclos, 15–60 minutos.
La terminal y backend deben permanecer activos. Si la computadora se apaga,
duerme o se corta la conexión, no se garantiza continuidad.

Usa únicamente POST al backend local fijo 127.0.0.1:8000, sin redirecciones ni
proxy, y detiene el ciclo ante fallo de conexión, error HTTP, reserva fallida,
proveedor indisponible registrado o pausa activa. No reintenta de inmediato.
Una observación BLOCKED por mercado cerrado puede registrarse normalmente.
No es monitoreo tick-by-tick: reglas actuales operan con velas diarias cerradas,
y las consultas a noticias pueden estar retrasadas o resultar insuficientes.

## Diario y límites de uso

Archivo backend/data/shadow_evaluations.sqlite3, creado al consultar la primera
vez. El .gitignore existente ignora *.sqlite3; no subir datos de la cuenta ni
.env al repositorio. El archivo conserva las observaciones entre reinicios;
no hay limpieza automática y el usuario debe gestionar respaldos locales.
No guarda claves, ID de cuenta, respuesta cruda del proveedor, cantidad
ejecutable, órdenes ni posiciones completas. Guarda fecha UTC, símbolo,
categoría, selección, decisión, motivo, hipótesis técnica disponible, fecha
de vela, versiones de reglas y política, estimaciones monetarias acotadas y
códigos HTTP de proveedor si se proyectan.

- POST /shadow/evaluate crea una reserva SQLite con BEGIN IMMEDIATE antes
  de consultar la previsualización; la transacción termina antes de la red.
  Una evaluación reservada a la vez en el diario; recuperación tras 180 s si
  se interrumpe el proceso. Una evaluación excedida se marca ABANDONED y
  nunca se convierte retrospectivamente en RECORDED.
- Estados RUNNING, RECORDED (observación, no ejecución), FAILED, ABANDONED.
  Errores se registran sin mensajes crudos ni excepciones sensibles.
- Por símbolo y estado inicial de pausa, reutiliza el registro reciente
  durante 900 s desde su inicio. Una reserva RUNNING produce HTTP 409,
  no un falso resultado. Tras 15 min puede registrarse de nuevo la misma
  hipótesis diaria; eso NO significa una nueva orden.
- Entre inicios nuevos, mínimo 60 s global. Máximo 24 reservas al día UTC
  (incluidas pausadas/fallidas), persistente en reinicios. No sustituye la
  protección por créditos existente. Si el reloj local retrocede o el
  diario falla, se impide reservar y evaluar. No reintentar manualmente
  en bucle. Ventana de arrendamiento conservadora, no cancelación de I/O
  que pudiera seguir pendiente tras expirar.
- GET /shadow/status resume reservas y decisiones de hoy, límites y pausa;
  no consulta los proveedores. GET /shadow/events soporta limit 1–100,
  symbol opcional y before_id para paginación de IDs descendentes.
  Las lecturas locales pueden marcar reservas abandonadas.
- Si TRADEPILOT_RISK_PAUSED=true, una reserva permitida en modo pausa se
  registra BLOCKED sin llamar la previsualización. Si el cooldown o cuota
  impide la reserva, la pausa sigue activa. /shadow/status muestra el estado
  actual; una observación histórica no refleja necesariamente el estado actual.
  Reanudar solo evaluaciones configurando false y reiniciando Uvicorn.

## Qué significa la observación

LIMITS_PASS_SIMULATION -> ENTRY_CANDIDATE_REVIEW_ONLY.
REVIEW_EXIT -> EXIT_REVIEW_ONLY.
WAIT y BLOCKED -> NO_ACTION.
No se modifica cuenta, cartera, saldos ni órdenes de Alpaca. No hay libro
virtual que ejecute fills: backtesting y Shadow son módulos separados.
No se contabiliza rentabilidad a partir del número de candidatos. Tampoco
se considera un candidato equivalente a la validación de una estrategia.
Se conservan los flags submitted_to_broker=false, order_execution_enabled=false,
live_trading_enabled=false, backtest_validated=false, risk_validated=false,
observation_is_order_authorization=false.

El objetivo es reunir evidencia de funcionamiento real de datos, reglas,
bloqueos y costos de API. Aún faltan las métricas observadas de backtesting,
validación más amplia, cotizaciones/activos negociables, controles de ejecución
con idempotencia por señal, conciliación independiente, seguimiento de
rendimientos futuros, notificaciones configurables y autorización explícita
antes de habilitar órdenes Paper. Modo sombra es solo lectura respecto al broker.
Mantener backend en localhost hasta que haya autenticación y seguridad.

## Guardar

```bash
cd ~/Proyectos/TradePilot
git status
git check-ignore backend/data/shadow_evaluations.sqlite3
git add backend/app/shadow backend/tests/test_shadow.py backend/scripts/monitor_shadow.py backend/app/main.py LEEME_FASE5_1.md
git commit -m "feat(shadow): implementar monitor y diario de observaciones paper"
git push -u origin feature/shadow-monitor
```

No agregar .env, claves ni la base local.
