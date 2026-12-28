"""Integración mínima, comprobable e idempotente para el proyecto Kotlin de fase 6.1."""
from pathlib import Path
import argparse
import re
import sys

def changed_once(source,old,new):
    if new in source:
        if source.count(new)!=1:
            raise ValueError('Integración parcialmente duplicada; revisar dashboard.dart.')
        return source
    if source.count(old)!=1:
        raise ValueError('dashboard.dart no coincide con la fase 6.1; revisar manualmente.')
    return source.replace(old,new,1)

def dashboard(source):
    source=changed_once(source,
        'const TradePilotDashboardApp({super.key, required this.load});\n\n  final Future<DashboardSnapshot> Function() load;',
        'const TradePilotDashboardApp({super.key, required this.load, this.noticesAction});\n\n  final Future<DashboardSnapshot> Function() load;\n  final Widget? noticesAction;')
    source=changed_once(source,'home: _DashboardScreen(load: load),',
        'home: _DashboardScreen(load: load, noticesAction: noticesAction),')
    source=changed_once(source,
        'const _DashboardScreen({required this.load});\n  final Future<DashboardSnapshot> Function() load;',
        'const _DashboardScreen({required this.load, this.noticesAction});\n  final Future<DashboardSnapshot> Function() load;\n  final Widget? noticesAction;')
    return changed_once(source,"        actions: [\n          IconButton(",
        "        actions: [\n          if (widget.noticesAction != null) widget.noticesAction!,\n          IconButton(")

def build_plan(mobile):
    root=mobile/'android/app/src/main'
    candidates=list(root.glob('kotlin/**/MainActivity.kt'))
    if len(candidates)!=1:
        raise ValueError('Se necesita un único MainActivity.kt estándar. No se modifica nada.')
    activity=candidates[0]
    raw=activity.read_text()
    package=re.search(r'^package ([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)\s*$',raw,re.M)
    if package is None:
        raise ValueError('Package Kotlin no encontrado.')
    pkg=package.group(1)
    integrated=f'''package {pkg}

import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine

class MainActivity : FlutterActivity() {{
    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {{
        super.configureFlutterEngine(flutterEngine)
        TradePilotNotifications(this).attach(flutterEngine)
    }}
}}
'''
    plain=rf'\s*package\s+{re.escape(pkg)}\s+import\s+io\.flutter\.embedding\.android\.FlutterActivity\s+class\s+MainActivity\s*:\s*FlutterActivity\s*\(\s*\)\s*(?:\{{\s*\}})?\s*'
    if raw!=integrated and not re.fullmatch(plain,raw):
        raise ValueError('MainActivity personalizado: no se sobrescribe. Enviar su contenido sin claves.')
    bridge=activity.with_name('TradePilotNotifications.kt')
    template=(mobile/'tool/notifications/TradePilotNotifications.kt.template').read_text()
    bridge_source=template.replace('__PACKAGE__',pkg)
    if bridge.exists() and bridge.read_text()!=bridge_source:
        raise ValueError('Ya existe un bridge diferente. No se sobrescribe.')
    manifest=root/'AndroidManifest.xml'
    xml=manifest.read_text()
    if 'android.permission.POST_NOTIFICATIONS' not in xml:
        tag=re.search(r'<manifest(?:\s[^>]*?)?>',xml,re.S)
        if tag is None or 'xmlns:android=' not in tag.group():
            raise ValueError('Manifest inesperado; no se modifica.')
        xml=xml[:tag.end()]+'\n    <uses-permission android:name="android.permission.POST_NOTIFICATIONS" />'+xml[tag.end():]
    else:
        if not re.search(r'<uses-permission\b[^>]*android:name\s*=\s*["\']android\.permission\.POST_NOTIFICATIONS["\']',xml):
            raise ValueError('Declaración de permiso personalizada; revisar.')
    dash=mobile/'lib/tradepilot/dashboard.dart'
    return [(activity,integrated),(bridge,bridge_source),(manifest,xml),(dash,dashboard(dash.read_text()))]

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--apply',action='store_true',help='aplicar los cambios después de validarlos')
    args=parser.parse_args()
    mobile=Path(__file__).resolve().parents[2]
    try:
        plan=build_plan(mobile)
    except (OSError,ValueError) as exc:
        print(f'NO INSTALADO: {exc}',file=sys.stderr)
        return 1
    for path,contents in plan:
        different=not path.exists() or path.read_text()!=contents
        print(('CAMBIO: ' if different else 'OK: ')+str(path.relative_to(mobile)))
        if args.apply and different:
            path.write_text(contents)
    print('Instalación aplicada.' if args.apply else 'Comprobación válida; usa --apply para instalar.')
    return 0

if __name__=='__main__':
    sys.exit(main())
