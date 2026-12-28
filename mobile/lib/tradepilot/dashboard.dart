import 'dart:math' as math;

import 'package:flutter/material.dart';

import 'models.dart';

const _bg = Color(0xff10161e);
const _surface = Color(0xff19232e);
const _border = Color(0xff2a3948);
const _accent = Color(0xff55d9bd);
const _warm = Color(0xfff2bf73);
const _danger = Color(0xffff9794);
const _muted = Color(0xffa4b4c5);

String money(Object? value) {
  final n = amount(value);
  if (n == null) return 'N/D';
  final sign = n < 0 ? '−' : '';
  return '$sign\$${n.abs().toStringAsFixed(2)}';
}

String percent(Object? value) {
  final n = amount(value);
  return n == null ? 'N/D' : '${n.toStringAsFixed(2)}%';
}

String quantity(Object? value) {
  if (value == null) return 'N/D';
  return value.toString();
}

String localTime(DateTime value) {
  final d = value.toLocal();
  String pad(int n) => n.toString().padLeft(2, '0');
  return '${pad(d.day)}/${pad(d.month)}/${d.year}  ${pad(d.hour)}:${pad(d.minute)}';
}

String shortDate(DateTime value) {
  final d = value.toUtc();
  return '${d.day}/${d.month}';
}

const _proposalStates = {
  'PENDING_REVIEW': 'Pendiente de revisión',
  'ACKNOWLEDGED': 'Revisada',
  'DISMISSED': 'Descartada',
  'EXPIRED': 'Vencida',
  'CANCELED_PAUSE': 'Cancelada por pausa',
  'SUPERSEDED': 'Reemplazada',
};

const _orderStates = {
  'COMPLETE': 'Ejecutada',
  'PARTIAL_TERMINAL': 'Parcial, finalizada',
  'TERMINAL_NO_FILL': 'Finalizada sin ejecución',
  'PARTIAL_OPEN': 'Parcial, abierta',
  'OPEN': 'Abierta',
  'MANUAL_REVIEW': 'Revisión requerida',
  'PENDING_RECONCILIATION': 'Pendiente de conciliación',
  'ABORTED_BEFORE_SEND': 'Abortada antes del envío',
};

const _limitations = {
  'no_matched_closed_sales': 'Aún no hay ventas emparejadas.',
  'unresolved_submissions_excluded': 'Órdenes sin resolver excluidas.',
  'unmatched_sells_missing_local_cost_basis': 'Hay ventas sin coste local conocido.',
  'local_order_data_invalid_or_duplicate': 'Datos inválidos o duplicados.',
  'orders_after_uncertain_history_excluded': 'Órdenes posteriores a un historial incierto excluidas.',
};

class TradePilotDashboardApp extends StatelessWidget {
  const TradePilotDashboardApp({super.key, required this.load, this.noticesAction});

  final Future<DashboardSnapshot> Function() load;
  final Widget? noticesAction;

  @override
  Widget build(BuildContext context) {
    final colorScheme = ColorScheme.fromSeed(
      seedColor: _accent,
      brightness: Brightness.dark,
      surface: _surface,
    );
    return MaterialApp(
      debugShowCheckedModeBanner: false,
      title: 'TradePilot',
      theme: ThemeData(
        colorScheme: colorScheme,
        scaffoldBackgroundColor: _bg,
        useMaterial3: true,
        appBarTheme: const AppBarTheme(
          backgroundColor: _bg,
          foregroundColor: Colors.white,
          surfaceTintColor: Colors.transparent,
        ),
        navigationBarTheme: const NavigationBarThemeData(
          backgroundColor: _surface,
          indicatorColor: Color(0xff245348),
          labelBehavior: NavigationDestinationLabelBehavior.alwaysShow,
        ),
      ),
      home: _DashboardScreen(load: load, noticesAction: noticesAction),
    );
  }
}

class _DashboardScreen extends StatefulWidget {
  const _DashboardScreen({required this.load, this.noticesAction});
  final Future<DashboardSnapshot> Function() load;
  final Widget? noticesAction;

  @override
  State<_DashboardScreen> createState() => _DashboardScreenState();
}

class _DashboardScreenState extends State<_DashboardScreen> {
  DashboardSnapshot? _data;
  String? _error;
  bool _loading = false;
  int _tab = 0;

  @override
  void initState() {
    super.initState();
    _reload();
  }

