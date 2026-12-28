# TradePilot — fase 6.3: configuración local y pausa persistente Paper

Requiere completar la fase 6.2. Esta actualización conserva las cuatro pantallas
y las notificaciones anteriores. No sustituye main.dart ni app/main.py.

## Qué cambia y qué no

- Configuración autenticada en la pantalla de engranaje.
- Preferencias futuras: confirmación manual (por defecto), ventana de cancelación,
  o automática; capital planificado entero entre 100 y 300 USD, ventana entre
  30 y 300 segundos (60 inicialmente). Ninguna de esas opciones cambia aún la
  estrategia, el límite de riesgo efectivo de 300 USD ni autoriza órdenes.
- Pausa persistente en backend/data/mobile_settings.sqlite3, inicialmente activa.
  Se combina con TRADEPILOT_RISK_PAUSED: cualquiera de las dos pausa el flujo.
  Si falta el estado persistente o es inválido, se bloquea por defecto.
  El control se comparte entre los procesos que usan la versión actualizada.
  La pausa impide nuevas decisiones/órdenes controladas, y se vuelve a comprobar
  antes del POST de envío Paper. No cancela órdenes ya enviadas ni garantiza
  detener una solicitud concurrente que ya pasó la última comprobación.
  Las propuestas pendientes pueden quedar invalidadas por el flujo normal de
  propuestas al detectar la pausa. No reactivar órdenes para comprobar esto.
- El token local es distinto a las claves financieras. Se guarda con permisos
  0600 y se comprueba en cada petición de control. El teléfono lo mantiene en
  memoria durante la pantalla; volver a abrirla requiere reintroducirlo.
- El servidor solo debe escuchar en 127.0.0.1 por USB (debug). Los endpoints GET
  anteriores de dashboard y notificaciones siguen sin autenticación; hay token
  solo para el nuevo control. No es un despliegue remoto protegido por HTTPS.
- Sin servicios de pago, nuevas dependencias, consultas financieras del módulo,
  trading real, órdenes desde Android ni activación automática.
  Sigue vigente el envío Paper manual por CLI de las fases previas, si estuviera
  habilitado, con sus comprobaciones. Para estas pruebas, mantenerlo deshabilitado.

## 1. Rama

Cierra flutter run, Uvicorn y cualquier monitor o CLI de ejecución anterior.
Mantén TRADEPILOT_PAPER_SUBMISSION_ENABLED=false en tu .env.
No modifiques las credenciales financieras ni las bases de datos anteriores.

En la raíz del proyecto, con árbol limpio:

```bash
cd ~/Proyectos/TradePilot
git status
git switch develop
git pull --ff-only origin develop
git merge --no-ff feature/mobile-notifications -m "merge: integrar notificaciones Paper"
git push origin develop
git switch -c feature/mobile-settings
unzip -n ~/Descargas/TradePilot_fase6_3_settings.zip
```

Ajusta la ruta del ZIP si está en otra carpeta. Interrumpe si hay conflictos.
No uses git reset --hard ni sobrescribas archivos personalizados.

## 2. Integrar pausa y ejecutar tests

```bash
cd ~/Proyectos/TradePilot/backend
~/Proyectos/TradePilot/.venv/bin/python -m scripts.install_mobile_settings
```

El instalador comprueba cuatro archivos antes de hacer cambios:
app/risk/policy.py, app/paper_submission/client.py,
app/paper_submission/service.py y tests/conftest.py.
El último aísla la configuración de pruebas de la real.
Si la comprobación no coincide con tu versión, detenerse y compartir el
mensaje de error (sin claves). Si todo es correcto:

```bash
~/Proyectos/TradePilot/.venv/bin/python -m scripts.install_mobile_settings --apply
~/Proyectos/TradePilot/.venv/bin/python -m pytest -v
~/Proyectos/TradePilot/.venv/bin/python -m scripts.demo_mobile_settings
```

Esperado: 520 pruebas pytest si tu rama mantiene las 484 anteriores.
En mi entorno: 36 nuevas pruebas Python pasaron; junto a las 426 anteriores
disponibles, 462 pruebas unittest pasaron. No equivale a haber ejecutado
las 484 previas de tu computadora.

La demostración usa una base temporal, sin claves ni proveedores:
synthetic_demo_only=true, actual_orders_sent=0,
provider_network_used=false, missing_state_blocks=true.
initial.effective_paused=true y resumed.effective_paused=false.
La preferencia automatic nunca activa automation_enabled.

## 3. Preparar control local

