# TradePilot — Fase 6.4: revisión de propuestas desde Android

Requisito: fase 6.3 completa. La actualización solo añade archivos. No modifica
app/main.py, el AndroidManifest, la base de configuración, otros módulos,
pubspec.yaml ni el módulo de notificaciones existente.

## Alcance y seguridad

- Bandeja de propuestas Paper con filtros y paginación (10 por página).
- Detalle de evidencia histórica, vencimiento, estado e historial de revisión.
- Marcar revisada (ACKNOWLEDGED) o descartar (DISMISSED), con confirmación.
  Marcar revisada significa que se leyó la propuesta. Es el mismo estado que
  utiliza el flujo manual anterior, y puede ser requisito del preflight CLI.
  No constituye la autorización de ejecución. No hay endpoint de enviar,
  cancelar, aprobar o crear una orden del bróker desde el móvil.
- Revisión transaccional en el diario original. El último ID de auditoría
  funciona como versión; se rechaza una versión obsoleta, propuesta vencida,
  reemplazada, pausada o con reserva de envío. La pausa y el vencimiento
  pueden producir las transiciones normales de limpieza del diario, incluso
  al consultar. Descartar no cancela una orden ya enviada. Mantener
  TRADEPILOT_PAPER_SUBMISSION_ENABLED=false durante estas pruebas.
- Se usa el mismo token privado de fase 6.3. Los tres endpoints nuevos
  requieren token. El token se conserva en memoria mientras se abre la
  pantalla. Los endpoints previos de consulta conservan sus restricciones;
  no tienen autenticación nueva. Usar solo loopback por USB, debug y sin
  exponer el servidor a LAN/internet. No es un despliegue remoto HTTPS.
- La última comprobación de pausa no puede eliminar por completo la carrera
  entre procesos que usan dos bases distintas. Ninguna decisión desde este
  módulo envía una orden. El flujo manual de envío anterior aplica sus
  propias comprobaciones y confirmación.
- No cambia los límites, ninguna preferencia activa automatización, no accede
  a XTB ni realiza solicitudes de mercado, noticias o Alpaca.

## 1. Rama y actualización

Cerrar Flutter, Uvicorn y cualquier monitor o CLI anterior. Dejar la pausa
persistente activa. No cambiar credenciales. Con árbol limpio:

```bash
cd ~/Proyectos/TradePilot
git status
git switch develop
git pull --ff-only origin develop
git merge --no-ff feature/mobile-settings -m "merge: integrar configuracion Paper"
git push origin develop
git switch -c feature/mobile-reviews
unzip -n ~/Descargas/TradePilot_fase6_4_reviews.zip
```

Ajustar la ubicación de la descarga si hace falta. No sobrescribir archivos
personalizados; si hay un conflicto, detenerse.

## 2. Backend y demo sin servidor

```bash
cd ~/Proyectos/TradePilot/backend
~/Proyectos/TradePilot/.venv/bin/python -m pytest -v
~/Proyectos/TradePilot/.venv/bin/python -m scripts.demo_mobile_reviews
```

Esperamos 551 pruebas si tienes exactamente las 520 anteriores más 31 nuevas.
Aquí pasaron las 31 nuevas y las 462 unittest previas disponibles (493).
Pytest no está instalado en este entorno; cuatro módulos anteriores requieren
Pytest y no se ejecutaron aquí. La demo devuelve synthetic_demo=true,
actual_orders_sent=0, provider_network_used=false. En before hay PENDING_REVIEW,
en acknowledged hay ACKNOWLEDGED y en dismissed hay DISMISSED.
El símbolo, los datos y el reloj son ficticios.

## 3. Flutter

```bash
cd ~/Proyectos/TradePilot/mobile
flutter pub get
flutter analyze
flutter test
```

12 pruebas Flutter nuevas (7 de modelos, 5 widgets), con fixtures sintéticas.
No he podido ejecutar Flutter/Dart ni compilar Android en mi entorno sin SDK.

## 4. Demo Android aislada (puede probarse con mercado cerrado)

Terminal 1:

```bash
cd ~/Proyectos/TradePilot/backend
~/Proyectos/TradePilot/.venv/bin/python -m scripts.demo_mobile_reviews --serve
```