  Future<void> _reload() async {
    if (_loading) return;
    setState(() {
      _loading = true;
      _data = null;
      _error = null;
    });
    try {
      final result = await widget.load();
      if (!mounted) return;
      setState(() => _data = result);
    } on DashboardFailure catch (error) {
      if (!mounted) return;
      setState(() => _error = error.message);
    } catch (_) {
      if (!mounted) return;
      setState(() => _error = 'No se pudo obtener un informe válido.');
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final data = _data;
    return Scaffold(
      appBar: AppBar(
        title: const Row(
          children: [
            Icon(Icons.show_chart_rounded, color: _accent, size: 27),
            SizedBox(width: 9),
            Text('TradePilot', style: TextStyle(fontWeight: FontWeight.w700)),
          ],
        ),
        actions: [
          if (widget.noticesAction != null) widget.noticesAction!,
          IconButton(
            tooltip: 'Actualizar informe',
            onPressed: _loading ? null : _reload,
            icon: const Icon(Icons.refresh),
          ),
          const SizedBox(width: 6),
        ],
      ),
      body: SafeArea(
        top: false,
        child: _loading
            ? const Center(
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    CircularProgressIndicator(color: _accent),
                    SizedBox(height: 18),
                    Text('Consultando el informe local…'),
                  ],
                ),
              )
            : data == null
                ? Center(
                    child: SingleChildScrollView(
                      padding: const EdgeInsets.all(24),
                      child: Column(
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          const Icon(Icons.usb_off, size: 48, color: _warm),
                          const SizedBox(height: 18),
                          Text(
                            _error ?? 'Sin informe local.',
                            textAlign: TextAlign.center,
                            style: Theme.of(context).textTheme.titleMedium,
                          ),
                          const SizedBox(height: 10),
                          const Text(
                            'Abre el servidor móvil en la computadora y vuelve a conectar el cable USB.',
                            textAlign: TextAlign.center,
                            style: TextStyle(color: _muted),
                          ),
                          const SizedBox(height: 18),
                          FilledButton.icon(
                            onPressed: _reload,
                            icon: const Icon(Icons.refresh),
                            label: const Text('Reintentar'),
                          ),
                        ],
                      ),
                    ),
                  )
                : RefreshIndicator(
                    onRefresh: _reload,
                    child: ListView(
                      key: PageStorageKey<int>(_tab),
                      physics: const AlwaysScrollableScrollPhysics(),
                      padding: const EdgeInsets.fromLTRB(18, 6, 18, 28),
                      children: [
                        const _ModeBanner(),
                        const SizedBox(height: 22),
                        if (!data.bindingConsistent)
                          const _Notice(
                            'Conflicto de identidad Paper. Cartera y órdenes ocultas.',
                            icon: Icons.warning_amber_rounded,
                          ),
                        if (_tab == 0) ..._overview(context, data),
                        if (_tab == 1) ..._proposals(context, data),
                        if (_tab == 2) ..._orders(context, data),
                        if (_tab == 3) ..._risk(context, data),
                        const SizedBox(height: 14),
                        Text(
                          'Informe local consultado: ${localTime(data.generatedAt)}',
                          style: const TextStyle(color: _muted, fontSize: 12),
                        ),
                      ],
                    ),
                  ),
      ),
      bottomNavigationBar: NavigationBar(
        selectedIndex: _tab,
        onDestinationSelected: (index) => setState(() => _tab = index),
        destinations: const [
          NavigationDestination(icon: Icon(Icons.dashboard_outlined), selectedIcon: Icon(Icons.dashboard), label: 'Inicio'),
          NavigationDestination(icon: Icon(Icons.inbox_outlined), selectedIcon: Icon(Icons.inbox), label: 'Propuestas'),
          NavigationDestination(icon: Icon(Icons.receipt_long_outlined), selectedIcon: Icon(Icons.receipt_long), label: 'Órdenes'),
          NavigationDestination(icon: Icon(Icons.shield_outlined), selectedIcon: Icon(Icons.shield), label: 'Riesgo'),
        ],
      ),
    );
  }
}

