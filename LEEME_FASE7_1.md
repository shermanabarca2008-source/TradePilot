# TradePilot — Fase 7.1: monitorización programada

Requiere fase 6.4 completa. Solo se añaden archivos Python. No se cambia
app/main.py, Flutter, AndroidManifest.xml, las claves, .env ni los módulos
anteriores. No se requiere una API nueva ni una dependencia externa.

## Decisiones y alcance

- Proceso CLI Linux independiente de Uvicorn. El servidor HTTP no arranca
  el proceso automáticamente. --status consulta solo SQLite, --once
  intenta un ciclo y --run inicia un bucle explícito hasta Ctrl+C.
- Intervalo mínimo de 30 minutos entre un ciclo terminado y el siguiente.
  Máximo 12 reservas de ciclo por día UTC, incluyendo fallos, mercado
  cerrado y falta de cuota. No hay catch-up ni reintentos inmediatos.
- Rotación persistente de 3 instrumentos por ciclo entre los 30 activos
  de tipo stock/etf del catálogo. Se selecciona el mejor score histórico
  SOLO del lote admitido, no el mejor de todo el mercado. No garantiza
  revisar todas las posiciones abiertas en cada ciclo ni es intradía.
  Forex y criptomonedas quedan fuera del flujo Paper actual.
- Antes de consultar proveedores se verifica el estado de pausa,
  que el envío Paper esté deshabilitado y las cuotas locales previas.
  El proceso consulta el reloj Paper de Alpaca (GET) y requiere una
  sesión regular abierta y reloj reciente. Si está cerrada, no consulta
  historiales ni noticias; espera hasta el próximo horario informado
  por el bróker, sin saltarse el intervalo mínimo.
- Se usa el mismo historial de 200 velas diarias que strategy(), con
  caché por proceso y la cuota SQLite compartida. Presupuesto nominal:
  hasta 4 créditos locales de Twelve Data (3 historiales + eventual
  consulta del seleccionado), 1 de MarketNewsAPI y 5 GET de Alpaca por
  ciclo abierto. Hasta 48/12/60 respectivamente en 12 ciclos.
  Son estimaciones del flujo implementado, no cuotas comerciales
  garantizadas; errores, caché y otros procesos afectan el consumo.
  Guardias existentes siguen siendo el límite global del proyecto.
- Reutiliza shadow.evaluate para el símbolo elegido; el diario anterior
  lo marca como selección manual al recibir un símbolo explícito, y
  el nuevo diario registra el lote/score/selección programados.
  Solo una evaluación nueva direccional podrá crear una propuesta
  PENDING_REVIEW, con deduplicación previa por símbolo y vela. La
  revisión dura lo establecido previamente (300 segundos).
  Jamás se autoriza, modifica ni envía una orden. El modo automático
  de preferencias de fase 6.3 no cambia esta restricción.
- La pausa persistente bloquea nuevas etapas de consulta/evaluación/propuesta.
  No garantiza cancelar solicitudes ya iniciadas ni una carrera entre
  procesos. Si --run está abierto y se retira la pausa desde Android,
  podrá continuar la monitorización al llegar la próxima hora elegible.
  Si el envío Paper está habilitado en entorno, el trabajador se detiene;
  mantener TRADEPILOT_PAPER_SUBMISSION_ENABLED=false. La variable de
  entorno se lee al arrancar, no se recarga .env continuamente.
- Flock evita dos planificadores al mismo tiempo en la misma instalación.
  SQLite agenda reserva el ciclo antes de contactar proveedores.
  Si se interrumpe, el siguiente trabajador marca el ciclo INTERRUPTED
  y difiere la siguiente ejecución. No repetir llamadas de un ciclo
  incierto. No borrar ni reemplazar el archivo de bloqueo, diario o cuotas.
  El bloqueo protege los planificadores de esta instalación, no otros
  scripts manuales o instalaciones. Detener monitores viejos.
- No hay servidor permanente, push remoto ni servicio al arrancar.
  El PC debe permanecer encendido y el proceso activo. La app de fase
  6.4 sigue consultando la bandeja local por USB/foreground; si está
  desconectada o en segundo plano, no se garantiza aviso oportuno.
- El estado se puede consultar por CLI sin credenciales adicionales
  o mediante GET autenticado /mobile/v1/monitor/status del gateway
  nuevo. No se añade una pantalla Flutter en esta fase. El estado
  RUNNING del último ciclo por sí solo no prueba que el proceso viva.

## 1. Rama

Antes de integrar, parar Uvicorn, Flutter, monitores antiguos y CLI de envío.
Mantener activa la pausa desde Android y confirmar en .env
TRADEPILOT_PAPER_SUBMISSION_ENABLED=false.

```bash
cd ~/Proyectos/TradePilot
git status
git switch develop
git pull --ff-only origin develop
git merge --no-ff feature/mobile-reviews -m "merge: integrar revision movil Paper"
git push origin develop
git switch -c feature/scheduled-monitor
```

Comprobar que la terminal esté exactamente en la raíz ANTES de descomprimir:

```bash
cd ~/Proyectos/TradePilot
pwd
unzip -n ~/Descargas/TradePilot_fase7_1_monitor.zip
ls backend/app/scheduled_monitor
```

Si hay conflictos o una ubicación de descarga diferente, detenerse/ajustar
la ruta. No descomprimir dentro de backend.

## 2. Pruebas y demostración

```bash
cd ~/Proyectos/TradePilot/backend
~/Proyectos/TradePilot/.venv/bin/python -m pytest -v
~/Proyectos/TradePilot/.venv/bin/python -m scripts.demo_scheduled_monitor
```

