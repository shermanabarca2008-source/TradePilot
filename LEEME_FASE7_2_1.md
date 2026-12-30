# TradePilot — Fase 7.2.1: servidor permanente y acceso privado

## Alcance

Se añade un gateway independiente autenticado para consultas locales (dashboard,
avisos, agenda y configuración) y pausa de emergencia. No expone API principal,
Swagger, órdenes, revisión mutable de propuestas, cambios de preferencias ni
reanudación. El envío Paper y real continúa deshabilitado. La reanudación solo
se hace mediante terminal del servidor. No se modifican los archivos anteriores.
La nueva aplicación remota tiene cuatro pantallas de consulta simplificadas;
la aplicación USB anterior sigue disponible mediante su entrypoint original.
No hay push en segundo plano, actualización automática de informes financieros
ni confirmación de vida del worker desde el último ciclo. La app consulta
la última información guardada, no saldos ni precios en tiempo real.
No se garantiza rentabilidad. No se accede ni transfieren activos de XTB.

La migración conserva las bases de cuotas, propuestas, historial y agenda;
no migra tokens. Solo una instalación debe llamar a proveedores. Mantener el
monitor local detenido durante todo el tiempo que funcione el VPS.

## 1. Integración local (PC CachyOS)

Pausa el monitor desde la app/CLI y detén mediante Ctrl+C todos los monitores
y los servidores Uvicorn previos. No ejecutes CLI de envío. Comprueba manualmente
que en backend/.env está TRADEPILOT_PAPER_SUBMISSION_ENABLED=false.
No copies el contenido de .env al chat.

```bash
cd ~/Proyectos/TradePilot
git status
git switch develop
git pull --ff-only origin develop
git merge --no-ff feature/scheduled-monitor -m "merge: integrar monitor programado"
git push origin develop
git switch -c feature/remote-deployment
unzip -n ~/Descargas/TradePilot_fase7_2_1_remote.zip
cd ~/Proyectos/TradePilot/backend
~/Proyectos/TradePilot/.venv/bin/python -m pytest -v
~/Proyectos/TradePilot/.venv/bin/python -m scripts.demo_remote_gateway
```

Esperado: 610 pruebas backend si se parte de las 594 de 7.1 y 16 nuevas.
No hay nuevas dependencias para el gateway, aparte de las ya usadas.
Ejecutar también:
```bash
cd ~/Proyectos/TradePilot/mobile
flutter pub get
flutter analyze
flutter test
```

Verificar que mobile/android/app/src/main/AndroidManifest.xml contiene
<uses-permission android:name="android.permission.INTERNET" /> dentro de
<manifest>, fuera de <application>. No habilitar HTTP remoto ni desactivar
validación TLS. Si ya está declarado, no duplicar. En esta fase no hace falta
modificar app/main.py ni el entrypoint existente.

Prueba local opcional antes de contratar VPS (mantiene pausa):
```bash
cd ~/Proyectos/TradePilot/backend
~/Proyectos/TradePilot/.venv/bin/python -m scripts.remote_admin init
~/Proyectos/TradePilot/.venv/bin/python -m uvicorn app.remote_gateway.server:app --host 127.0.0.1 --port 8001 --no-proxy-headers --no-access-log
```
En segunda terminal:
```bash
curl -i http://127.0.0.1:8001/health
```
Esperado 401. Para comprobación autenticada (no copiar token a chat), ejecutar
desde backend con Python; el token se lee dentro del proceso, no aparece
en el comando ni en la salida:
```bash
~/Proyectos/TradePilot/.venv/bin/python -c "from app.remote_gateway.server import TOKEN_PATH; from app.mobile_settings.auth import TokenFile; import urllib.request; r=urllib.request.Request('http://127.0.0.1:8001/health',headers={'Authorization':'Bearer '+TokenFile(TOKEN_PATH).read()}); print(urllib.request.urlopen(r).read().decode())"
```
Detener Uvicorn. El cliente Android remoto requiere dominio HTTPS de Tailscale;
no intenta acceder al puerto HTTP local.

```bash
cd ~/Proyectos/TradePilot
git add backend/app/remote_gateway backend/scripts/remote_admin.py backend/scripts/export_deploy_state.py backend/scripts/demo_remote_gateway.py backend/tests/test_remote_gateway.py mobile/lib/tradepilot/remote mobile/lib/tradepilot_remote_main.dart mobile/test/tradepilot_remote_test.dart deploy LEEME_FASE7_2_1.md
git diff --cached --stat
git status
git commit -m "feat(deploy): gateway privado y servicios Paper permanentes"
git push -u origin feature/remote-deployment
```
Si fue necesario añadir INTERNET, incluir explícitamente ese AndroidManifest.xml
en el commit. Nunca subir .env, tokens, snapshots ni bases de datos.
No integrar en develop hasta validar el VPS y Android.