List<Widget> _overview(BuildContext context, DashboardSnapshot d) {
  final account = d.account;
  final fifo = d.fifo;
  final history = d.history;
  final captured = d.capturedAt;
  final ageNotice = captured == null
      ? 'Sin cartera guardada. Ejecuta refresh de rendimiento desde FastAPI.'
      : 'Guardado: ${localTime(captured)} · ${d.stale ? 'Desactualizado al consultar' : 'Último informe disponible'}';
  final pnl = amount(fifo?['matched_gross_pnl_usd']);
  return [
    _heading(context, 'Cartera Paper', 'USD · simulación'),
    const SizedBox(height: 12),
    _Panel(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          const Text('Patrimonio guardado', style: TextStyle(color: _muted)),
          const SizedBox(height: 8),
          Text(
            money(account?['equity_usd']),
            style: Theme.of(context).textTheme.headlineLarge?.copyWith(
                fontWeight: FontWeight.w700, letterSpacing: -1),
          ),
          const SizedBox(height: 8),
          Text(ageNotice, style: TextStyle(color: d.stale ? _warm : _muted, fontSize: 13)),
          const Divider(height: 32, color: _border),
          _MetricPair(
            a: _Metric('Efectivo', money(account?['cash_usd'])),
            b: _Metric('Poder de compra', money(account?['buying_power_usd'])),
          ),
          const SizedBox(height: 18),
          _Metric('Diferencia vs. referencia inicial', money(account?['equity_minus_reference_usd'])),
          const SizedBox(height: 5),
          const Text('No equivale a rentabilidad.', style: TextStyle(color: _muted, fontSize: 12)),
        ],
      ),
    ),
    const SizedBox(height: 22),
    _heading(context, 'Evolución del patrimonio', 'Muestras diarias · UTC'),
    const SizedBox(height: 12),
    _Panel(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          if (!d.historyConsistent)
            const Text('Historial no conciliado. Actualiza el informe.')
          else if (history == null || d.points.where((p) => p.value != null).isEmpty)
            const Text('No hay historial de patrimonio disponible.')
          else
            _EquityChart(points: d.points),
          const SizedBox(height: 16),
          _MetricPair(
            a: _Metric('Variación bruta', percent(history?['raw_sampled_equity_change_pct'])),
            b: _Metric('Drawdown observado', percent(history?['raw_sampled_equity_drawdown_pct'])),
          ),
          const SizedBox(height: 8),
          const Text('Sin ajuste por flujos de capital; no es rendimiento validado.',
              style: TextStyle(color: _muted, fontSize: 12)),
        ],
      ),
    ),
    const SizedBox(height: 22),
    _heading(context, 'Ventas registradas', 'Resultado local FIFO'),
    const SizedBox(height: 12),
    _Panel(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          _Metric('Resultado bruto emparejado', money(pnl),
              color: pnl == null ? null : pnl >= 0 ? _accent : _danger),
          const SizedBox(height: 16),
          _MetricPair(
            a: _Metric('Ventas completas', quantity(fifo?['fully_matched_sale_count'])),
            b: _Metric('Win rate', percent(fifo?['win_rate_fully_matched_sales_pct'])),
          ),
          const SizedBox(height: 16),
          _MetricPair(
            a: _Metric('Profit factor', quantity(fifo?['profit_factor_fully_matched_sales'])),
            b: const _Metric('Resultado neto', 'N/D'),
          ),
          const SizedBox(height: 10),
          const Text('No se verifican comisiones ni coste de compras externas.',
              style: TextStyle(color: _muted, fontSize: 12)),
          if (fifo != null)
            for (final reason in stringList(fifo['limitations']))
              Padding(
                padding: const EdgeInsets.only(top: 8),
                child: Text(_limitations[reason] ?? reason, style: const TextStyle(color: _warm)),
              ),
        ],
      ),
    ),
  ];
}