Esperadas 594 pruebas pytest: 551 anteriores + 43 nuevas. En este entorno
pasaron las 43 nuevas y las 493 unittest anteriores disponibles (536).
Pytest no está instalado aquí; cuatro módulos previos requieren Pytest.
La demo usa SQLite temporal, reloj fijo y adaptadores falsos. Comprueba
pausa sin consultas, selección y propuesta ficticia, reinicio sin ciclo
duplicado y mercado cerrado. Esperados:
- synthetic_demo=true, provider_network_used=false, actual_orders_sent=0
- calls_while_paused=0
- paused.status=PAUSED
- first.status=PROPOSAL_CREATED
- restart.status=NOT_DUE
- closed.status=MARKET_CLOSED

No se toca el diario real en la demo, ni requiere mercado abierto.

## 3. Estado y prueba local con pausa activa

```bash
~/Proyectos/TradePilot/.venv/bin/python -m scripts.run_scheduled_monitor --status
~/Proyectos/TradePilot/.venv/bin/python -m scripts.run_scheduled_monitor --once
```

Con la pausa efectiva activa, la segunda respuesta debería indicar PAUSED,
cycle_reserved=false y provider_stage_reached=false. No consume créditos.
La primera consulta muestra blocked_by=PAUSED si la ejecución está
deshabilitada. Si SUBMISSION_ENABLED, deshabilitar la ejecución previa
y reiniciar el proceso. El diario se crea si no existe:
backend/data/scheduled_monitor.sqlite3 y scheduled_monitor.db-lock
(en backend/data). No agregar esos archivos, .env ni claves a Git.

Para probar el bucle en espera, mantener la pausa activa:

```bash
~/Proyectos/TradePilot/.venv/bin/python -m scripts.run_scheduled_monitor --run
```

Debe mostrar PAUSED y esperar. En otra terminal (backend), ejecutar --status.
Si intentas --once mientras el primer proceso sigue vivo, el nuevo intento
debe ser bloqueado (MONITOR_UNAVAILABLE_OR_ALREADY_RUNNING). Detener
el trabajador con Ctrl+C; vuelve a ejecutar --status si lo deseas.

## 4. Gateway móvil actualizado

Terminal 1:
```bash
cd ~/Proyectos/TradePilot/backend
~/Proyectos/TradePilot/.venv/bin/python -m uvicorn app.scheduled_monitor.server:app --host 127.0.0.1 --port 8001 --reload
```

Terminal 2:
```bash
curl -s "http://127.0.0.1:8001/health" | python -m json.tool
curl -s -o /dev/null -w "%{http_code}\n" "http://127.0.0.1:8001/mobile/v1/monitor/status"
```

La segunda consulta debe devolver 401 por faltar token. No pegar el token
en el chat ni en un historial de comandos. El estado también se puede
consultar localmente con --status, sin token y sin red.
No exponer el puerto a LAN o Internet.

No hace falta instalar otra APK. Con teléfono conectado y depuración USB:
```bash
adb devices
adb reverse tcp:8001 tcp:8001
```

Abre la app de fase 6.4. Si quieres iniciarla desde Flutter (opcional):
```bash
cd ~/Proyectos/TradePilot/mobile
flutter run -t lib/tradepilot_reviews_main.dart
```

Verifica dashboard, campana, engranaje y bandeja. La ruta nueva es para
consultar estado, no para iniciar/detener el proceso desde Android.

## 5. Primer ciclo Paper con datos de proveedores (opcional)

No es obligatorio para terminar la fase. Las pruebas y la demo aislada
permiten continuar incluso si el mercado está cerrado. Si deseas probar
los proveedores, confirma que la ejecución Paper permanece deshabilitada,
detén toda CLI/monitor de envío y reanuda el análisis desde el engranaje
(solo si no hay una pausa de entorno). Con el servidor móvil disponible,
ejecuta en backend:

```bash
~/Proyectos/TradePilot/.venv/bin/python -m scripts.run_scheduled_monitor --once
~/Proyectos/TradePilot/.venv/bin/python -m scripts.run_scheduled_monitor --status
```

El ciclo se ajusta a la cuota/intervalo persistentes, puede consumir consultas
de tus planes actuales y puede crear solo una propuesta pendiente Paper.
MARKET_CLOSED no es un error: no analiza historiales y se programa para la
próxima sesión informada. NOT_DUE indica intervalo/cuota persistente.
NO_PROPOSAL/NO_CANDIDATE/BLOCKED (decisión sombra) son normales.
PROPOSAL_CREATED indica que se registró una propuesta, no una orden;
la bandeja anterior mostrará el estado si se consulta antes de vencer.
QUOTA_BLOCKED significa que no hay suficiente presupuesto local para
un ciclo completo. ERROR detiene el bucle; no insistir, revisar etapa.
Terminada la prueba, activar nuevamente la pausa desde Android.

## 6. Commit

```bash
cd ~/Proyectos/TradePilot
git status
git add backend/app/scheduled_monitor backend/scripts/run_scheduled_monitor.py backend/scripts/demo_scheduled_monitor.py backend/tests/test_scheduled_monitor.py LEEME_FASE7_1.md
git diff --cached --stat
git diff --cached --check
git commit -m "feat(monitor): programar evaluaciones y propuestas Paper"
git push -u origin feature/scheduled-monitor
```

No agregar bases, bloqueos, journals SQLite, .env ni claves. La siguiente
fase abordará el despliegue de largo plazo y acceso autenticado remoto.
