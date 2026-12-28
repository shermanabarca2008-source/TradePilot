# TradePilot — Fase 6.1: conectar Android con el backend local

## Alcance

Aplicación Flutter de cuatro pantallas: Inicio (cartera, resultado FIFO y
curva de equity), Propuestas, Órdenes y Riesgo. Se consulta la última
información guardada; **no se actualizan los datos del proveedor desde el
teléfono**, no se aprueban propuestas y no se envían órdenes, notificaciones
push o instrucciones de compra/venta. Sin claves en Android, nuevas
dependencias, gastos ni servicio expuesto a internet.

El servidor dedicado de lectura escucha exclusivamente en 127.0.0.1:8001.
Usa la misma SQLite que el backend de fase 5.5. La cartera, ventas y órdenes
se leen en una transacción coherente. Si la cuenta no coincide, se ocultan.
El listado de propuestas aplica únicamente su expiración/pausa normal
del diario anterior; no crea propuestas ni autoriza ejecuciones. El
servidor tiene únicamente GET /health y GET /mobile/v1/dashboard; no incluye
routers originales ni documentación interactiva. No realiza llamadas de
red a Alpaca, Twelve Data o MarketNewsAPI. El cliente usa exclusivamente
la URL fija local, sin redirecciones, sin proxy, con timeout y límite de tamaño.
La actualización manual de rendimiento sigue en la API habitual del puerto 8000.

**Limitación de seguridad:** es un entorno de desarrollo personal por USB,
sin autenticación de aplicaciones ni HTTPS. Otras aplicaciones del teléfono
podrían alcanzar su puerto loopback mientras existe adb reverse. Usar solo
un teléfono de confianza, retirar el túnel al terminar y no publicar este
servidor en una LAN o internet. Se permite HTTP al loopback solo en debug;
la app no admite la carga en builds de producción. En fases posteriores
se incorporará autenticación, transporte seguro y notificaciones.

## 1. Integrar fase 5.5

En el repositorio del usuario (después de las 444 pruebas y el push ya confirmados):

```bash
cd ~/Proyectos/TradePilot
git status
git switch develop
git pull --ff-only origin develop
git merge --no-ff feature/paper-performance -m "merge: integrar evaluacion de rendimiento paper"
git push origin develop
git switch -c feature/mobile-dashboard
unzip -n ~/Descargas/TradePilot_fase6_1_mobile.zip
```

Ajusta la ruta del ZIP si está en otro directorio. Detenerse ante conflictos.
No se reemplaza app/main.py, lib/main.dart, pubspec.yaml ni el test anterior.
La nueva entrada Flutter es lib/tradepilot_main.dart y se elige con -t;
se preservan el código original y la identidad de aplicación ya instalada.
No hay que ejecutar flutter create otra vez.

## 2. Backend: pruebas y servidor móvil

```bash
cd ~/Proyectos/TradePilot/backend
~/Proyectos/TradePilot/.venv/bin/python -m pytest -v
```

Total esperado: 464 pruebas (444 + 20). Pasaron las 20 nuevas y otras 386
anteriores en la copia reconstruida (406 pruebas con unittest). No se
ejecutó el pytest completo del repositorio privado.

Iniciar el servidor dedicado, NO agregar un router a app/main.py:

```bash
~/Proyectos/TradePilot/.venv/bin/python -m uvicorn app.mobile_dashboard.server:app --host 127.0.0.1 --port 8001 --reload
```

Desde otra terminal:

```bash
curl -s "http://127.0.0.1:8001/health" | python -m json.tool
curl -s "http://127.0.0.1:8001/mobile/v1/dashboard" | python -m json.tool
```

Resultado esperado en health: service=tradepilot_mobile, mode=paper,
mobile_read_only=true. Dashboard también debe indicar
order_execution_enabled=false, live_trading_enabled=false y
provider_network_used=false. Los datos dependen de tu SQLite.
Si aparece 503, no borres el diario: revisa pytest y comparte el error.
El puerto 8001 no sirve /docs ni las rutas anteriores, deliberadamente.

## 3. Android: configuración de red debug

El ZIP añade el fichero:

mobile/android/app/src/debug/res/xml/tradepilot_network_security.xml

Abrir **mobile/android/app/src/debug/AndroidManifest.xml**, que normalmente
ya contiene el permiso INTERNET. Añadir el elemento application dentro del
elemento manifest, si todavía no existe:

```xml
<manifest xmlns:android="http://schemas.android.com/apk/res/android">
    <uses-permission android:name="android.permission.INTERNET"/>
    <application android:networkSecurityConfig="@xml/tradepilot_network_security" />
</manifest>
```