List<Widget> _proposals(BuildContext context, DashboardSnapshot d) => [
  _heading(context, 'Propuestas', 'Últimos registros · solo lectura'),
  const SizedBox(height: 12),
  if (d.proposals.items.isEmpty)
    const _Notice('No hay propuestas registradas. Es normal si no hay señales válidas.',
        icon: Icons.inbox_outlined),
  for (final p in d.proposals.items)
    Padding(
      padding: const EdgeInsets.only(bottom: 10),
      child: _Panel(
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(p['symbol'].toString(),
                style: Theme.of(context).textTheme.titleLarge?.copyWith(fontWeight: FontWeight.bold)),
            const SizedBox(height: 5),
            Text(p['direction'] == 'ENTRY_REVIEW' ? 'Candidato de entrada' :
                p['direction'] == 'EXIT_REVIEW' ? 'Revisión de salida' : p['direction'].toString()),
            const SizedBox(height: 7),
            Text(_proposalStates[p['state']] ?? p['state'].toString(),
                style: const TextStyle(color: _accent, fontWeight: FontWeight.w600)),
            const SizedBox(height: 7),
            Text('Vencimiento: ${localTime(dateValue(p['expires_at_utc']))}',
                style: const TextStyle(color: _muted, fontSize: 12)),
            if (stringList(p['reason_codes']).isNotEmpty)
              Padding(
                padding: const EdgeInsets.only(top: 8),
                child: Text(stringList(p['reason_codes']).join(' · '),
                    style: const TextStyle(color: _muted, fontSize: 12)),
              ),
          ],
        ),
      ),
    ),
  if (d.proposals.hasMore)
    const Text('Hay más registros; la vista inicial muestra hasta 20.',
        style: TextStyle(color: _muted)),
  const SizedBox(height: 12),
  const Text('Una propuesta no es una orden ni una autorización de compra.',
      style: TextStyle(color: _muted)),
];

List<Widget> _orders(BuildContext context, DashboardSnapshot d) => [
  _heading(context, 'Órdenes Paper', 'Diario local de TradePilot'),
  const SizedBox(height: 12),
  if (d.orders.items.isEmpty)
    _Notice(d.bindingConsistent
        ? 'No hay órdenes registradas por TradePilot.'
        : 'Órdenes ocultas por conflicto de cuenta.',
        icon: Icons.receipt_long_outlined),
  for (final o in d.orders.items)
    Padding(
      padding: const EdgeInsets.only(bottom: 10),
      child: _Panel(
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text('${o['symbol']} · ${o['side'] == 'buy' ? 'Compra' : o['side'] == 'sell' ? 'Venta' : o['side']}',
                style: Theme.of(context).textTheme.titleMedium?.copyWith(fontWeight: FontWeight.w600)),
            const SizedBox(height: 8),
            Text(_orderStates[o['lifecycle']] ?? o['lifecycle'].toString(),
                style: TextStyle(color: o['attention_required'] == true ? _warm : _accent)),
            const SizedBox(height: 14),
            _MetricPair(
              a: _Metric('Cantidad solicitada', quantity(o['requested_qty'])),
              b: _Metric('Cantidad ejecutada', quantity(o['filled_qty'])),
            ),
            if (amount(o['progress_pct']) != null) ...[
              const SizedBox(height: 12),
              LinearProgressIndicator(
                value: (amount(o['progress_pct'])! / 100).clamp(0.0, 1.0).toDouble(),
                backgroundColor: _border, color: _accent,
              ),
              const SizedBox(height: 5),
              Text('Ejecución: ${percent(o['progress_pct'])}', style: const TextStyle(color: _muted)),
            ],
            if (o['blocks_new_submissions'] == true)
              const Padding(
                padding: EdgeInsets.only(top: 8),
                child: Text('Bloquea nuevos envíos hasta conciliar.', style: TextStyle(color: _warm)),
              ),
            const SizedBox(height: 8),
            Text('Actualización: ${localTime(dateValue(o['updated_at_utc']))}',
                style: const TextStyle(color: _muted, fontSize: 12)),
          ],
        ),
      ),
    ),
  if (d.orders.hasMore)
    const Text('Mostrando hasta 20 órdenes locales.', style: TextStyle(color: _muted)),
  const SizedBox(height: 22),
  _heading(context, 'Ventas cerradas', 'Últimas ventas registradas'),
  const SizedBox(height: 12),
  if (d.fifo == null || objectList(d.fifo!['recent_sales']).isEmpty)
    const _Notice('Aún no hay ventas cerradas en el diario.', icon: Icons.history),
  if (d.fifo != null)
    for (final sale in objectList(d.fifo!['recent_sales']))
      Padding(
        padding: const EdgeInsets.only(bottom: 10),
        child: _Panel(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text('${sale['symbol']} · Venta #${sale['sell_submission_id']}'),
              const SizedBox(height: 8),
              _Metric('Resultado bruto de la parte emparejada', money(sale['matched_gross_pnl_usd'])),
              if (sale['fully_matched'] != true)
                const Text('Emparejamiento incompleto.', style: TextStyle(color: _warm)),
            ],
          ),
        ),
      ),
];

