# TradePilot — Fase 4.1: indicadores técnicos

Actualización incremental para la versión de fase 3.6. Solo añade archivos. No modifica el cliente de Twelve Data, las rutas existentes, la integración Alpaca, las credenciales, archivos Flutter ni dependencias. No ejecuta órdenes.

## Instalar

1. Verificar las 58 pruebas previas, consultar posiciones, órdenes y reloj Paper, confirmar funcionamiento de Swagger y guardar los cambios de fase 3.6. Integrar feature/market-data en develop cuando esté lista. Crear feature/technical-indicators desde develop.
2. Detener Uvicorn y extraer el ZIP en la raíz de TradePilot usando unzip -n (no sobreescribe archivos existentes). Si algún archivo ya existe, revisar antes de combinarlo.
3. Agregar a backend/app/main.py, junto a las importaciones:

```python
from app.indicators.routes import router as indicators_router
```

Al final del archivo, después de crear app, registrar una sola vez:

```python
app.include_router(indicators_router)
```

4. Ejecutar desde backend:

```bash
~/Proyectos/TradePilot/.venv/bin/python -m pytest -v
```

Total esperado: 77 pruebas (58 anteriores + 19 nuevas). Se verificaron las 19 nuevas mediante unittest, con respuestas sintéticas y una reconstrucción basada en los ZIP anteriores. No se ejecutó toda la batería antigua porque pytest no estaba instalado en el entorno actual. No se conectó a la cuenta real del usuario ni se verificó su repositorio privado.

5. Iniciar Uvicorn en 127.0.0.1:8000 y consultar desde otra terminal:

```bash
curl -s 'http://127.0.0.1:8000/analysis/indicators?symbol=AAPL&points=5' | python -m json.tool
curl -s 'http://127.0.0.1:8000/market/local-usage' | python -m json.tool
```

## Diseño y límites
- GET /analysis/indicators: symbol debe pertenecer al catálogo existente de 50 candidatos; points 1–60 controla solamente la cantidad de puntos devueltos. Solicita siempre hasta 200 velas diarias mediante el cliente de Twelve Data existente, con orden ascendente y caché de 15 minutos de los históricos diarios; reutiliza el registro de créditos y no consulta indicadores externos.
- Se necesitan 60 velas válidas como mínimo; los resultados exactos de EMA, RSI y ATR dependen de la ventana de inicialización. Los resultados de ventanas aún incompletas son null. Para el último punto se devuelven los indicadores y datos OHLCV, además de la serie de puntos solicitada.
- La validación comprueba metadatos, fecha y duplicados, precios positivos finitos, coherencia OHLC y volumen no negativo cuando existe. Rango numérico admitido: precios de 1e-12 a 1e12, volumen 0 a 1e18. Los indicadores se presentan con redondeo a 10 decimales. Los cálculos no usan la vela de fecha UTC actual; fechas futuras y huecos grandes se rechazan (2 días naturales para cripto, 4 para el resto). Se comprueba todo el historial recibido. Este filtro es aproximado: no verifica calendarios oficiales, horarios, redistribuciones ni ajustes corporativos. Puede rechazar festivos prolongados; no es una garantía de datos en tiempo real.
- SMA20: media de últimos 20 cierres; EMA20/50: alfa 2/(n+1), semilla SMA. RSI14: ganancias y pérdidas suavizadas Wilder con alfa 1/14, RSI=50 si ambos son cero. ATR14: TR máximo de rango de la vela y distancias al cierre anterior, semilla media de 14 TR (primera TR en segunda vela), suavizado Wilder. MACD: EMA12-EMA26, señal EMA9 de la línea MACD, histograma diferencia. Bandas Bollinger: SMA20 +/- 2 desviaciones estándar poblacionales. Volumen relativo: volumen actual dividido por promedio de 20 previos; null si faltan datos o el promedio es cero, y para Forex. Soporte/resistencia20: mínimo de mínimos y máximo de máximos de las 20 velas anteriores, excluyendo la actual; son referencias descriptivas, no niveles validados.
- Cálculos con biblioteca estándar de Python; no se instalan paquetes nuevos. Las salidas no indican compra/venta ni probabilidades de rendimiento. Las operaciones reales y simuladas siguen deshabilitadas en el backend.
- Antes de utilizar resultados para estrategias: validar cálculo con referencia independiente, calendarios y calidad de datos; establecer pruebas fuera de muestra, riesgo, costos, costes de ejecución y simulación. Mantener FastAPI en localhost mientras no tenga autenticación.
