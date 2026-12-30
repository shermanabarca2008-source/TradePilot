import 'package:flutter/material.dart';

import 'tradepilot/alerts/models.dart';
import 'tradepilot/dashboard.dart' show money, localTime;
import 'tradepilot/models.dart';
import 'tradepilot/remote/api.dart';

void main() => runApp(const RemoteApp());

class RemoteApp extends StatefulWidget {
  const RemoteApp({super.key});
  @override
  State<RemoteApp> createState() => _RemoteAppState();
}

class _RemoteAppState extends State<RemoteApp> {
  RemoteApi? _session;

  @override
  Widget build(BuildContext context) => MaterialApp(
    title: 'TradePilot remoto',
    debugShowCheckedModeBanner: false,
    theme: ThemeData(
      colorScheme: ColorScheme.fromSeed(
        seedColor: const Color(0xff55d9bd),
        brightness: Brightness.dark,
      ),
      useMaterial3: true,
    ),
    home: _session == null
        ? _Login(onLogin: (api) => setState(() => _session = api))
        : _RemoteHome(api: _session!, logout: () => setState(() => _session = null)),
  );
}

class _Login extends StatefulWidget {
  const _Login({required this.onLogin});
  final ValueChanged<RemoteApi> onLogin;
  @override
  State<_Login> createState() => _LoginState();
}

class _LoginState extends State<_Login> {
  static const host = String.fromEnvironment('TRADEPILOT_REMOTE_HOST');
  final _token = TextEditingController();
  bool _busy = false;
  String? _error;

