# TradePilot — Fase 6.2: bandeja y notificaciones locales Android

## Qué incorpora

- Una campana en el dashboard abre la bandeja de últimos estados de
  propuestas y órdenes del diario local.
- Consulta GET /mobile/v1/notices cada 30 segundos mientras Flutter está
  en primer plano, más actualización manual. Sin red hacia proveedores.
- Avisos de sistema Android por medio de un puente Kotlin/MethodChannel,
  sin dependencias Flutter nuevas, Firebase ni servidor externo.
- Preferencias privadas persistentes: avisos Android (desactivados por
  defecto), propuestas y órdenes. Android debe conceder su permiso y canal.
- Botón de prueba independiente de mercado y de la cuenta Paper.
- La primera respuesta válida se registra como referencia sin avisar
  estados preexistentes. Cada estado semántico tiene una clave estable;
  el teléfono conserva hasta 512 claves y registra las nuevas antes de
  intentar publicar. No reintenta una notificación ya procesada.
- Las propuestas vencidas, revisadas, pausadas o reemplazadas no generan
  avisos de entrada/salida. Los cambios de orden se distinguen de
  ejecuciones confirmadas; una orden incierta no se anuncia como ejecutada.
- Si se detecta conflicto de cuentas, las órdenes se ocultan y no se
  generan avisos automáticos. El endpoint es de lectura del estado; no
  crea ni revisa propuestas ni ejecuta órdenes.

## Límites importantes

Esto es una bandeja de **últimos estados** (20 propuestas + 20 órdenes),
no un flujo durable de todos los eventos. Varias transiciones entre dos
consultas pueden quedar omitidas. Solo anuncia propuestas aún pendientes
y elegibles y órdenes con cambio reciente (hasta 10 minutos). Notifica como
máximo 5 estados nuevos por consulta; los demás siguen en la bandeja.
Se usa reloj del teléfono y servidor con tolerancia de 120 segundos.
La deduplicación local prioriza no repetir: si el almacenamiento falla,
no avisa; si Android rechaza un aviso, no se reintenta automáticamente.
El resultado del sistema significa que Android aceptó la publicación,
no prueba que se haya mostrado o leído. No garantiza seguimiento mientras
la app esté cerrada, bloqueada o sin USB; no es push, ni un mecanismo de
confirmación antes de una orden. No habilita ninguna operación automática.
El módulo ocultará contenido específico en pantalla bloqueada según la
política de privacidad de Android. No se guardan claves API en Android.

## 1. Integrar fase 6.1 y crear rama

Detener servidores y flutter run anteriores. Desde la raíz:

```bash
cd ~/Proyectos/TradePilot
git status
git switch develop
git pull --ff-only origin develop
git merge --no-ff feature/mobile-dashboard -m "merge: integrar dashboard Android"
git push origin develop
git switch -c feature/mobile-notifications
unzip -n ~/Descargas/TradePilot_fase6_2_notifications.zip
```

Ajustar ruta de descargas. No sobrescribir archivos. Ante conflictos,
detenerse. No hay cambios en app/main.py ni en .env.

## 2. Backend y demostración aislada

```bash
cd ~/Proyectos/TradePilot/backend
~/Proyectos/TradePilot/.venv/bin/python -m pytest -v
~/Proyectos/TradePilot/.venv/bin/python -m scripts.demo_mobile_notices
```

Total esperado: 484 pruebas (464 + 20). Se superaron 20 nuevas y 406
anteriores (426 en total con unittest en la copia reconstruida). No se
ejecutó pytest completo del repositorio privado. El demo usa SQLite
temporal, propuestas ficticias y un bróker falso. Debe mostrar
synthetic_demo_only=true, actual_orders_sent=0, provider_network_used=false,
partial_key_stable=true, complete_key_changed=true. No crea datos reales.

Arrancar el nuevo entry point, conservando puerto 8001:

```bash
~/Proyectos/TradePilot/.venv/bin/python -m uvicorn app.mobile_notifications.server:app --host 127.0.0.1 --port 8001 --reload
```

No arrancar el servidor móvil de fase 6.1 a la vez en el mismo puerto.
El servidor principal 8000 se puede dejar apagado salvo para actualización
del estado mediante herramientas previas. No activar ejecución de órdenes.

Desde otra terminal:

```bash
curl -s "http://127.0.0.1:8001/health" | python -m json.tool
curl -s "http://127.0.0.1:8001/mobile/v1/dashboard" | python -m json.tool
curl -s "http://127.0.0.1:8001/mobile/v1/notices" | python -m json.tool
```

Si aún no hay órdenes o propuestas, items=[] y count=0 son correctos.
mobile_read_only=true, provider_network_used=false,
order_execution_enabled=false y live_trading_enabled=false deben mantenerse.
La bandeja no consume cuota de las APIs ni requiere mercado abierto.

## 3. Integración Android local

Desde mobile, ejecutar primero la prueba del instalador y comprobación:

```bash
cd ~/Proyectos/TradePilot/mobile
~/Proyectos/TradePilot/.venv/bin/python tool/notifications/test_install.py
~/Proyectos/TradePilot/.venv/bin/python tool/notifications/install.py
```

Esperado: cinco pruebas del instalador y una lista de archivos previstos.
Si la comprobación es válida, aplicar:

```bash
~/Proyectos/TradePilot/.venv/bin/python tool/notifications/install.py --apply
```

El instalador deduce el package de MainActivity.kt. Solo acepta la
actividad Kotlin estándar de Flutter o su propia versión previamente
integrada; si hay una actividad personalizada, se detiene sin escribir.
Añade el puente TradePilotNotifications.kt, declara POST_NOTIFICATIONS
en src/main/AndroidManifest.xml e incorpora una acción opcional en
dashboard.dart. Conserva la red debug de fase 6.1. Valida los cuatro cambios
antes de escribir. No toca pubspec.yaml, las claves, el archivo main.dart
original o la entrada de fase 6.1. Revisar git diff. Si hay un error,
detenerse y compartir la salida, sin borrar archivos.

Android 13+ requiere POST_NOTIFICATIONS en tiempo de ejecución.
Se solicita solo cuando el usuario toca Solicitar permiso dentro de la
bandeja. En Android anteriores se comprueba el estado de los canales.

Referencias: https://developer.android.com/develop/ui/views/notifications/notification-permission
y https://docs.flutter.dev/platform-integration/platform-channels

## 4. Pruebas Flutter y ejecución

```bash
flutter pub get
flutter analyze
flutter test test/tradepilot_notices_test.dart
flutter test
```

13 pruebas Flutter nuevas (12 de modelos/controlador y 1 de widget).
Se incluyen fixtures sintéticos generados por el backend. Este entorno
no tiene Flutter/Dart ni compilador Kotlin/Android, por lo que el análisis,
la compilación y estas pruebas deben comprobarse en la computadora del
usuario. Todas las pruebas Python del instalador pasaron.

Conectar el teléfono por USB, con depuración habilitada, y ejecutar:

```bash
adb devices
adb reverse tcp:8001 tcp:8001
flutter run -t lib/tradepilot_notifications_main.dart
```

Si hay varios dispositivos, elegir el Infinix con -d ID. Mantener el
servidor del puerto 8001 abierto. Si se desconecta el USB, volver a configurar
el túnel y actualizar. No publicar el servidor ni usar una IP LAN. Sigue
siendo un entorno de desarrollo sin autenticación de aplicaciones y sin
HTTPS; otros procesos locales podrían acceder al puerto durante el túnel.

## 5. Verificación en el teléfono

1. Abrir el dashboard, confirmar las cuatro pantallas previas.
2. Tocar la campana situada junto al icono de actualizar.
3. Confirmar que la bandeja refleja los estados que devuelve curl.
4. Activar Avisos del sistema Android.
5. Tocar Solicitar permiso y seleccionar Permitir en Android. Si no
   aparece el permiso, revisar Ajustes > Aplicaciones > TradePilot
   > Notificaciones; actualizar la bandeja después de concederlo.
6. Dejar habilitado al menos uno de los canales y tocar Probar notificación
   local. Comprobar la barra de notificaciones de Android. El aviso dice
   que es una demostración y no representa una orden. No necesita ninguna
   propuesta ni mercado abierto.
7. Cambiar preferencias, cerrar y reabrir la app: deben conservarse.
8. Si hay propuestas genuinas o cambios de estados Paper mientras está
   abierta la app, actualizar la bandeja o esperar hasta la siguiente
   consulta. No forzar operaciones para probar. Repetir consulta no debe
   generar el mismo aviso de estado.

Al terminar, salir de flutter run con q, detener Uvicorn con Ctrl+C
y retirar el túnel:

```bash
adb reverse --remove tcp:8001
```

## 6. Publicar

Solo después de las pruebas y la verificación real en Android:

```bash
cd ~/Proyectos/TradePilot
git status
git add backend/app/mobile_notifications backend/scripts/demo_mobile_notices.py backend/tests/test_mobile_notices.py mobile/lib/tradepilot/alerts mobile/lib/tradepilot/dashboard.dart mobile/lib/tradepilot_notifications_main.dart mobile/test/tradepilot_notices_test.dart mobile/test/fixtures/mobile_notices_*.json mobile/tool/notifications mobile/android/app/src/main/AndroidManifest.xml mobile/android/app/src/main/kotlin
git diff --cached --stat
git diff --cached --check
git commit -m "feat(mobile): incorporar bandeja y notificaciones locales paper"
git push -u origin feature/mobile-notifications
```

Verificar que no se incluyan archivos accidentales, .env, SQLite, claves,
APKs ni __pycache__. Si se ejecutaron pruebas del instalador, Git normalmente
ignora __pycache__/ por el .gitignore de TradePilot.
