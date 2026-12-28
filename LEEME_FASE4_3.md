# TradePilot — Fase 4.3: control de riesgo experimental

Actualización incremental para fase 4.2 (106 pruebas confirmadas por el usuario).
No sustituye archivos existentes, no instala dependencias y no modifica Alpaca, XTB,
Flutter ni claves. El módulo es estrictamente de lectura y no autoriza operaciones,
ni siquiera simuladas.

## Instalar

Con los cambios de feature/strategy-engine guardados y el árbol limpio, desde la raíz:

```bash
git switch develop
git pull --ff-only origin develop
git merge --no-ff feature/strategy-engine -m "merge: integrar motor de estrategias"
git push origin develop
git switch -c feature/risk-management
unzip -n ~/Descargas/TradePilot_fase4_3_riesgos.zip
```

Si ya existe feature/risk-management, usar git switch feature/risk-management.
Si falla un comando o hay un conflicto, detenerse y resolverlo antes de continuar.
En backend/app/main.py, junto a los otros routers:

```python
from app.risk.routes import router as risk_router
```

Después de crear app:

```python
app.include_router(risk_router)
```

Conservar todas las rutas anteriores, incluidos Swagger local, indicadores y estrategias.

## Pruebas

Desde backend:

```bash
~/Proyectos/TradePilot/.venv/bin/python -m pytest -v
```

Resultado esperado: **152 pruebas (106 anteriores + 46 nuevas)**.
Se ejecutaron las 46 nuevas, 29 del motor de estrategias y 19 de indicadores
(94 en total) mediante unittest en una reconstrucción de los módulos anteriores, Python 3.12.
Todas pasaron, sin conectarse a las APIs ni al repositorio privado. La batería completa
requiere pytest, no instalado en ese entorno; verificar las 152 juntas en el entorno del usuario.

## Consultar

Iniciar Uvicorn desde backend:

```bash
~/Proyectos/TradePilot/.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

En otra terminal:

```bash
curl -s "http://127.0.0.1:8000/risk/policy" | python -m json.tool
curl -s "http://127.0.0.1:8000/risk/status" | python -m json.tool
curl -s "http://127.0.0.1:8000/risk/preview?symbol=AAPL" | python -m json.tool
```

No se espera necesariamente LIMITS_PASS_SIMULATION: BLOCKED y WAIT son resultados válidos.
Fuera de la sesión regular de EE. UU., market_closed bloquea la evaluación, sin consultar
Twelve Data/MarketNewsAPI. Si Alpaca comunica last_equity inexistente, cero, balances
discrepantes o una referencia anterior afectada por el ajuste del capital de Paper, el
módulo puede bloquearse; no alterar datos ni bajar límites para forzar el paso. Revisar
el motivo. El estado de cuenta es una lectura actual, no un historial verificado.

## Pausa manual

Añadir a backend/.env (o editar la misma variable si existe):

```dotenv
TRADEPILOT_RISK_PAUSED=true
```

Reiniciar Uvicorn; /risk/policy indicará paused=true y /risk/status y /risk/preview
devolverán BLOCKED con motivo manual_pause sin consultas externas. Para reanudar
solo las evaluaciones de lectura, establecer false y reiniciar. Cualquier valor
distinto de false activa la pausa, incluido un valor inválido. Si no se añade la
variable, la evaluación de lectura por defecto está permitida. Opcionalmente
documentar TRADEPILOT_RISK_PAUSED=false en backend/.env.example, sin copiar claves.

La pausa no cancela órdenes, no liquida posiciones y no es un interruptor del bróker.
No hay automatización ni control de ejecución todavía; todas las rutas mantienen
order_execution_enabled=false, live_trading_enabled=false, backtest_validated=false
y risk_validated=false.

## Política experimental

Base de cálculo: menor entre equity de Paper y 300 USD. Si el saldo aumenta, el límite
de 300 se conserva hasta que se revise expresamente la política.
- Máximo por posición: 20% de la base (60 USD si la base es 300).
- Exposición bruta total: 50% de la base (150 USD).
- Máximo 3 posiciones; no añadir a una posición existente, no abrir cortos ni usar margen.
- Presupuesto de riesgo de cada hipótesis: 1% de la base (3 USD); descenso máximo desde
  el patrimonio declarado por Alpaca al cierre anterior: 2% (6 USD si last_equity es 300).
  No se trata de una pérdida realizada diaria, ni caída desde máximo intradía. No se
  conoce el historial de capital, ni se corrigen depósitos/ajustes históricos.
- Piso de equity experimental de 270 USD; se bloquean nuevas evaluaciones si
  equity es menor o igual. No es un drawdown histórico demostrado.
- Distancia de referencia de 2 ATR14 diarios; se estima tamaño con menor valor entre
  efectivo, buying_power, máximo por posición, margen de exposición global y
  presupuesto de riesgo dividido por la distancia relativa. Redondear el nocional
  hacia abajo a centavos y mostrar cantidad indicativa con 8 decimales y pérdida
  teórica con redondeo hacia arriba. Mínimo indicativo de 5 USD.
- Pérdida teórica: nocional / cierre histórico * distancia. Puede ser muy distinta de
  la pérdida efectiva por gaps, deslizamiento, liquidez, costos o cambios de precio.
  No se ha creado ningún stop ni se ha verificado precio negociable, tick size, elegibilidad,
  fraccionabilidad o disponibilidad del instrumento. Los límites no garantizan pérdidas máximas.
- Solo acciones y ETF de catálogo estadounidense tienen previsualización de riesgo;
  criptomonedas/divisas conservan su análisis anterior, pero no se habilitan para simulación
  operativa en esta fase. Nuevas hipótesis alcistas requieren contexto de noticias suficiente,
  motivo por el que la cuota gratis o falta de artículos pueden producir BLOCKED.
- Hipótesis bajista solo produce REVIEW_EXIT si ya se tiene una posición larga y pasaron
  los controles generales; no genera venta ni corta. El control general puede bloquear
  también esa revisión; antes de ejecución habrá que diseñar una ruta separada para
  reducciones supervisadas de riesgo, que no quede bloqueada por límites de entrada.

## Datos y límites técnicos

El cliente extiende exclusivamente la lectura de Alpaca existente, con URL fija Paper.
Cuatro consultas secuenciales: cuenta (solo campos de riesgo), posiciones, órdenes
abiertas (hasta 50, cualquier orden abierta bloquea; no necesita paginar para detectarlas)
y reloj. No se guardan credenciales ni se devuelven números de cuenta. La referencia
last_equity es patrimonio a cierre de la sesión anterior según Alpaca:
https://alpaca.markets/sdks/python/api_reference/trading/models.html
El reloj de mercado regular:
https://docs.alpaca.markets/us/reference/legacyclock
Las lecturas no forman una transacción atómica: se comprueba coherencia (tolerancia
máxima de 0.50 USD o 0.5% del equity, el mayor), exposición conservadora con la
mayor de las dos valoraciones largas, antigüedad máxima de 30 segundos desde el inicio
del snapshot hasta el término de la estrategia y desfase del reloj de hasta 60 segundos.
Se requiere una cuenta USD activa con flags de bloqueo explícitamente falsos y sin
margen utilizado, posiciones cortas, activos no compatibles, órdenes abiertas o datos
inválidos. Si el proveedor falla se devuelve BLOCKED en JSON, con código upstream
cuando corresponde. No se reintenta automáticamente. Una previsualización nunca es
autorización, ni reutilizable para una orden futura; se necesita revalidar todos los
datos y contar con cotización, elegibilidad y controles de ejecución reales.

No se usan datos de XTB. No se modifica configuración del bróker. Los umbrales son
hipótesis conservadoras de investigación, no recomendaciones de inversión ni
resultados calibrados. La fase siguiente deberá medir los resultados históricos,
incluyendo costos, calendario y datos fuera de muestra.

## Guardar

Tras superar las pruebas y confirmar que las consultas devuelven controles y banderas:

```bash
cd ~/Proyectos/TradePilot
git status
git add backend/app/risk backend/tests/test_risk.py backend/app/main.py LEEME_FASE4_3.md
git commit -m "feat(risk): implementar control de riesgos paper"
git push -u origin feature/risk-management
```

Si editaste backend/.env.example, puedes añadir ese archivo de ejemplo al commit,
comprobando que no contiene credenciales. Nunca añadir backend/.env.