## 2. Servidor (solo después de pruebas y decisión del usuario)

Recomendación: DigitalOcean Basic Regular Ubuntu 24.04 LTS, 1 vCPU, 1 GiB
($6/mes antes de impuestos y extras); ampliar a 2 GiB ($12) si resulta
insuficiente y mantener presupuesto de $25 incluyendo APIs. Verificar el precio
actual en https://www.digitalocean.com/pricing/droplets y no contratar add-ons
no deseados. La VM sigue generando costo mientras está aprovisionada.
Usar cuenta personal Tailscale gratuita: https://tailscale.com/pricing.
No hemos creado ni contratado ningún recurso. Si el usuario prefiere otro VPS
Linux compatible, adaptar la guía. No utilizar un hosting efímero para SQLite.

Crear Droplet con clave pública SSH (no la privada), firewall de DigitalOcean
que permita TCP 22 solo desde tu IP administrativa, sin abrir 8000, 8001,
ni 443 públicos; permitir salida HTTPS/DNS para proveedores y Tailscale.
Verificar huella SSH con la consola del proveedor al conectar. Crear VM nueva,
no sobreescribir una instalación existente. Habilitar MFA en cuentas.
Mantener un medio de recuperación por consola para evitar perder SSH.

### Preparar Ubuntu
En consola SSH administrativa (root de VM recién creada):
```bash
apt update
apt upgrade -y
apt install -y python3-venv python3-pip unzip sqlite3 curl
adduser --disabled-password --gecos "" tradepilot
install -d -m 700 -o tradepilot -g tradepilot /home/tradepilot/.ssh
install -m 600 -o tradepilot -g tradepilot /root/.ssh/authorized_keys /home/tradepilot/.ssh/authorized_keys
```
Si root no tiene authorized_keys, detener y preparar la clave pública mediante la
consola del proveedor. No copiar claves privadas ni usar contraseñas SSH.
Verificar que `ssh tradepilot@IP_DEL_VPS` funciona desde tu PC.
Administración de systemd y Tailscale se hace desde sesión root separada.
Comprobar que el acceso SSH por contraseña esté deshabilitado; no cambiar la
configuración de acceso sin verificar primero otra sesión y el acceso por consola.

Instalar Tailscale siguiendo https://tailscale.com/docs/install/linux
(usando repositorio apt oficial o instalador oficial tras revisarlo):
```bash
curl -fsSL https://tailscale.com/install.sh -o /tmp/tailscale-install.sh
less /tmp/tailscale-install.sh
sh /tmp/tailscale-install.sh
tailscale up --hostname=tradepilot
```
Completar autorización en la cuenta personal. Habilitar MagicDNS/HTTPS en
panel Tailscale si lo requiere. No compartir el tailnet; comprobar dispositivos
autorizados y reglas de acceso. No usar Funnel.

### Migrar código y datos (PC)

Antes de migrar verifica en Alpaca Paper que no hay órdenes abiertas o estados
de envío inciertos. Si hay, concilia primero; no canceles automáticamente ni
crees órdenes nuevas por esta guía. El monitor local debe estar detenido,
el estado de pausa confirmado. Cerrar otros scripts que escriben las bases;
ningún otro host debe utilizar las mismas claves para el monitor.

```bash
cd ~/Proyectos/TradePilot/backend
~/Proyectos/TradePilot/.venv/bin/python -m scripts.remote_admin pause
~/Proyectos/TradePilot/.venv/bin/python -m scripts.export_deploy_state ~/TradePilot_estado_721
cd ~/Proyectos/TradePilot
git status
git ls-files
git archive --format=tar.gz --output="$HOME/TradePilot_codigo_721.tar.gz" HEAD
```
Revisar git ls-files ANTES de archivar: no debe contener .env real, bases ni tokens.
El exportador no sobrescribe un directorio existente y usa backup SQLite,
no copia WAL a mano. Conservar el respaldo en un lugar privado (permisos 700).
Si algún comando falla, detenerse. No borrar bases para resolver errores.