List<Widget> _risk(BuildContext context, DashboardSnapshot d) {
  final r = d.risk;
  return [
    _heading(context, 'Gestión de riesgos', 'Política local · experimental'),
    const SizedBox(height: 12),
    _Panel(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Icon(r['paused'] == true ? Icons.pause_circle_filled : Icons.shield_outlined,
                  color: r['paused'] == true ? _warm : _accent),
              const SizedBox(width: 9),
              Expanded(child: Text(r['paused'] == true ? 'Pausa manual activa' : 'Sin pausa manual',
                  style: Theme.of(context).textTheme.titleMedium)),
            ],
          ),
          const SizedBox(height: 12),
          const Text('No autoriza operaciones. La aplicación móvil solo consulta.',
              style: TextStyle(color: _muted)),
          const Divider(height: 30, color: _border),
          _MetricPair(a: _Metric('Capital límite', money(r['capital_cap_usd'])),
            b: _Metric('Suelo de patrimonio', money(r['equity_floor_usd']))),
          const SizedBox(height: 16),
          _MetricPair(a: _Metric('Máx. por posición', percent(r['max_position_pct'])),
            b: _Metric('Exposición total', percent(r['max_total_exposure_pct']))),
          const SizedBox(height: 16),
          _MetricPair(a: _Metric('Riesgo por hipótesis', percent(r['risk_budget_per_hypothesis_pct'])),
            b: _Metric('Máx. caída diaria', percent(r['max_decline_vs_previous_close_pct']))),
          const SizedBox(height: 16),
          _MetricPair(a: _Metric('Máx. posiciones', quantity(r['max_positions'])),
            b: _Metric('Margen', r['margin_allowed'] == true ? 'Permitido' : 'No permitido')),
          const SizedBox(height: 16),
          _MetricPair(a: _Metric('Ventas en corto', r['shorts_allowed'] == true ? 'Permitidas' : 'No permitidas'),
            b: _Metric('Límites calibrados', r['limits_calibrated'] == true ? 'Sí' : 'No')),
          const SizedBox(height: 12),
          Text('Política: ${r['policy_version']}', style: const TextStyle(color: _muted)),
        ],
      ),
    ),
    const SizedBox(height: 22),
    _heading(context, 'Conexión', 'Servidor exclusivo por USB'),
    const SizedBox(height: 12),
    const _Panel(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text('127.0.0.1:8001', style: TextStyle(fontWeight: FontWeight.w600)),
          SizedBox(height: 8),
          Text('Modo Paper · sin claves en el teléfono.'),
          Text('Sin compraventa, aprobación ni notificaciones push en esta fase.',
              style: TextStyle(color: _muted)),
        ],
      ),
    ),
  ];
}

Widget _heading(BuildContext context, String title, String subtitle) => Column(
  crossAxisAlignment: CrossAxisAlignment.start,
  children: [
    Text(title, style: Theme.of(context).textTheme.headlineSmall?.copyWith(fontWeight: FontWeight.w600)),
    const SizedBox(height: 3),
    Text(subtitle, style: const TextStyle(color: _muted)),
  ],
);

class _ModeBanner extends StatelessWidget {
  const _ModeBanner();
  @override
  Widget build(BuildContext context) => const Row(
    children: [
      Icon(Icons.lock_outline, size: 17, color: _accent),
      SizedBox(width: 7),
      Expanded(child: Text('PAPER · Solo lectura', style: TextStyle(color: _accent, fontWeight: FontWeight.w600))),
      Icon(Icons.usb, size: 17, color: _muted),
      SizedBox(width: 5),
      Text('USB local', style: TextStyle(color: _muted, fontSize: 12)),
    ],
  );
}

class _Panel extends StatelessWidget {
  const _Panel({required this.child});
  final Widget child;
  @override
  Widget build(BuildContext context) => Container(
    padding: const EdgeInsets.all(17),
    decoration: BoxDecoration(color: _surface, borderRadius: BorderRadius.circular(18),
        border: Border.all(color: _border)),
    child: child,
  );
}

class _Notice extends StatelessWidget {
  const _Notice(this.message, {required this.icon});
  final String message;
  final IconData icon;
  @override
  Widget build(BuildContext context) => _Panel(
    child: Row(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Icon(icon, color: _warm),
        const SizedBox(width: 12),
        Expanded(child: Text(message, style: const TextStyle(color: _muted))),
      ],
    ),
  );
}

