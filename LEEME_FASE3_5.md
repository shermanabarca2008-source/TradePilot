# TradePilot — Fase 3.5: MarketNewsAPI

Actualización incremental para fase 3.4. Contiene solo archivos nuevos. No modifica .env, .env.example, main.py ni dependencias. No contiene claves. No ejecuta órdenes.

1. Detener Uvicorn, comprobar rama feature/market-data y árbol limpio. Descomprimir con `unzip -n ~/Descargas/TradePilot_fase3_5_news.zip` desde la raíz del proyecto.
2. Crear cuenta en https://marketnewsapi.com/ y comprobar plan gratuito sin contratar prueba de pago. Añadir `MARKETNEWSAPI_KEY=...` al archivo existente `backend/.env` y `MARKETNEWSAPI_KEY=` a `backend/.env.example`, conservando las variables Twelve Data. `chmod 600 backend/.env`; comprobar `git check-ignore -v backend/.env backend/data/market_news_credits.sqlite3`.
3. Agregar en backend/app/main.py `from app.news.routes import router as news_router` junto a las importaciones y `app.include_router(news_router)` al final. No reemplazar código previo.
4. Desde backend: `~/Proyectos/TradePilot/.venv/bin/python -m pytest -v`. 11 pruebas nuevas; total esperado 42 si se conservan las 31 previas. Se ejecutaron 37 pruebas en reconstrucción local: 26 recuperadas de ZIP anteriores y 11 nuevas. No se accedió a tu repositorio ni se comprobó la API con credenciales reales.
5. Iniciar Uvicorn en 127.0.0.1:8000. Desde otra terminal: `curl -s 'http://127.0.0.1:8000/news/latest?tickers=AAPL,MSFT&limit=5' | python -m json.tool`. Repetir y consultar `/news/local-usage`.

## Diseño
- Cuota local: 40 solicitudes/día UTC, 4/minuto; SQLite independiente, reutiliza RequestGuard de la fase 3.3. Las solicitudes fallidas también se contabilizan. No registra otras aplicaciones que usen la misma cuenta. Caché RAM de 64 entradas y 900 segundos. La clave no se guarda en caché ni en la base de datos; se usa su hash para separar cuentas en memoria.
- GET /news/latest: category stocks, crypto, forex, macro; tickers opcionales solo para stocks (incluye ETF), hasta 15, normalizados; limit 1–30. Se devuelve una sola página, no se pagina automáticamente. No distingue bolsas con el mismo símbolo; noticias por categoría para forex y cripto. No almacena el cuerpo completo de artículos. Devuelve fecha original, fecha de descarga y retraso declarado por el proveedor (null si no consta), titulares, fuentes, enlaces, resumen y sentimiento del titular. No se interpreta sentimiento como probabilidad ni señal de trading. Media descriptiva del lote, no por activo; datos faltantes se marcan unknown. Sin filtro de antigüedad adicional, sin análisis automático ni integración con el escáner todavía. Las consultas son manuales.
- GET /news/local-usage: estadísticas locales; sin petición al proveedor.
- Referencias: https://marketnewsapi.com/docs/news ; https://marketnewsapi.com/docs/authentication ; https://marketnewsapi.com/docs/article-object ; https://marketnewsapi.com/docs/rate-limits .