Sustituye IP_DEL_VPS por la IP real, sin publicar en el chat credenciales.
```bash
scp ~/TradePilot_codigo_721.tar.gz tradepilot@IP_DEL_VPS:
scp -r ~/TradePilot_estado_721 tradepilot@IP_DEL_VPS:
scp ~/Proyectos/TradePilot/backend/.env tradepilot@IP_DEL_VPS:TradePilot_env_721
```
Transferencia por SSH, no por GitHub ni ChatGPT. En sesión del usuario
`tradepilot` del VPS, crear directorios nuevos; si ya existen, detenerse:
```bash
umask 077
mkdir ~/TradePilot
tar -xzf ~/TradePilot_codigo_721.tar.gz -C ~/TradePilot
cd ~/TradePilot
python3 -m venv .venv
.venv/bin/python -m pip install -r backend/requirements-dev.txt
mkdir ~/TradePilot_test_721
tar -xzf ~/TradePilot_codigo_721.tar.gz -C ~/TradePilot_test_721
cd ~/TradePilot_test_721/backend
~/TradePilot/.venv/bin/python -m pytest -v
```
Si faltara python-dotenv u otra dependencia, verificar el requirements.txt
de tu proyecto (no instalar versiones improvisadas). Si falla por Python
3.12, revisar compatibilidad en lugar de forzar versiones o saltar pruebas.
El entorno de pruebas del servidor es independiente de tu PC y no contiene
datos ni credenciales migrados. Solo si pasa las pruebas, instalar el respaldo
en la instalación final (no en TradePilot_test_721):
```bash
cd ~/TradePilot
mkdir -p backend/data
chmod 700 backend/data
ls -la backend/data
```
Debe estar vacío (o contener solo .gitkeep). Si hay alguna base, detenerse;
no mezclar datos ni sobrescribir una base existente.
```bash
cp -n ~/TradePilot_estado_721/*.sqlite3 backend/data/
install -m 600 ~/TradePilot_env_721 backend/.env
```
No ejecutar pytest contra la instalación migrada; usar TradePilot_test_721.

### Configurar HTTPS privado y servicios

En sesión root:
```bash
tailscale serve --bg http://127.0.0.1:8001
tailscale serve status
tailscale funnel status
```
Autorizar HTTPS si aparece solicitud. Debe mostrar acceso dentro de tu tailnet,
no público. Si Funnel está configurado, detener y revisar antes de continuar.
Anota el hostname exacto sin https://, puerto ni barra; ejemplo ficticio
tradepilot.mi-red.ts.net. No utilizar ese ejemplo literalmente.
El nombre puede aparecer en registros públicos de transparencia de certificados;
no incluir datos personales en el hostname.

En sesión tradepilot, editar `~/TradePilot/backend/.env` con nano. Mantener
TRADEPILOT_PAPER_SUBMISSION_ENABLED=false; añadir una única línea
TRADEPILOT_REMOTE_HOST=HOST_REAL_TS_NET (sustituir por nombre real). La variable
TRADEPILOT_RISK_PAUSED, si existe, debe quedarse true durante comprobación si
ya estaba true; no cambiarla para saltar la pausa.

```bash
cd ~/TradePilot/backend
../.venv/bin/python -m scripts.remote_admin init
../.venv/bin/python -m scripts.remote_admin check
```
Esto genera un token nuevo, distinto del de USB, con permisos 600 y deja el
estado en pausa. No muestra el token. Los servicios leen .env mediante los
módulos existentes e imponen never-live / envío Paper false en el entorno.
El archivo debe seguir con permisos 600 y propietario tradepilot.
No editar .env mientras los servicios estén activos.

En sesión root:
```bash
install -m 644 /home/tradepilot/TradePilot/deploy/tradepilot-remote.service /etc/systemd/system/
install -m 644 /home/tradepilot/TradePilot/deploy/tradepilot-monitor.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now tradepilot-remote tradepilot-monitor
systemctl status tradepilot-remote tradepilot-monitor --no-pager
ss -lnt
curl -i http://127.0.0.1:8001/health
```
Esperado: servicios activos, 8001 únicamente en 127.0.0.1, HTTP 401 sin token.
El monitor arranca PAUSED; no consume APIs. Los servicios se habilitan al
reiniciar la VM; comprobar después de un reinicio controlado. No ejecutar
app.main vía puerto público. El estado de ciclo no confirma proceso activo:
consultar systemctl status y journalctl en SSH. La unidad monitor no reinicia
automáticamente tras error normal de proveedor; revisar manualmente.