```bash
~/Proyectos/TradePilot/.venv/bin/python -m scripts.init_mobile_settings --show-token
```

En la primera inicialización deben aparecer Pausa persistente: True y Revisión: 1.
Verás un token de 64 caracteres. Guárdalo privado. No lo pegues en el chat, no
envíes capturas que lo muestren, no lo uses como argumento de comandos y no lo
subas a GitHub. Repetir este comando no reinicia las preferencias ni la pausa.
Si existe daño en el estado, la inicialización no lo borra ni lo reinicia.

```bash
~/Proyectos/TradePilot/.venv/bin/python -m uvicorn app.mobile_settings.server:app --host 127.0.0.1 --port 8001 --reload
```

Otra terminal:

```bash
curl -s "http://127.0.0.1:8001/health" | python -m json.tool
curl -s -o /dev/null -w "%{http_code}\n" "http://127.0.0.1:8001/mobile/v1/settings"
```

La segunda consulta debe devolver 401: no tiene token.
El dashboard y la bandeja del servidor móvil siguen disponibles.
No uses --host 0.0.0.0.

## 4. Teléfono

```bash
cd ~/Proyectos/TradePilot/mobile
flutter pub get
flutter analyze
flutter test
adb devices
adb reverse tcp:8001 tcp:8001
flutter run -t lib/tradepilot_settings_main.dart
```

Hay diez pruebas Flutter nuevas (seis de modelos y cuatro de widgets).
Se incluyen fixtures sintéticos. No he podido ejecutar flutter analyze,
flutter test ni la compilación Android en mi entorno sin SDK Flutter.

Conecta el teléfono mediante USB y comprueba:

1. Dashboard y campana de notificaciones siguen disponibles.
2. Engranaje → Configuración Paper → Token local → Conectar configuración.
3. Pausa efectiva: PAUSADO. Preferencias iniciales: confirmación manual, 300 USD,
   60 segundos (si es la primera inicialización).
4. Selecciona ventana de cancelación, cambia el capital planificado a 200 y la
   ventana a 90 y guarda. El límite efectivo sigue siendo 300 USD.
5. Cierra la pantalla, vuelve a entrar y vuelve a introducir el token: las
   preferencias deben conservarse.
6. Si no hay CLI de ejecución ni monitores en marcha y el envío Paper sigue
   deshabilitado, toca Reanudar análisis y confirma. Si el entorno no impone
   pausa, el estado pasa a Sin pausa efectiva. Si la impone, debe seguir pausado.
7. Toca Activar pausa para terminar en estado seguro.
8. Verifica Preferencias de notificaciones; conserva el módulo anterior.

Puedes comprobar la pausa en el backend por otra terminal mediante:

```bash
curl -s "http://127.0.0.1:8001/mobile/v1/dashboard" | python -m json.tool
```

Busca risk_policy.paused. Si hay un error de lectura del diario previo,
revisa el estado desde la pantalla de configuración y el endpoint /risk/policy
del backend principal actualizado (si está en marcha).
No necesitas que el mercado esté abierto ni una propuesta real para probar.

Para revocar el token anterior, en backend ejecuta
`~/Proyectos/TradePilot/.venv/bin/python -m scripts.init_mobile_settings --rotate-token --show-token`.
Vuelve a autenticar en el teléfono con el token nuevo. Al terminar, deja la
pausa activa, sal de flutter run con q, detén Uvicorn con Ctrl+C y retira el túnel:

```bash
adb reverse --remove tcp:8001
```

## 5. Commit y push

Solo después de superar tus pruebas:

```bash
cd ~/Proyectos/TradePilot
git status
git add backend/app/mobile_settings backend/app/risk/policy.py backend/app/paper_submission/client.py backend/app/paper_submission/service.py backend/tests/conftest.py backend/tests/test_mobile_settings.py backend/scripts/install_mobile_settings.py backend/scripts/init_mobile_settings.py backend/scripts/demo_mobile_settings.py mobile/lib/tradepilot/settings mobile/lib/tradepilot_settings_main.dart mobile/test/tradepilot_settings_test.dart mobile/test/fixtures/mobile_settings_*.json LEEME_FASE6_3.md
git diff --cached --stat
git diff --cached --check
git commit -m "feat(mobile): guardar preferencias y pausa persistente Paper"
git push -u origin feature/mobile-settings
```

No añadir .env, .key, SQLite, archivos de diario de SQLite, builds ni APK.
Para las siguientes fases, conservar esta pausa y no activar automatización
sin validar el flujo de ejecución, los avisos y sus condiciones de carrera.
