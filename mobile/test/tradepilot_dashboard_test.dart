// ignore_for_file: avoid_relative_lib_imports

import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import '../lib/tradepilot/dashboard.dart';
import '../lib/tradepilot/models.dart';

Json fixture(String name) =>
    object(jsonDecode(File('test/fixtures/mobile_$name.json').readAsStringSync()));

DashboardSnapshot sample([String name = 'sample']) =>
    DashboardSnapshot.fromJson(fixture(name));

void main() {
  test('empty real backend fixture keeps absence as null', () {
    final d = sample('empty');
    expect(d.account, isNull);
    expect(d.capturedAt, isNull);
    expect(d.fifo?['matched_gross_pnl_usd'], isNull);
    expect(d.proposals.items, isEmpty);
    expect(d.orders.items, isEmpty);
  });

  test('populated backend fixture parses chart and local orders', () {
    final d = sample();
    expect(d.account?['equity_usd'], '315');
    expect(d.points.length, 4);
    expect(d.orders.items.single['lifecycle'], 'COMPLETE');
    expect(d.fifo?['matched_gross_pnl_usd'], isNull);
  });

  test('rejects incompatible flags', () {
    for (final change in <Json>[
      {'mode': 'live'},
      {'order_execution_enabled': true},
      {'live_trading_enabled': true},
      {'mobile_read_only': false},
      {'schema_version': 2},
      {'provider_network_used': true},
    ]) {
      expect(() => DashboardSnapshot.fromJson({...fixture('empty'), ...change}),
          throwsA(isA<DashboardFailure>()));
    }
  });

  test('cannot show an account when identity conflicts', () {
    expect(() => DashboardSnapshot.fromJson({
      ...fixture('sample'), 'account_binding_consistent': false,
    }), throwsA(isA<DashboardFailure>()));
  });

  test('missing account is never rendered as zero dollars', () {
    expect(money(null), 'N/D');
    expect(money('0'), '\$0.00');
    expect(money('300'), '\$300.00');
    expect(money('-5.3'), '−\$5.30');
  });

  test('preserves history gap and rejects out-of-order samples', () {
    final raw = fixture('sample');
    final history = object(raw['history']);
    final rows = objectList(history['points']);
    rows[1]['equity_usd'] = null;
    history['missing_equity_points'] = 1;
    final parsed = DashboardSnapshot.fromJson(raw);
    expect(parsed.points[1].value, isNull);
    rows[1]['timestamp_utc'] = rows[0]['timestamp_utc'];
    expect(() => DashboardSnapshot.fromJson(raw), throwsA(isA<DashboardFailure>()));
  });

  test('rejects nonfinite values', () {
    final raw = fixture('sample');
    object(object(raw['snapshot'])['account'])['equity_usd'] = 'NaN';
    expect(() => DashboardSnapshot.fromJson(raw), throwsA(isA<DashboardFailure>()));
  });

  testWidgets('empty dashboard shows explicit absence', (tester) async {
    await tester.pumpWidget(TradePilotDashboardApp(load: () async => sample('empty')));
    await tester.pumpAndSettle();
    expect(find.text('Cartera Paper'), findsOneWidget);
    expect(find.textContaining('Sin cartera guardada'), findsOneWidget);
    expect(find.text('PAPER · Solo lectura'), findsOneWidget);
    expect(find.text('N/D'), findsWidgets);
    expect(tester.takeException(), isNull);
  });

  testWidgets('navigation shows proposals, orders and risk', (tester) async {
    await tester.pumpWidget(TradePilotDashboardApp(load: () async => sample()));
    await tester.pumpAndSettle();
    expect(find.text('\$315.00'), findsWidgets);
    await tester.tap(find.widgetWithText(NavigationDestination, 'Propuestas'));
    await tester.pumpAndSettle();
    expect(find.text('AAPL'), findsOneWidget);
    await tester.tap(find.widgetWithText(NavigationDestination, 'Órdenes'));
    await tester.pumpAndSettle();
    expect(find.text('AAPL · Compra'), findsOneWidget);
    expect(find.text('Ejecutada'), findsOneWidget);
    await tester.tap(find.widgetWithText(NavigationDestination, 'Riesgo'));
    await tester.pumpAndSettle();
    expect(find.text('Gestión de riesgos'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets('loading, connection failure, retry and recovery', (tester) async {
    var attempts = 0;
    final first = Completer<DashboardSnapshot>();
    await tester.pumpWidget(
      TradePilotDashboardApp(load: () {
        attempts++;
        if (attempts == 1) return first.future;
        return Future.value(sample());
      }),
    );
    expect(find.text('Consultando el informe local…'), findsOneWidget);
    first.completeError(const DashboardFailure('Sin conexión de prueba.'));
    await tester.pumpAndSettle();
    expect(find.text('Sin conexión de prueba.'), findsOneWidget);
    await tester.tap(find.text('Reintentar'));
    await tester.pumpAndSettle();
    expect(find.text('\$315.00'), findsWidgets);
    expect(attempts, 2);
  });

  testWidgets('failed refresh removes old figures', (tester) async {
    var attempts = 0;
    await tester.pumpWidget(
      TradePilotDashboardApp(load: () async {
        if (++attempts == 1) return sample();
        throw const DashboardFailure('Conexión perdida.');
      }),
    );
    await tester.pumpAndSettle();
    expect(find.text('\$315.00'), findsWidgets);
    await tester.tap(find.byTooltip('Actualizar informe'));
    await tester.pumpAndSettle();
    expect(find.text('Conexión perdida.'), findsOneWidget);
    expect(find.text('\$315.00'), findsNothing);
  });
}