En sesión tradepilot:
```bash
cd ~/TradePilot/backend
../.venv/bin/python -m scripts.remote_admin show-token
```
Leer el token de 64 caracteres en la terminal privada, introducirlo en Android.
No introducir credenciales del bróker ni enviar captura al chat. No se incrusta
token durante compilación ni se guarda en almacenamiento de la aplicación.
Si se pierde/revela, ejecutar `remote_admin rotate-token` en SSH y volver a
iniciar sesión. Control local antiguo no es aceptado por gateway remoto.

## 3. Android (PC y teléfono)

Instala Tailscale en Android desde Google Play
(https://tailscale.com/download/android), accede a la misma cuenta personal,
activa la VPN privada. Comprueba que aparece el servidor. No desactivar otras
protecciones del dispositivo. En tu PC, con el teléfono conectado para instalar
la nueva variante y depuración USB habilitada:

```bash
cd ~/Proyectos/TradePilot/mobile
flutter pub get
flutter analyze
flutter test
flutter run -t lib/tradepilot_remote_main.dart --dart-define=TRADEPILOT_REMOTE_HOST=HOST_REAL_TS_NET
```
El hostname no lleva https://. Ingresa solo el token remoto. Comprueba Inicio,
Propuestas, Avisos y Monitor. El nuevo entrypoint reutiliza modelos y no altera
las pantallas USB. Como la app tiene el mismo applicationId, instalarla
sustituye la variante anterior en el teléfono; para volver a USB ejecutar
el target de fase 6.4. El token permanece en memoria y se pierde al cerrar
el proceso o cerrar sesión. Las notificaciones push se dejan para fase 7.2.2.
La función de notificación de la versión USB no se modifica.

Prueba sin USB y con datos móviles: desconecta cable y WiFi; mantén Tailscale
conectado; pulsa actualizar. Activa pausa para verificar respuesta.
Prueba con Tailscale desconectado: debe fallar el acceso. Reconecta.
Confirma que no hay exposición pública. Nunca publiques el token.
Si la conexión HTTPS falla: comprobar Tailscale, hostname y status.
No desactivar certificados ni usar HTTP. Si Android mantiene la sesión en
memoria, cierra sesión al terminar. La aplicación no verifica continuamente
si el servidor sigue vivo; actualiza bajo demanda.

## 4. Activar monitor de observación (solo después de verificar)

En VPS, desde usuario tradepilot:
```bash
cd ~/TradePilot/backend
../.venv/bin/python -m scripts.remote_admin resume
```
Escribir REANUDAR PAPER solo si quieres retirar pausa persistente.
Si TRADEPILOT_RISK_PAUSED es true, permanece bloqueado incluso después de
reanudar; comprobar configuración por separado. El monitor mantiene cuotas
y horario de 7.1 y no envía órdenes. No reiniciar ni borrar cuotas por mercado
cerrado. El sistema puede no generar propuestas. No se prometen ganancias.

En sesión root:
```bash
journalctl -u tradepilot-monitor -n 30 --no-pager
systemctl status tradepilot-monitor --no-pager
```
Para detener permanentemente: primero activar pausa y luego
`systemctl disable --now tradepilot-monitor tradepilot-remote`;
en caso necesario `tailscale serve reset`. El VPS sigue facturando hasta
eliminarlo según el proveedor. Antes de mover de regreso a PC, exportar de nuevo
con todos los procesos detenidos y pausa persistente; no iniciar la copia vieja
con cuotas/estado desactualizados.

Tras comprobar funcionamiento remota, registrar pruebas en Git y mergear a
develop. Mantener las copias locales y de transferencia seguras, y retirar los
duplicados de credenciales del VPS (TradePilot_env_721) tras confirmar .env
protegido. No dejar archivos de transferencia accesibles a otros usuarios.

## Próximos pasos
7.2.2: notificaciones push con registro de entrega y control de duplicados,
sin ejecutar órdenes por una notificación. Después: observación prolongada
y verificación de riesgo/desempeño Paper. Antes de considerar capital real,
evaluar pérdidas, fallos, gastos y límites; no se garantiza rendimiento.

Referencias oficiales:
- https://www.digitalocean.com/pricing/droplets
- https://tailscale.com/pricing
- https://tailscale.com/docs/install/linux
- https://tailscale.com/docs/features/tailscale-serve
- https://tailscale.com/docs/reference/tailscale-cli/serve
