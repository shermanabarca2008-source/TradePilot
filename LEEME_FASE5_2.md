# TradePilot — Fase 5.2: bandeja de prepropuestas Paper

Actualización incremental para fase 5.1 (227 pruebas confirmadas por el usuario).
Prepara el flujo de una futura operación y su aviso previo sin construir una
orden ejecutable, aprobarla ni enviarla a Alpaca. No toca cuenta, posiciones,
efectivo, credenciales, XTB, Flutter ni clientes externos. No hay push aún:
solo una bandeja de revisión local. No se validó rentabilidad a partir de
los resultados de backtesting del usuario, que no fueron enviados aquí.

## Instalación

Con feature/shadow-monitor guardada y el árbol limpio:

```bash
cd ~/Proyectos/TradePilot
git switch develop
git pull --ff-only origin develop
git merge --no-ff feature/shadow-monitor -m "merge: integrar modo sombra"
git push origin develop
git switch -c feature/paper-proposals
unzip -n ~/Descargas/TradePilot_fase5_2_propuestas.zip
```

Si ya existe feature/paper-proposals, usar git switch feature/paper-proposals.
Si falla un comando o aparece conflicto, detenerse antes de continuar.
unzip -n no sobrescribe archivos.

En backend/app/main.py, junto a los routers existentes:

```python
from app.paper_proposals.routes import router as proposals_router
```

Después de crear app:

```python
app.include_router(proposals_router)
```

Conservar todo lo anterior. No hacen falta dependencias ni API keys nuevas.

## Pruebas

```bash
cd ~/Proyectos/TradePilot/backend
~/Proyectos/TradePilot/.venv/bin/python -m pytest -v
```

Total esperado: **259 pruebas** (227 anteriores + 32 nuevas).
En la reconstrucción de los módulos anteriores (Python 3.12), las 32
nuevas, 35 de Shadow, 40 de backtesting, 46 de riesgo, 29 de estrategia y
19 de indicadores pasaron mediante unittest (201 en total), sin red real.
No se ejecutaron las pruebas restantes en ese entorno porque pytest no
estaba instalado. Verificar las 259 conjuntamente en tu computadora.

## Demostración aislada: funciona incluso con mercado cerrado

Desde backend, sin Uvicorn y sin consultas externas:

```bash
~/Proyectos/TradePilot/.venv/bin/python -m scripts.demo_proposals
```

Debe mostrar synthetic_demo=true; created.proposal.state=PENDING_REVIEW,
duplicate.created=false, duplicate.same_id=true,
acknowledged.state=ACKNOWLEDGED y acknowledged.execution_authorized=false,
after_expiry=EXPIRED. La base de datos temporal se elimina al terminar.
No usa la base del proyecto ni registra un candidato ficticio en ella.
AAPL, precio 100 y demás importes del ejemplo son datos inventados.

## Probar con el diario real

Iniciar Uvicorn desde backend:

