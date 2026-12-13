# TradePilot | Fase 3.3

Actualización incremental para el backend de la fase 3.2. Extraer desde la raíz de TradePilot, en la rama feature/market-data. El ZIP no contiene credenciales ni archivos de Flutter, ni cambia main.py, requirements.txt o .gitignore. Se reemplazan solamente dos archivos existentes (twelve_data.py y routes.py), basados en el código de la fase 3.2 compartido en el chat. Revisar los cambios locales antes de extraer. Si ya existe tests/conftest.py con ajustes propios, integrar su fixture en lugar de sobrescribirlo.

## Pruebas
Desde backend: `~/Proyectos/TradePilot/.venv/bin/python -m pytest -v`.
El ZIP aporta nueve pruebas nuevas y una fixture para aislar la caché y cuota en cada prueba. Se esperan 17 pruebas si se mantienen las ocho anteriores. No necesita conexión a Twelve Data para las pruebas.

## Rutas
- `/market/price`, `/market/history`, `/market/usage`: mantienen su interfaz.
- `/market/local-usage`: estadísticas locales, sin solicitud externa.

## Límites y alcance
- Presupuesto local: 6 solicitudes/minuto, 700/día UTC; un crédito reservado por solicitud a los tres endpoints actuales (un símbolo por consulta).
- SQLite persiste el contador; las respuestas se guardan temporalmente en memoria, hasta 256 entradas. Un reinicio limpia la caché, pero conserva el presupuesto local.
- Los intentos fallidos cuentan conservadoramente. No se reintenta automáticamente ni se usa una respuesta expirada como sustituto ante un error.
- El contador local no incluye las peticiones manuales, otros programas o usos anteriores a esta actualización. Los límites del proveedor pueden alcanzarse antes. `/market/usage` consulta su cuenta y su respuesta puede estar almacenada 60 segundos.
- El tiempo de caché no garantiza frescura del dato de origen. Aún falta validar timestamps, precios y sesiones antes de usar datos en estrategias.
- Mantener el servidor en 127.0.0.1 y un único worker durante el desarrollo. No hay autenticación de clientes ni ejecución de operaciones.
- El archivo local `backend/data/twelve_data_credits.sqlite3` no debe subirse a GitHub.
