# TradePilot — Fase 3.4, Market Scanner

Requiere la actualización de caché de la fase 3.3. No modifica archivos existentes al extraer (salvo si ya creaste los archivos nuevos). No incluye credenciales ni dependencias adicionales. No ejecuta operaciones.

1. Guarda los cambios anteriores en Git y detén Uvicorn.
2. Extrae el ZIP en la raíz de TradePilot, sin sobrescribir archivos propios.
3. En `backend/app/main.py`, añade junto a las importaciones:

```python
from app.market_data.scanner_routes import router as scanner_router
```

Al final del archivo, añade (una sola vez):

```python
app.include_router(scanner_router)
```

4. Desde `backend`, ejecuta `~/Proyectos/TradePilot/.venv/bin/python -m pytest -v`. En la reconstrucción local se superaron 31 pruebas (17 previas + 14 nuevas). No se consultó la API real en las pruebas.
5. Inicia Uvicorn en 127.0.0.1:8000 y prueba desde otra terminal:

```bash
curl -s http://127.0.0.1:8000/market/scanner/catalog | python -m json.tool
curl -s -X POST 'http://127.0.0.1:8000/market/scanner/scan?batch_size=3' | python -m json.tool
curl -s http://127.0.0.1:8000/market/scanner/selected | python -m json.tool
curl -s http://127.0.0.1:8000/market/local-usage | python -m json.tool
```

## Comportamiento

Catálogo fijo de 50 candidatos (20 acciones, 10 ETF, 10 pares de divisas, 10 pares cripto), clasificación dinámica de los candidatos ya evaluados. Hasta cinco peticiones de historial de 30 velas diarias por lote, mediante el cliente de fase 3.3. Si no hay presupuesto o hay indisponibilidad/timeout, se pausa sin avanzar el cursor del activo pendiente; las respuestas de error no generan puntuación. No hay bucle automático ni scheduler. Los resultados y el cursor se guardan en RAM, se reinician con el servidor y caducan a las 24 h o al superar la regla de antigüedad. El contador de créditos existente permanece en SQLite.

Se requieren al menos 21 velas anteriores a la fecha UTC actual; se comprueban duplicados, coherencia OHLC, valores positivos finitos, fechas y metadatos. La regla de frescura aproximada permite hasta 4 días naturales entre velas o desde la última vela para acciones/ETF/forex y 2 para cripto. No es un calendario de bolsas ni verifica que cada vela corresponda a una sesión efectivamente cerrada. Los festivos prolongados pueden causar rechazos. Para acciones/ETF en USD se requiere volumen monetario mediano de al menos 1 millón de USD como aproximación de liquidez histórica, no de liquidez instantánea. No se aplica a forex/cripto. Puntuación experimental: valor absoluto de la suma de los cinco últimos retornos logarítmicos dividido por desviación estándar muestral de 20 retornos diarios por raíz de 5. No implica probabilidad de ganar, dirección de orden, ni señal de compra/venta. Las comparaciones entre mercados son aproximadas. Algunos instrumentos podrían no estar disponibles en el plan y serán rechazados. No exponer el backend a internet: no hay autenticación todavía. No se ha probado contra el repositorio privado ni contra la cuenta real de Twelve Data del usuario.