  Future<void> _login() async {
    if (_busy) return;
    setState(() { _busy = true; _error = null; });
    try {
      final api = RemoteApi(host, _token.text.trim());
      await api.dashboard();
      if (!mounted) return;
      _token.clear();
      widget.onLogin(api);
    } catch (e) {
      if (mounted) setState(() => _error = e is DashboardFailure ? e.message : 'No se pudo conectar.');
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  void dispose() {
    _token.clear();
    _token.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => Scaffold(
    appBar: AppBar(title: const Text('TradePilot · Acceso privado')),
    body: SafeArea(child: ListView(
      padding: const EdgeInsets.all(24),
      children: [
        const Icon(Icons.lock_outline, size: 48),
        const SizedBox(height: 20),
        const Text('Paper Trading · Solo simulación', style: TextStyle(fontSize: 22, fontWeight: FontWeight.bold)),
        const SizedBox(height: 8),
        Text(host.isEmpty ? 'Configura TRADEPILOT_REMOTE_HOST al compilar.' : host),
        const SizedBox(height: 20),
        const Text('Conecta Tailscale. Introduce el token remoto, no las claves de Alpaca. El token solo permanece en memoria.'),
        const SizedBox(height: 16),
        TextField(controller: _token, obscureText: true, enableSuggestions: false,
          autocorrect: false, enabled: !_busy,
          decoration: const InputDecoration(labelText: 'Token privado', border: OutlineInputBorder())),
        const SizedBox(height: 12),
        FilledButton(onPressed: _busy || host.isEmpty ? null : _login,
            child: Text(_busy ? 'Verificando…' : 'Conectar')),
        if (_error != null) Text(_error!, style: TextStyle(color: Theme.of(context).colorScheme.error)),
      ],
    )),
  );
}

class _RemoteHome extends StatefulWidget {
  const _RemoteHome({required this.api, required this.logout});
  final RemoteApi api;
  final VoidCallback logout;
  @override
  State<_RemoteHome> createState() => _RemoteHomeState();
}

class _RemoteHomeState extends State<_RemoteHome> {
  DashboardSnapshot? _dashboard;
  NoticeFeed? _notices;
  Json? _monitor;
  String? _error;
  bool _busy = false;
  int _tab = 0;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    if (_busy) return;
    setState(() { _busy = true; _error = null; _dashboard = null; _notices = null; _monitor = null; });
    try {
      final d = await widget.api.dashboard();
      final n = await widget.api.notices();
      final m = await widget.api.monitor();
      if (!mounted) return;
      setState(() { _dashboard = d; _notices = n; _monitor = m; });
    } catch (e) {
      if (mounted) setState(() => _error = e is DashboardFailure ? e.message : 'Informe no disponible.');
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _pause() async {
    final confirm = await showDialog<bool>(context: context, builder: (ctx) => AlertDialog(
      title: const Text('Pausar monitor Paper'),
      content: const Text('Detiene nuevas evaluaciones. No cancela solicitudes ya iniciadas. Solo podrás reanudar desde la terminal del servidor.'),
      actions: [
        TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancelar')),
        FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Pausar')),
      ],
    ));
    if (confirm != true || !mounted || _busy) return;
    setState(() { _busy = true; _error = null; });
    try {
      await widget.api.pause();
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('Pausa persistente confirmada')));
      }
    } catch (_) {
      if (mounted) setState(() => _error = 'Pausa no confirmada. Comprueba el servidor por SSH.');
    } finally {
      if (mounted) setState(() => _busy = false);
    }
    if (mounted && _error == null) await _load();
  }

  Widget _line(String label, String value) => Card(
    child: ListTile(title: Text(label), trailing: FlexibleValue(value: value)),
  );

  List<Widget> _content() {
    final d = _dashboard;
    final n = _notices;
    final m = _monitor;
    if (d == null || n == null || m == null) return [];
    final account = d.account;
    if (_tab == 0) {
      return [
        _line('Patrimonio guardado', money(account?['equity_usd'])),
        _line('Efectivo guardado', money(account?['cash_usd'])),
        _line('Resultado FIFO bruto', money(d.fifo?['matched_gross_pnl_usd'])),
        Text(d.stale == true ? 'Informe desactualizado' : 'Último informe local; no cotización en vivo.'),
        if (!d.bindingConsistent) const Text('Conflicto de identidad Paper. Datos sensibles ocultos.'),
        const SizedBox(height: 12),
        const Text('Órdenes Paper registradas', style: TextStyle(fontSize: 18)),
        for (final order in d.orders.items)
          Card(child: ListTile(title: Text('${order['symbol']}'), subtitle: Text('${order['state'] ?? order['status'] ?? ''}'))),
        if (d.orders.items.isEmpty) const Text('No hay órdenes registradas.'),
        if (d.orders.hasMore) const Text('Hay más órdenes en el diario del servidor.'),
      ];
    }
    if (_tab == 1) return [
      const Text('Solo consulta. Las propuestas no autorizan operaciones.'),
      for (final p in d.proposals.items)
        Card(child: ListTile(title: Text('${p['symbol']}'), subtitle: Text('${p['state']}'))),
      if (d.proposals.items.isEmpty) const Text('No hay propuestas.'),
      if (d.proposals.hasMore) const Text('Hay más propuestas en el diario del servidor.'),
    ];
    if (_tab == 2) return [
      const Text('Bandeja consultada manualmente. Todavía no hay avisos push en segundo plano.'),
      for (final item in n.items)
        Card(child: ListTile(title: Text(item.title), subtitle: Text('${item.message}\n${localTime(item.observedAt)}'))),
      if (n.items.isEmpty) const Text('No hay avisos registrados.'),
    ];
    final last = optionalObject(m['last_cycle']);
    return [
      _line('Pausa / bloqueo', '${m['blocked_by'] ?? 'Sin bloqueo registrado'}'),
      _line('Intentos UTC', '${m['daily_attempts']} / ${m['daily_limit']}'),
      _line('Último ciclo', '${last?['state'] ?? 'Sin ciclos'}'),
      _line('Próxima elegibilidad', localTime(dateValue(m['next_eligible_at_utc']))),
      const Text('La agenda no confirma que el proceso siga vivo. Envío de órdenes y trading real deshabilitados.'),
      const SizedBox(height: 12),
      FilledButton.icon(onPressed: _busy ? null : _pause, icon: const Icon(Icons.pause_circle), label: const Text('Pausa de emergencia')),
    ];
  }

  @override
  Widget build(BuildContext context) => Scaffold(
    appBar: AppBar(title: const Text('TradePilot · Paper'), actions: [
      IconButton(tooltip: 'Actualizar', onPressed: _busy ? null : _load, icon: const Icon(Icons.refresh)),
      IconButton(tooltip: 'Pausa de emergencia', onPressed: _busy ? null : _pause, icon: const Icon(Icons.pause_circle_outline)),
      IconButton(tooltip: 'Cerrar sesión', onPressed: widget.logout, icon: const Icon(Icons.logout)),
    ]),
    body: SafeArea(child: ListView(
      padding: const EdgeInsets.all(16),
      children: [
        const Text('HTTPS privado · Paper · Sin envío de órdenes'),
        const SizedBox(height: 12),
        if (_busy) const LinearProgressIndicator(),
        if (_error != null) Padding(padding: const EdgeInsets.all(8), child: Text(_error!)),
        ..._content(),
        if (_dashboard != null) Text('Informe: ${localTime(_dashboard!.generatedAt)}'),
      ],
    )),
    bottomNavigationBar: NavigationBar(
      selectedIndex: _tab,
      onDestinationSelected: (i) => setState(() => _tab = i),
      destinations: const [
        NavigationDestination(icon: Icon(Icons.dashboard_outlined), label: 'Inicio'),
        NavigationDestination(icon: Icon(Icons.inbox_outlined), label: 'Propuestas'),
        NavigationDestination(icon: Icon(Icons.notifications_outlined), label: 'Avisos'),
        NavigationDestination(icon: Icon(Icons.schedule), label: 'Monitor'),
      ],
    ),
  );
}

class FlexibleValue extends StatelessWidget {
  const FlexibleValue({super.key, required this.value});
  final String value;
  @override
  Widget build(BuildContext context) => ConstrainedBox(
    constraints: const BoxConstraints(maxWidth: 155),
    child: Text(value, textAlign: TextAlign.end, maxLines: 3, overflow: TextOverflow.ellipsis),
  );
}
