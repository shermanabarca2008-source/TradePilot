# TradePilot — Fase 4.2: motor experimental de estrategias

Paquete incremental para la fase 4.1, que el usuario verificó con 77 pruebas. No reemplaza ningún archivo del proyecto, ni instala dependencias, ni altera credenciales, Flutter, Alpaca o XTB. Solo añade el módulo de análisis y sus pruebas. Se debe registrar el router manualmente.

## Instalación

Desde la raíz de TradePilot:

```bash
git switch develop
git status
git switch -c feature/strategy-engine
unzip -n ~/Descargas/TradePilot_fase4_2_estrategias.zip
```

Si la rama ya existe, utiliza `git switch feature/strategy-engine` en vez de crearla. Si algún nombre de archivo ya existe, revisar antes de mezclar. En `backend/app/main.py`, agregar la importación junto a los otros routers:

```python
from app.strategies.routes import router as strategy_router
```

Después de crear `app`, registrar una sola vez:

```python
app.include_router(strategy_router)
```

No eliminar las rutas actuales. Ejecutar desde backend:

```bash
~/Proyectos/TradePilot/.venv/bin/python -m pytest -v
```

Total esperado: **106 pruebas (77 anteriores + 29 nuevas)**. En el entorno de generación se verificaron las 29 nuevas mediante unittest en una reconstrucción a partir de los módulos entregados anteriormente (Python 3.12, FastAPI instalado en dicho entorno), con respuestas sintéticas, sin tráfico hacia proveedores y sin acceso al repositorio privado. No se ejecutaron las 77 anteriores en esa ronda porque pytest no estaba instalado allí. El usuario debe verificar las 106 pruebas conjuntamente en su entorno Python 3.14.

## Consultas locales

Iniciar el servidor desde backend:

```bash
~/Proyectos/TradePilot/.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

En otra terminal:

```bash
curl -s "http://127.0.0.1:8000/analysis/strategy?symbol=AAPL" | python -m json.tool
curl -s "http://127.0.0.1:8000/analysis/strategy?symbol=AAPL&include_news=false" | python -m json.tool
```

El primer resultado puede tener cualquier hipótesis (BULLISH, BEARISH, WAIT); no hay una dirección esperada con mercado real. Comprueba mode=paper, order_execution_enabled=false, live_trading_enabled=false, backtest_validated=false, risk_validated=false. Los errores de cuota o historial se devuelven como 429 o 422 según corresponda. Si fallan las noticias, la hipótesis técnica puede seguir visible con news_context.status=provider_unavailable; no equivale a confirmación. No reintentar automáticamente.

Para usar selección dinámica, una vez iniciado Uvicorn:

```bash
curl -s -X POST "http://127.0.0.1:8000/market/scanner/scan?batch_size=3" | python -m json.tool
curl -s "http://127.0.0.1:8000/market/scanner/selected" | python -m json.tool
curl -s "http://127.0.0.1:8000/analysis/strategy" | python -m json.tool
```

Si la selección está vacía, se devuelve HTTP 409 y no se consulta a ningún proveedor. El escáner utiliza memoria del proceso y se vacía al reiniciar Uvicorn; no se inicia automáticamente ni recorre los 50 activos desde este endpoint. Si se agotan los créditos, esperar al límite indicado por los endpoints de uso.

```bash
curl -s "http://127.0.0.1:8000/market/local-usage" | python -m json.tool
curl -s "http://127.0.0.1:8000/news/local-usage" | python -m json.tool
```

## Arquitectura y significado

- `GET /analysis/strategy?symbol=AAPL&include_news=true` analiza un único símbolo autorizado del catálogo existente. Sin symbol, toma el primer candidato vigente del escáner; si se especifica symbol, la selección es manual. El ranking del escáner sirve para priorizar el análisis, no se usa como probabilidad de éxito.
- Reutiliza TwelveDataClient.get_history(symbol, '1day', 200), normalize y series. El histórico diario tiene caché de 15 minutos y mantiene el mismo registro de créditos de Twelve Data. El análisis requiere dos puntos con indicadores válidos, calculados con un mínimo de 60 velas cerradas según el filtro UTC aproximado existente.
- Regla de régimen: brecha porcentual EMA20/EMA50 superior a +1% (tendencia alcista), inferior a -1% (bajista), o dentro del intervalo inclusive (rango). Se redondea a 6 decimales.
- Seguimiento de tendencia: en régimen alcista, cierre sobre EMA20, RSI14 entre 50 incluido y 70 excluido e histograma MACD positivo. Regla bajista simétrica: cierre bajo EMA20, RSI mayor que 30 y hasta 50 incluido e histograma negativo.
- Reversión a la media: solo en rango; la vela previa debe cerrar fuera de la banda de Bollinger y tener RSI extremo (menor que 30 o mayor que 70); la actual debe regresar estrictamente al interior de ambas bandas y al intervalo RSI [30,50) o (50,70], respectivamente. Si ninguna regla encaja o hay conflicto, WAIT. Se informa ATR relativo al precio como descripción de volatilidad, no como límite de riesgo.
- Noticias opcionales: por defecto se solicita una lista de hasta 10 noticias de la categoría stocks filtradas por el símbolo de una acción/ETF, usando la caché y cuota del cliente existente. Para Forex y criptomonedas no se presume una correspondencia individual: se omite la consulta de noticias y se indica symbol_news_not_supported. include_news=false omite la consulta en cualquier categoría.
- Se comprueba antigüedad de la respuesta (hasta 30 minutos), retraso declarado (hasta 60 minutos), artículos de hasta 48 horas, ticker exacto, identificador único y puntuaciones finitas dentro de [-1,1]. Se requiere un mínimo de dos artículos identificados de manera distinta. No es garantía de independencia editorial ni calidad del sentimiento.
- Una media de sentimiento <= -0.35 veta una hipótesis alcista; >= +0.35 veta una bajista. Las noticias no crean nuevas hipótesis. Ausencia, fallo o insuficiencia de noticias no se interpreta como neutralidad ni confirmación: el resultado técnico se conserva como hipótesis de investigación sin corroborar.
- Los valores BULLISH y BEARISH representan direcciones experimentales, no órdenes de compra/venta ni autorización para abrir posiciones cortas. WAIT significa no hay hipótesis direccional o fue vetada. La cuenta no se consulta, no hay tamaño de posición, no se envía ninguna orden y no hay notificaciones todavía.
- Las estrategias y umbrales no están calibrados ni validados históricamente; los indicadores diarios no sirven aquí para un sistema intradía. Falta validar calendario de sesiones, ajustes por eventos corporativos, costos, riesgo, restricciones por instrumento, backtesting fuera de muestra y simulación. El sistema no garantiza rentabilidad. El usuario no necesita conectar el teléfono para esta fase.

## Guardar

Después de superar las pruebas y la consulta local:

```bash
cd ~/Proyectos/TradePilot
git status
git add backend/app/strategies backend/tests/test_strategies.py backend/app/main.py LEEME_FASE4_2.md
git commit -m "feat(strategy): implementar motor experimental de estrategias"
git push -u origin feature/strategy-engine
```

No añadir .env ni claves. No se necesita instalar paquetes ni crear credenciales adicionales.