Escucha en 127.0.0.1:8002 con su propio token temporal, diario temporal y reloj
fijo. No usa el token ni la BD de la cuenta. No incluye rutas de configuración,
dashboard ni órdenes. No compartir el token DEMO ni capturas que lo muestren.
No abre una sesión con proveedores.

Terminal 2, teléfono USB conectado y autorizado:

```bash
cd ~/Proyectos/TradePilot/mobile
adb devices
adb reverse tcp:8002 tcp:8002
flutter run -t lib/tradepilot_reviews_demo_main.dart
```

1. Introducir exclusivamente el token DEMO mostrado en la terminal local.
2. Ver la propuesta ficticia AAPL. Abrirla y revisar evidencia e historial.
3. Pulsar Marcar revisada, cancelar la confirmación: no cambia el estado.
4. Pulsar Marcar revisada nuevamente y confirmar. Debe aparecer Revisada.
5. Pulsar Descartar propuesta y confirmar. Debe aparecer Descartada y no
   ofrecer ninguna acción adicional. El historial contiene tres registros.
6. Volver al listado y filtrar por Pendiente; deberá estar vacío.
7. Cerrar y reentrar si deseas comprobar que el diario DEMO conserva los
   estados mientras se ejecuta el servidor. Al detenerlo se elimina el diario.
   Reiniciarlo genera una demostración nueva. El reloj fijo solo pertenece a
   la demostración.

Salir de Flutter con q, parar la demo con Ctrl+C y quitar el túnel:

```bash
adb reverse --remove tcp:8002
```

## 5. Nueva app normal

Mantener el entorno de ejecución Paper deshabilitado y la pausa activa.

Terminal backend:

```bash
cd ~/Proyectos/TradePilot/backend
~/Proyectos/TradePilot/.venv/bin/python -m uvicorn app.mobile_reviews.server:app --host 127.0.0.1 --port 8001 --reload
```

En una segunda terminal:

```bash
curl -s "http://127.0.0.1:8001/health" | python -m json.tool
curl -s -o /dev/null -w "%{http_code}\n" "http://127.0.0.1:8001/mobile/v1/reviews"
```

Se espera 401 en la segunda consulta porque falta el token.
No exponer el servidor en 0.0.0.0.

```bash
cd ~/Proyectos/TradePilot/mobile
adb reverse tcp:8001 tcp:8001
flutter run -t lib/tradepilot_reviews_main.dart
```

La nueva entrada recupera las cuatro pantallas, campana y engranaje anteriores,
y añade el icono Revisar propuestas. Con el token local de fase 6.3 se puede
consultar el historial real Paper del diario. Si no recuerdas el token, utiliza
desde backend el script de la fase anterior:

```bash
~/Proyectos/TradePilot/.venv/bin/python -m scripts.init_mobile_settings --show-token
```

No se reinicia la configuración. No usar el token de la demo aquí.
Si ves una bandeja vacía o propuestas vencidas/canceladas por pausa es normal.
No es necesario reanudar, crear propuestas o enviar órdenes para completar la
fase. Ya se verificaron las acciones mediante la demo. Verifica que la
configuración y notificaciones previas siguen accesibles.
Dejar la pausa efectiva activa. Concluye saliendo de flutter run y Uvicorn,
y retirando adb reverse tcp:8001 cuando no se necesite.

## 6. Commit y push

```bash
cd ~/Proyectos/TradePilot
git status
git add backend/app/mobile_reviews backend/scripts/demo_mobile_reviews.py backend/tests/test_mobile_reviews.py mobile/lib/tradepilot/reviews mobile/lib/tradepilot_reviews_main.dart mobile/lib/tradepilot_reviews_demo_main.dart mobile/test/tradepilot_reviews_test.dart mobile/test/fixtures/mobile_reviews_*.json LEEME_FASE6_4.md
git diff --cached --stat
git diff --cached --check
git commit -m "feat(mobile): revisar propuestas Paper desde Android"
git push -u origin feature/mobile-reviews
```

No añadir .env, SQLite, claves, builds o APK. El ZIP no contiene ninguno.
