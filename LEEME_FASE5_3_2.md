# TradePilot — Fase 5.3.2: ejecución manual controlada en Alpaca Paper

Incremento de la fase 5.3.1 (301 pruebas confirmadas por el usuario). Implementa
una única vía local, interactiva y explícita para **enviar órdenes al simulador**.
No hay endpoint HTTP de envío, Live Trading, automatización, XTB, notificaciones
push ni stop loss operativo. No se modifica el motor anterior.

## Instalar (CachyOS)

Detén Uvicorn y el monitor antes de integrar. Desde la raíz del proyecto, verifica
que git status esté limpio. Si aparecen conflictos, detenerse y conservar el trabajo.

```bash
cd ~/Proyectos/TradePilot
git status
git switch develop
git pull --ff-only origin develop
git merge --no-ff feature/paper-preflight -m "merge: integrar validacion operativa paper"
git push origin develop
git switch -c feature/paper-submission
unzip -n ~/Descargas/TradePilot_fase5_3_2_submission.zip
```

No editar app/main.py: la escritura queda deliberadamente fuera de FastAPI.
No instalar paquetes nuevos ni crear claves. Se reutilizan ALPACA_PAPER_KEY_ID
y ALPACA_PAPER_SECRET_KEY. La opción de envío está desactivada por defecto.
No cambies las URLs de los proveedores.

## Verificar sin red

```bash
cd ~/Proyectos/TradePilot/backend
~/Proyectos/TradePilot/.venv/bin/python -m pytest -v
~/Proyectos/TradePilot/.venv/bin/python -m scripts.demo_paper_order
~/Proyectos/TradePilot/.venv/bin/python -m scripts.paper_order status
```

Objetivo 352 pruebas (301 + 51). En la copia reconstruida se ejecutaron las
51 nuevas y 243 anteriores con unittest, no pytest completo del repo privado.
El demo usa una base SQLite temporal, cuenta, cotizaciones y bróker inventados.
Muestra una aceptación sintética, rechazo del duplicado y un timeout recuperado
mediante GET. Debe decir synthetic_data=true, network_used=false y actual_orders_sent=0.
El status local debería indicar total=0, unresolved=0 (si aún no hay envíos),
submission_opt_in=false y live_trading_enabled=false.

## Probar la conexión en Paper (opcional, requiere una propuesta válida)

**No es necesario enviar una orden para integrar los cambios.** No se sabe si
habrá una señal elegible, ni si Alpaca aceptará el payload en tu cuenta. No
fabriques propuestas, no borres la base, no saltes controles para forzar una
operación. Usa solamente la cuenta Paper existente, dedicada a TradePilot.

1. Cuando el mercado regular esté abierto, inicia Uvicorn como siempre.