class _Metric extends StatelessWidget {
  const _Metric(this.label, this.value, {this.color});
  final String label;
  final String value;
  final Color? color;
  @override
  Widget build(BuildContext context) => Column(
    crossAxisAlignment: CrossAxisAlignment.start,
    children: [
      Text(label, style: const TextStyle(color: _muted, fontSize: 13)),
      const SizedBox(height: 4),
      Text(value, style: TextStyle(fontSize: 20, color: color, fontWeight: FontWeight.w600)),
    ],
  );
}

class _MetricPair extends StatelessWidget {
  const _MetricPair({required this.a, required this.b});
  final Widget a;
  final Widget b;
  @override
  Widget build(BuildContext context) => LayoutBuilder(
    builder: (context, constraints) {
      if (constraints.maxWidth < 230 || MediaQuery.textScalerOf(context).scale(1) > 1.4) {
        return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [a, const SizedBox(height: 16), b]);
      }
      return Row(crossAxisAlignment: CrossAxisAlignment.start,
          children: [Expanded(child: a), const SizedBox(width: 15), Expanded(child: b)]);
    },
  );
}

class _EquityChart extends StatelessWidget {
  const _EquityChart({required this.points});
  final List<EquityPoint> points;

  @override
  Widget build(BuildContext context) {
    final values = points.where((p) => p.value != null).map((p) => p.value!).toList();
    final low = values.reduce((a, b) => math.min(a, b).toDouble());
    final high = values.reduce((a, b) => math.max(a, b).toDouble());
    final observed = values.length;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text('Máx. ${money(high)}', style: const TextStyle(color: _muted, fontSize: 12)),
        const SizedBox(height: 7),
        Semantics(
          label: 'Patrimonio diario. ${values.length} de ${points.length} muestras con datos. '
              'Mínimo ${money(low)}. Máximo ${money(high)}.',
          child: SizedBox(
            width: double.infinity,
            height: 145,
            child: CustomPaint(painter: _EquityPainter(points, low, high)),
          ),
        ),
        const SizedBox(height: 5),
        Text('Mín. ${money(low)}', style: const TextStyle(color: _muted, fontSize: 12)),
        Row(
          mainAxisAlignment: MainAxisAlignment.spaceBetween,
          children: [
            Text(shortDate(points.first.time), style: const TextStyle(color: _muted, fontSize: 12)),
            Text(shortDate(points.last.time), style: const TextStyle(color: _muted, fontSize: 12)),
          ],
        ),
        const SizedBox(height: 6),
        Text('$observed/${points.length} muestras con datos', style: const TextStyle(color: _muted, fontSize: 12)),
      ],
    );
  }
}

class _EquityPainter extends CustomPainter {
  const _EquityPainter(this.points, this.low, this.high);
  final List<EquityPoint> points;
  final double low;
  final double high;

  @override
  void paint(Canvas canvas, Size size) {
    if (points.isEmpty || size.width <= 8 || size.height <= 8) return;
    final grid = Paint()..color = _border..strokeWidth = 1;
    for (var i = 0; i < 4; i++) {
      final y = 4 + (size.height - 8) * i / 3;
      canvas.drawLine(Offset(4, y), Offset(size.width - 4, y), grid);
    }
    final line = Paint()..color = _accent..strokeWidth = 2.4..strokeCap = StrokeCap.round;
    final dot = Paint()..color = _accent;
    final first = points.first.time.millisecondsSinceEpoch;
    final span = points.last.time.millisecondsSinceEpoch - first;
    Offset? prior;
    for (final p in points) {
      final v = p.value;
      if (v == null) {
        prior = null; // Missing data is a gap, not a zero or interpolated point.
        continue;
      }
      final x = span == 0 ? size.width / 2
          : 4 + (p.time.millisecondsSinceEpoch - first) / span * (size.width - 8);
      final y = high == low ? size.height / 2
          : 4 + (high - v) / (high - low) * (size.height - 8);
      final point = Offset(x, y);
      if (prior != null) canvas.drawLine(prior, point, line);
      canvas.drawCircle(point, 2.8, dot);
      prior = point;
    }
  }

  @override
  bool shouldRepaint(covariant _EquityPainter oldDelegate) =>
      oldDelegate.points != points || oldDelegate.low != low || oldDelegate.high != high;
}