```bash
~/Proyectos/TradePilot/.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

En otra terminal:

```bash
cd ~/Proyectos/TradePilot/backend
curl -s "http://127.0.0.1:8000/paper/proposals/status" | python -m json.tool
~/Proyectos/TradePilot/.venv/bin/python scripts/prepare_proposal.py --symbol AAPL
curl -s "http://127.0.0.1:8000/paper/proposals?state=PENDING_REVIEW" | python -m json.tool
```

prepare_proposal.py hace una evaluación Shadow por HTTP local y solo si
el resultado es un candidato direccional registrado intenta crear la
prepropuesta. No reintenta. Si no hay candidato válido (WAIT, BLOCKED,
mercado cerrado o ausencia de contexto), devuelve NO_PROPOSAL. Si la
observación reutilizada ya es antigua, puede devolver PROPOSAL_NOT_CREATED.
Una bandeja vacía es un resultado normal; usar la demostración aislada
para verificar la revisión completa sin alterar datos ni flexibilizar
controles. El script no ejecuta ninguna operación. Omitir --symbol usa
candidatos vigentes del scanner, que hay que alimentar previamente.

Alternativa manual: POST /shadow/evaluate?symbol=AAPL, tomar event.id de
un resultado reciente RECORDED con decisión LIMITS_PASS_SIMULATION o
REVIEW_EXIT e inmediatamente realizar:

```bash
curl -s -X POST "http://127.0.0.1:8000/paper/proposals/from-shadow?event_id=1" | python -m json.tool
```

Sustituir 1 por el ID real de la observación. No confundirlo con el ID de
la prepropuesta. No se acepta precio, cantidad, dirección o decisión
aportados por el usuario; se valida la evidencia del diario.
HTTP 409 significa candidato no válido, observación antigua/no vigente,
o pausa activa; 404 indica ID inexistente. Ver el detalle y no reintentar
en bucle. Duplicado devuelve HTTP 200 con created=false, ID anterior
y estado actual de esa prepropuesta, sin renovar su vigencia.

Si se creó una prepropuesta, reemplazar 1 por su ID real:

```bash
curl -s "http://127.0.0.1:8000/paper/proposals/1" | python -m json.tool
curl -s -X POST "http://127.0.0.1:8000/paper/proposals/1/review?action=acknowledge" | python -m json.tool
curl -s "http://127.0.0.1:8000/paper/proposals/1/audit" | python -m json.tool
```

acknowledge confirma lectura, no es aprobación de compra/venta. Alternativa
review?action=dismiss descarta la prepropuesta, incluso si fue reconocida
antes. Si expiró o se canceló, devuelve review_applied=false; no se reactiva.

## Reglas y estados

- Fuente: última observación de Shadow para ese símbolo, RECORDED, no
  pausada al inicio, completada en menos de 180 s y con antigüedad de
  máximo 120 s. Fecha de última vela válida y anterior a fecha UTC actual,
  con antigüedad aproximada máxima de 4 días, símbolo/categoría del catálogo,
  versiones de reglas y política coincidentes y referencia estimada válida.
- ENTRY_REVIEW exige LIMITS_PASS_SIMULATION y BULLISH; se conservan solo
  estimaciones históricas, límites de capital y pérdida de referencia.
  EXIT_REVIEW exige REVIEW_EXIT y BEARISH; no se calcula cantidad ni se
  ofrece venta en corto. WAIT/BLOCKED/FAILED/ABANDONED no generan propuestas.
- Una fila por símbolo y fecha de vela cerrada, sin distinguir dirección.
  La restricción UNIQUE y BEGIN IMMEDIATE previenen duplicados simultáneos,
  incluso si hay un reinicio. Una fila terminal no libera la reserva de esa
  vela; no se renuevan propuestas expiradas. La clave hash es sólo interna,
  NO un client_order_id de Alpaca.
- PENDING_REVIEW es el estado inicial. ACKNOWLEDGED significa aviso leído,
  y puede pasar a DISMISSED, nunca a una autorización. DISMISSED, EXPIRED,
  CANCELED_PAUSE y SUPERSEDED son terminales. Se registra cada cambio
  en el historial de auditoría.
- Caducidad de 300 s desde final de la observación, no desde el último
  clic. Si se detecta pausa, se cancelan las prepropuestas activas; una
  observación más reciente para el mismo símbolo las deja SUPERSEDED.
  Se aplican los cambios cuando se accede al módulo, no hay proceso
  de fondo; una pausa activada y retirada sin acceder no queda registrada
  aquí por sí misma. Ninguna fila es reutilizable para ejecución.
- Si el reloj local retrocede o SQLite falla, se bloquea el módulo.
  No se duplica ni se simula respuesta de un bróker. No hay ruta /execute.

## Almacenamiento

Se añaden las tablas paper_proposals y paper_proposal_audit al mismo archivo
local backend/data/shadow_evaluations.sqlite3, sin borrar el diario anterior.
Las transacciones verifican fuente, deduplicación y estado juntas. Las
consultas GET pueden aplicar caducidad/cancelación y dejar una auditoría
local. No se añaden credenciales, IDs de cuenta, payload de órdenes,
cantidades ejecutables ni respuestas crudas. Existe una copia restringida
de evidencia y el texto del aviso local, accesible en notification_preview.
El módulo ofrece lista paginada por ID descendente y filtro de estado,
estado general y auditoría de cada propuesta. No subas la base al Git.

## Alcance y pasos siguientes

No se usa el diario histórico como autorización de una orden y no se
comprueba una cotización actual, spread, instrumento negociable,
fraccionabilidad, tamaño/tick, posición vigente o estado del mercado
en este módulo local. Deberán revalidarse de manera independiente antes
de cualquier intento de ejecución Paper. Ninguna propuesta es una orden,
ni ACKNOWLEDGED significa que se pueda enviar. No existe modo automático
de aprobación, notificación Android enviada, ejecución Paper o real.
Se conserva execution_authorized=false, order_execution_enabled=false,
submitted_to_broker=false, live_trading_enabled=false, backtest_validated=false
y risk_validated=false. Backtesting y evidencia Shadow son preliminares;
una operación real no está autorizada ni se garantiza rentabilidad.
Mantener FastAPI en localhost; todavía no hay autenticación.

## Guardar

```bash
cd ~/Proyectos/TradePilot
git status
git check-ignore backend/data/shadow_evaluations.sqlite3
git add backend/app/paper_proposals backend/tests/test_paper_proposals.py backend/scripts/demo_proposals.py backend/scripts/prepare_proposal.py backend/app/main.py LEEME_FASE5_2.md
git commit -m "feat(paper): preparar propuestas y revision previa sin ejecucion"
git push -u origin feature/paper-proposals
```

No agregar .env ni archivos SQLite.
