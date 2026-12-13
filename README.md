# TradePilot — Fase 2

Base de desarrollo para una aplicación Android personal de análisis y simulación de trading. Esta versión no consulta mercados, no envía notificaciones y no tiene capacidad para ejecutar órdenes reales ni simuladas. Los $300 son un parámetro de configuración, no un saldo conectado a un bróker.

## Inicio local (Linux, Python 3.11 o posterior)

Desde la raíz del proyecto:

```sh
python -m venv .venv
.venv/bin/python -m pip install -r backend/requirements-dev.txt
cd backend
../.venv/bin/python -m pytest -q
../.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

Abrir http://127.0.0.1:8000/docs o http://127.0.0.1:8000/config. El servicio escucha solo en el equipo local; aún no incluye autenticación y no debe exponerse a Internet.

## Repositorio local

Desde la raíz (no dentro de backend):

```sh
git init -b main
git add .
git status
git commit -m "chore: inicializar TradePilot en modo simulacion"
```

Crear un repositorio privado y vacío en GitHub si se desea sincronizarlo. No subir claves, informes de cartera ni datos privados. El código móvil se generará cuando Flutter y el SDK Android estén configurados. Ver `docs/alcance.md`.