```bash
cd ~/Proyectos/TradePilot/backend
~/Proyectos/TradePilot/.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

2. En otra terminal prepara una propuesta mediante el flujo ya existente.

```bash
cd ~/Proyectos/TradePilot/backend
~/Proyectos/TradePilot/.venv/bin/python -m scripts.prepare_proposal
curl -s "http://127.0.0.1:8000/paper/proposals?state=PENDING_REVIEW" | python -m json.tool
```

Si existe una propuesta válida, revisar y reemplazar ID por su identificador
numérico real. Acknowledge confirma solo la revisión previa, NO el envío.

```bash
curl -s "http://127.0.0.1:8000/paper/proposals/ID" | python -m json.tool
curl -s -X POST "http://127.0.0.1:8000/paper/proposals/ID/review?action=acknowledge" | python -m json.tool
```

3. **Detén Uvicorn con Ctrl+C**, el monitor y cualquier otra instancia que trabaje
con la BD o la cuenta Paper. No operar desde el dashboard simultáneamente.
La CLI importa directamente los módulos anteriores y no necesita servidor.
La pausa previa debe estar desactivada. El máximo por símbolo/vela del
diario de propuestas sigue vigente. La propuesta vence tras 5 minutos desde
la observación. No hacer múltiples preflights seguidos: el envío necesita dos
validaciones completas (máximo dos por minuto, 24 por día, compartidas con el
módulo anterior). Si se agotó la cuota, esperar al siguiente minuto siempre
que la propuesta aún sea válida.

4. Si únicamente deseas una inspección extra de los parámetros (sin POST):

```bash
~/Proyectos/TradePilot/.venv/bin/python -m scripts.paper_order preview --proposal-id ID
```

No es necesario hacer preview inmediatamente antes de submit: el propio submit
muestra el plan exacto. Hacerlo consumiría la cuota local.

5. Si decides realizar UNA prueba con dinero virtual, inicia el flujo interactivo.
Sustituye ID por el ID real. La variable habilita el proceso de este comando
solamente. No la añadas a .env; mantenla desactivada por defecto. El comando
no crea la orden al iniciarse: muestra su símbolo, qty, buy/sell, limit_price,
vigencia DAY, identificador y avisos; pide una frase de confirmación exacta.
Lee el plan y decide si quieres autorizarlo. Cualquier otra respuesta detiene
el proceso sin POST.

```bash
env TRADEPILOT_PAPER_SUBMISSION_ENABLED=true ~/Proyectos/TradePilot/.venv/bin/python -m scripts.paper_order submit --proposal-id ID
```

Solo si deseas efectuar ese envío Paper, escribe la frase que imprima el programa
(`CONFIRMO PAPER ID` con el valor real). El plazo es como máximo 25 segundos y
puede ser bastante menor si la primera validación está por vencer. Se ejecuta
una segunda validación completa; si la orden exacta deja de cumplir los límites,
se bloquea. No se cambia el precio ni la cantidad aprobados automáticamente.

Alpaca soporta órdenes limitadas fraccionarias con vigencia DAY; usamos únicamente
acciones/ETF del catálogo, limit, day, extended_hours=false, qty concreta y
sin parámetros suministrados por el usuario. Rechazamos precios de menos de
$1 USD y pasos incompatibles con la precisión disponible. El límite de
compra se redondea hacia abajo y el de venta hacia arriba, bajo los márgenes
hipotéticos de la fase anterior. No garantiza que la orden se llene; puede
quedar pendiente o llenarse parcialmente. No se configura un stop operativo.

## Estado y conciliación (no requieren activar el envío)

```bash
~/Proyectos/TradePilot/.venv/bin/python -m scripts.paper_order status
~/Proyectos/TradePilot/.venv/bin/python -m scripts.paper_order reconcile --submission-id ID_ENVIO
```

ID_ENVIO es el campo submission.id del diario de envíos, no necesariamente el
ID de la propuesta. Reconcile consulta únicamente por client_order_id en Alpaca
Paper y comprueba que la respuesta corresponda al payload autorizado. No repite,
edita ni cancela una orden. Permite consultas aun estando en pausa. Cada
conciliación consume una operación de la cuota local de preflight.

| Estado | Significado |
|---|---|
| PREVIEW_ONLY | Plan sin autorización ni envío. |
| NOT_AUTHORIZED / BLOCKED | No hubo autorización o falló un control; consultar status en caso de duda. |
| SUBMITTING | Reserva durable previa al POST; puede corresponder a una interrupción. |
| UNKNOWN | Intento o respuesta no concluyente. No repetir. |
| OBSERVED | Orden observada en Alpaca con coincidencia de ID y parámetros. No necesariamente ejecutada. |
| ABORTED_BEFORE_SEND | Reserva cerrada antes del POST; no se permite reutilizar esa propuesta. |
| NOT_FOUND_AT_QUERY | El GET no encontró la orden en ese instante. No prueba que pueda reintentarse. |

SUBMITTING/UNKNOWN y OBSERVED no terminal bloquean nuevos envíos incluso
para otros símbolos. Solo una observación terminal coherente (filled,
canceled, expired o rejected) libera la barrera global, pero no permite
reutilizar la misma propuesta. Fallos como HTTP 422, 429 y 5xx también quedan
UNKNOWN voluntariamente. Si una conciliación no encuentra la orden, el bloqueo
persiste hasta resolver el caso; esta etapa aún no implementa desbloqueo
manual auditado. No borres paper_submissions ni shadow_evaluations.sqlite3.

Una orden DAY puede continuar abierta después del envío, incluso si se
activa la pausa local. La pausa impide futuros envíos; no cancela órdenes
ya aceptadas. Si corresponde, el usuario debe gestionar la orden en su
dashboard Paper y posteriormente conciliarla. No hay cancelación automática.

## Diseño y límites

- Host de escritura fijo: https://paper-api.alpaca.markets/v2/orders. Solo POST
  individual, sin redirecciones ni reintentos programados. Sin modo Live.
- Cuenta Paper identificada por huella SHA-256 de su ID; sin credenciales ni
  número de cuenta guardados en el diario. Una BD de envío queda ligada a
  una cuenta (no reiniciar ni copiar la BD para eludir el bloqueo).
- SQLite, BEGIN IMMEDIATE, unicidad de propuesta/clave/cliente y commit antes
  de la red; auditoría de transiciones en paper_submission_audit. Al reiniciar
  no se repite una reserva persistente.
- Se comprueban nuevamente sesión, señal, riesgo y cotización. Última lectura
  de cuenta y, en ventas, qty_available de la posición larga. Sin margen/short.
  Hay un intervalo inevitable entre la comprobación y la aceptación del
  bróker; no existe una transacción común. No usar instancias simultáneas.
- Se rechaza el envío si quedan menos de 3 s de vigencia local diagnóstica
  antes de despachar, y si la confirmación tiene más de 45 s al reservar.
  Esos límites son decisiones iniciales de ingeniería, no calibradas.
- El presupuesto de mercado se comparte con las fases anteriores; una
  validación completa incluye múltiples GET, adicionalmente hay GET de cuenta
  y posición. No es un contador de créditos facturados por Alpaca.
- La notificación previa de esta fase es la revisión en la terminal.
  El móvil y las notificaciones push configurables son etapas posteriores.
- Simulación no equivale a resultados reales. No hay evidencia suficiente
  de rentabilidad ni garantía de pérdida limitada. No se implementó conexión
  con XTB ni órdenes con capital real.

Documentación de Alpaca consultada:
- https://docs.alpaca.markets/us/docs/fractional-trading
- https://docs.alpaca.markets/us/docs/orders-at-alpaca
- https://docs.alpaca.markets/us/reference/getpositionsforaccount
- https://docs.alpaca.markets/us/docs/paper-trading

## Guardar modificaciones

```bash
cd ~/Proyectos/TradePilot
git status
git add backend/app/paper_submission backend/scripts/paper_order.py backend/scripts/demo_paper_order.py backend/tests/test_paper_submission.py LEEME_FASE5_3_2.md
git commit -m "feat(paper): envio manual con reserva persistente y reconciliacion"
git push -u origin feature/paper-submission
```

No subir .env, claves, archivos SQLite ni logs. El siguiente paso será ampliar
la reconciliación y seguimiento del ciclo de vida Paper: llenados parciales,
órdenes expiradas, métricas y recuperación supervisada.
