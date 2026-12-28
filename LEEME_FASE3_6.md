# TradePilot — Alpaca Paper, solo lectura

Instalar desde la raiz del repositorio con unzip -n. No sobrescribe archivos existentes.
Agregar a backend/app/main.py, junto con las importaciones:

```python
from app.brokers.routes import router as paper_router
```

Al final, despues de crear app:

```python
app.include_router(paper_router)
```

Agregar ALPACA_PAPER_KEY_ID y ALPACA_PAPER_SECRET_KEY a backend/.env (valores Paper reales) y backend/.env.example (valores vacios). No sustituir las otras claves. No compartir secretos. Reiniciar servidor completo despues de editar .env. Dependencias existentes: httpx, python-dotenv, FastAPI.

Ejecutar pytest desde backend. Las pruebas nuevas simulan las llamadas. Mantener servidor en 127.0.0.1; no exponer sin autenticacion. Rutas GET /broker/paper/account, /positions, /orders y /clock (todas bajo /broker/paper). No hay rutas de escritura. El saldo objetivo no es un limite operativo implementado; el saldo inicial no puede inferirse del saldo actual. Las ordenes se limitan a las 50 mas recientes, no constituyen un historial completo de ejecuciones. El reloj corresponde al mercado estadounidense de acciones, no a cripto. No hay cache ni polling automatico de Alpaca en esta etapa. No usar buying_power como presupuesto disponible de TradePilot; puede incluir margen.
