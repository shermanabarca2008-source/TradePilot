# TradePilot — Fase 4.4: backtesting técnico experimental

Actualización incremental de la fase 4.3 (152 pruebas confirmadas por el usuario).
No modifica archivos previos, dependencias, credenciales, Flutter, Alpaca ni XTB.
Solo consulta históricos de Twelve Data usando el cliente y presupuesto de créditos
existentes. No hay compra ni venta real o Paper; todos los resultados son cálculos.

## Instalar

Con la rama feature/risk-management guardada y el árbol limpio:

```bash
cd ~/Proyectos/TradePilot
git switch develop
git pull --ff-only origin develop
git merge --no-ff feature/risk-management -m "merge: integrar control de riesgos"
git push origin develop
git switch -c feature/backtesting
unzip -n ~/Descargas/TradePilot_fase4_4_backtesting.zip
```

Si feature/backtesting ya existe, usar git switch feature/backtesting. Si falla
un comando o hay conflicto, detenerse y resolver antes de continuar. Si un
archivo ya existe, revisar antes de mezclar (unzip -n no lo sobrescribe).

En backend/app/main.py junto a los routers anteriores:

```python
from app.backtest.routes import router as backtest_router
```

Al final, después de crear app:

```python
app.include_router(backtest_router)
```

Conservar todas las configuraciones anteriores.

## Verificar

```bash
cd ~/Proyectos/TradePilot/backend
~/Proyectos/TradePilot/.venv/bin/python -m pytest -v
```

Total esperado: 192 pruebas (152 anteriores + 40 nuevas). En la reconstrucción
de los módulos de fases anteriores (Python 3.12) se ejecutaron las 40 nuevas,
46 de riesgos, 29 de estrategias y 19 de indicadores, todas exitosas (134 en
total), sin red real ni datos privados. Pytest no estaba instalado allí;
corresponde verificar las 192 juntas en el entorno del usuario.

## Consultar

Iniciar Uvicorn desde backend:

```bash
~/Proyectos/TradePilot/.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

En otra terminal, desde backend, obtener un resumen:

```bash
cd ~/Proyectos/TradePilot/backend
curl -s "http://127.0.0.1:8000/backtest/run?symbol=AAPL" | ~/Proyectos/TradePilot/.venv/bin/python scripts/resumen_backtest.py
```

El script lee el JSON de stdin y imprime los dos tramos con resultados de las
cinco variantes. Se puede cambiar el símbolo por SPY, MSFT u otro stock/ETF
del catálogo autorizado; no hay ranking automático. No se trata de una
recomendación de comprar tales instrumentos.

Para JSON íntegro con operaciones simuladas y curva de capital:

```bash
curl -s "http://127.0.0.1:8000/backtest/run?symbol=AAPL&details=true" | python -m json.tool
```

Sensibilidad a costos (ejemplo hipotético: 10 pb comisión, 20 pb deslizamiento,
cada lado):

```bash
curl -s "http://127.0.0.1:8000/backtest/run?symbol=AAPL&fee_bps=10&slippage_bps=20" | ~/Proyectos/TradePilot/.venv/bin/python scripts/resumen_backtest.py
```

No son tarifas verificadas de Alpaca. Valores permitidos entre 0 y 100 pb
enteros por lado; 100 pb = 1%. El resultado puede ser negativo o sin trades.
Si no hay suficiente historial o se detectan datos inválidos, HTTP 422.
Símbolo desconocido, Forex o cripto: HTTP 400. Límite de API: HTTP 429.
No cambiar los umbrales simplemente para forzar trades o resultados positivos.

El histórico solicitado es el mismo que indicadores y estrategias: 200 velas
diarias. Reutiliza su caché de 15 minutos y guard de créditos. Repetir el mismo
símbolo con costos distintos o details=true no requiere otro crédito externo
mientras el histórico siga en caché. No se llama Alpaca ni MarketNewsAPI.
El análisis histórico no necesita que la sesión bursátil esté abierta ni
que la pausa de nuevas evaluaciones de riesgo esté desactivada.

## Metodología

1. Normalizar las velas de Twelve Data con los controles de fase 4.1; descartar
   la fecha UTC actual y rechazar fechas futuras, duplicadas, huecos grandes,
   moneda no USD u OHLC incoherente. Se necesitan entre 140 y 200 velas diarias
   cerradas. El hash SHA-256 de los datos normalizados permite reconocer un
   historial idéntico; no sustituye el almacenamiento y verificación de los datos.
2. Reservar 60 primeras velas como calentamiento. Dividir el resto en dos
   tramos cronológicos contiguos, primero y posterior, de al menos 40 velas
   cada uno. Con 200 velas son 70 y 70. Cada método y tramo parte de 300 USD
   sin posiciones; los indicadores del segundo tramo pueden utilizar sus
   barras precedentes, pero jamás observaciones posteriores a cada señal.
3. Usar exactamente las reglas técnicas de fase 4.2 para la estrategia adaptativa
   (selector de régimen), seguimiento de tendencia y reversión a la media.
   Las dos reglas individuales conservan su filtro de régimen original.
   Comparar con un benchmark pasivo que utiliza como máximo el 20% inicial
   en el mismo activo (sin stop ni cooldown), y con efectivo sin intereses.
   No elegir automáticamente el ganador ni optimizar parámetros en estos tramos.
4. Señal técnica calculada en cierre de sesión t-1; acción histórica simulada
   únicamente desde apertura t. Se dimensiona a partir de la apertura observada
   y se asume un llenado a esa apertura con deslizamiento adverso. No es una
   simulación de orden precolocada ni garantía de precios realmente obtenibles.
   BULLISH permite una entrada si está en efectivo. BEARISH solo cierra una
   posición existente; WAIT conserva estado. Nunca posición corta, margen
   ni escalado de una posición abierta.
5. Para estrategias activas, el notional incluyendo la comisión de entrada se
   acota por efectivo, 20% por posición, 50% total (trivial por un solo activo)
   y 1% de presupuesto de pérdida teórica, sobre min(equity previo, 300).
   Distancia inicial del stop: 2 ATR del cierre anterior, desde precio de
   compra ajustado. El cálculo de pérdida teórica incluye comisión y
   deslizamiento en la venta al stop. Se redondea el presupuesto hacia abajo
   a centavos y la cantidad a 8 decimales, con mínimo de 5 USD de gasto.
   No se valida fraccionabilidad real ni tick size.
6. Si una posición lleva stop y la apertura es igual/inferior al stop, se
   modela salida a esa apertura (más deslizamiento), no al precio del stop.
   Si hay señal bajista anterior sin gap a stop, se modela salida a apertura.
   Si continúa abierta y el mínimo diario toca el stop, salida a stop con
   deslizamiento; también aplica en la sesión de entrada. No reentrada en
   la misma sesión tras salir. Saltos de precio pueden provocar pérdidas
   mayores al presupuesto. No se simulan liquidez ni ejecuciones parciales.
7. El piso de equity previo de 270 USD y la caída neta al cierre de 2% o más
   en la sesión anterior bloquean entradas nuevas (cooldown conservador
   durante la sesión siguiente). Las salidas siguen permitidas. Esta
   aproximación es distinta del control de last_equity en Alpaca y no
   impone una pérdida máxima intradía. No se reproduce todo el módulo de riesgo.
8. Valores por defecto: comisión hipotética 5 pb (0.05%) y deslizamiento 10 pb
   (0.10%), por cada compra o venta. No se usa ninguna tarifa de broker
   real. Equity al cierre = efectivo + venta hipotética neta de la posición
   abierta a cierre. No se inventa una venta final: se reporta el costo
   estimado de liquidar, P&L realizado y no realizado neto por separado.

## Interpretar métricas

- end_equity_net_usd: valor final neto estimado (USD).
- return_pct: cambio porcentual sobre capital inicial.
- max_drawdown_pct: mayor caída porcentual observada desde máximo de equity
  neto al cierre, incluye capital de inicio; se informa como magnitud positiva.
  No conoce máximos intradía.
- worst_session_return_pct: menor cambio diario del equity neto, incluye
  comparación del primer cierre con capital inicial.
- entries, closed_trades, winning_trades, win_rate_pct (null sin cierres),
  stop_exits, held_at_end, held_at_close_sessions.
- fees_paid_usd, modeled_slippage_paid_usd: costos simulados acumulados;
  estimated_unpaid_exit_cost_usd: estimación adicional solo si queda posición.
- blocked_entries: recuento de motivos por los que no se dimensionó una entrada.
- details=true: registro de compras y ventas simuladas con fechas de señal y
  evento; serie diaria de equity estimado y efectivo. Las fechas de señal
  preceden a las ejecuciones de entrada o salida por señal. Stops son eventos
  intrasesión o de apertura; el benchmark tiene entrada fija sin señal.
- Se usa Decimal internamente; la presentación monetaria redondea a centavos.
  La suma de cantidades presentadas puede diferir en un centavo por redondeo.

## Limitaciones y próximos pasos

Este backtest es un diagnóstico inicial de un único activo y ventana corta,
no una validación de la aplicación completa. El endpoint nunca consulta noticias
recientes para aplicarlas al pasado, ni presupone noticias neutrales; omite
totalmente el filtro. La política de riesgo de fase 4.3 exigiría contexto de
noticias suficiente para nuevas entradas, por lo que los trades históricos
no son equivalentes a los que permitiría TradePilot en Paper. No se aplica
el scanner actual a datos pasados: usar catálogo/símbolos actuales puede
introducir sesgo de selección y supervivencia. No se valida el calendario
de sesiones, ajustes corporativos o dividendos de la serie; no se presume
una simulación de rentabilidad total ni se modelan impuestos, spreads variables,
interés, volumen negociable, cotizaciones intradía, rechazos o transferencias.
Los períodos son retrospectivos, no evidencia independiente prospectiva;
observarlos para elegir parámetros contamina esa prueba. Faltan datos más largos,
activos diversos, validación cronológica externa/forward, pruebas de costos,
integración histórica de noticias y validación de ejecución. Ninguna métrica
garantiza ganancias. Los flags backtest_validated, risk_validated,
order_execution_enabled y live_trading_enabled permanecen false.
El dinero de XTB y la cuenta Paper no se tocan.

## Guardar

```bash
cd ~/Proyectos/TradePilot
git status
git add backend/app/backtest backend/tests/test_backtest.py backend/scripts/resumen_backtest.py backend/app/main.py LEEME_FASE4_4.md
git commit -m "feat(backtest): implementar simulador historico tecnico"
git push -u origin feature/backtesting
```