Si el archivo contiene otros elementos, conservarlos. Si ya existe
application, agregar únicamente android:networkSecurityConfig al mismo
elemento. No crear dos elementos application ni duplicar atributos.
Si ya existe un networkSecurityConfig personalizado, revisar antes
de reemplazarlo. No editar src/main ni src/release para permitir HTTP.
La configuración de este ZIP limita texto claro a localhost/127.0.0.1.

## 4. Flutter: comprobar antes de instalar

```bash
cd ~/Proyectos/TradePilot/mobile
flutter pub get
flutter analyze
flutter test test/tradepilot_dashboard_test.dart
flutter test
```

Hay 11 pruebas nuevas de Flutter (7 de modelo y 4 de widgets). Usan dos
fixtures JSON sintéticos, generados con el servidor Python anterior y
SQLite temporal. Mantener además el test anterior. El entorno de
desarrollo de la actualización no dispone de Flutter/Dart, por lo que
compilación, análisis y pruebas Flutter deben verificarse en esta computadora.
No se garantiza que la primera compilación no requiera ajustes.

## 5. Conectar por USB

Con el servidor móvil en ejecución, conectar el teléfono con un cable
de datos, activar depuración USB si no está activa y aceptar el equipo
de confianza. Desde otra terminal:

```bash
adb devices
adb reverse tcp:8001 tcp:8001
adb reverse --list
flutter devices
```

Si adb no está en PATH, usar el que ya instalaste en el SDK:

```bash
~/Android/Sdk/platform-tools/adb devices
~/Android/Sdk/platform-tools/adb reverse tcp:8001 tcp:8001
```

Si adb encuentra más de un dispositivo, elegir el teléfono:
adb -s ID_DEL_TELEFONO reverse tcp:8001 tcp:8001. No copiar el ID aquí.

Desde mobile:

```bash
flutter run -t lib/tradepilot_main.dart
```

Si Flutter pregunta por dispositivo, seleccionar Android/Infinix, no Linux.
Si hay varios dispositivos puede usarse flutter run -d ID -t lib/tradepilot_main.dart.
Por tratarse de una entrada distinta, no usar solo flutter run en esta fase.
El APK debug actualizará el mismo paquete de la instalación anterior si
la configuración Android y la firma debug coinciden.

En el teléfono: Inicio, Propuestas, Órdenes, Riesgo. Usar icono de actualizar
o deslizar hacia abajo. No interpretar N/D como $0, ni el patrimonio como
rentabilidad. El balance puede estar desactualizado: se muestra la fecha
del último informe de la fase 5.5. Sin conexión, se retiran los datos al
fallar una consulta y se puede reintentar. No hay polling automático.

## 6. Actualizar la cartera (si es necesario)

Sin detener el puerto 8001, iniciar el anterior backend en otra terminal:

```bash
cd ~/Proyectos/TradePilot/backend
~/Proyectos/TradePilot/.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

En una terminal adicional, ejecutar la consulta habitual:

```bash
curl -s -X POST "http://127.0.0.1:8000/paper/performance/refresh" | python -m json.tool
```

Solo si devuelve SNAPSHOT_SAVED, volver a la app y pulsar actualizar.
Esto consume presupuesto local del módulo Paper; las actualizaciones
de la pantalla no consumen llamadas al proveedor. No hace falta que abra
el mercado. No habilitar el envío de órdenes y no utilizar XTB.

Cuando termines, salir de flutter run con q, detener servidores con Ctrl+C,
y retirar el túnel:

```bash
adb reverse --remove tcp:8001
```

Sin el cable/túnel y servidor activos, el móvil no podrá consultar el
backend. No es una aplicación autónoma 24/7 todavía.

Referencias: https://developer.android.com/develop/ui/views/layout/webapps/access-local-server
y https://docs.flutter.dev/release/breaking-changes/network-policy-ios-android

## 7. Commit y push

Solo después de superar pruebas y revisar la app del teléfono:

```bash
cd ~/Proyectos/TradePilot
git status
git add backend/app/mobile_dashboard backend/tests/test_mobile_dashboard.py mobile/lib/tradepilot mobile/lib/tradepilot_main.dart mobile/test/tradepilot_dashboard_test.dart mobile/test/fixtures/mobile_empty.json mobile/test/fixtures/mobile_sample.json mobile/android/app/src/debug/AndroidManifest.xml mobile/android/app/src/debug/res/xml/tradepilot_network_security.xml LEEME_FASE6_1.md
git diff --cached --stat
git commit -m "feat(mobile): conectar dashboard Android con API paper de lectura"
git push -u origin feature/mobile-dashboard
```

No subir .env, SQLite, claves, APK, ni cambios accidentales en otros archivos.
