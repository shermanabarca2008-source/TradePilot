/// Contract for the read-only local gateway, schema v1.
typedef Json = Map<String, dynamic>;

class DashboardFailure implements Exception {
  const DashboardFailure(this.message);
  final String message;

  @override
  String toString() => message;
}

Never invalid() => throw const DashboardFailure(
      'La respuesta del servidor no coincide con TradePilot v1.',
    );

Json object(Object? value) {
  if (value is! Map<String, dynamic>) invalid();
  return value;
}

Json? optionalObject(Object? value) => value == null ? null : object(value);

String stringValue(Object? value) {
  if (value is! String || value.isEmpty || value.length > 200) invalid();
  return value;
}

int intValue(Object? value) {
  if (value is! int || value < 0) invalid();
  return value;
}

bool boolValue(Object? value) {
  if (value is! bool) invalid();
  return value;
}

double? amount(Object? value) {
  if (value == null) return null;
  if (value is! String && value is! num) invalid();
  final result = double.tryParse(value.toString());
  if (result == null || !result.isFinite || result.abs() > 1e15) invalid();
  return result;
}

DateTime dateValue(Object? value) {
  final date = DateTime.tryParse(stringValue(value));
  if (date == null || !date.isUtc) invalid();
  return date;
}

List<Json> objectList(Object? value, {int limit = 100}) {
  if (value is! List || value.length > limit) invalid();
  return value.map(object).toList(growable: false);
}

List<String> stringList(Object? value) {
  if (value is! List || value.length > 100) invalid();
  return value.map(stringValue).toList(growable: false);
}

class EquityPoint {
  const EquityPoint(this.time, this.value);
  final DateTime time;
  final double? value;
}

class DashboardPage {
  DashboardPage(Json json)
      : items = objectList(json['items'], limit: 20),
        hasMore = boolValue(json['has_more']) {
    if (intValue(json['count']) != items.length) invalid();
  }

  final List<Json> items;
  final bool hasMore;
}

/// Fail closed if this is not the read-only Paper gateway.
class DashboardSnapshot {
  DashboardSnapshot.fromJson(Json json)
      : generatedAt = dateValue(json['generated_at_utc']),
        bindingConsistent = boolValue(json['account_binding_consistent']),
        historyConsistent = boolValue(json['history_consistent']),
        snapshot = object(json['snapshot']),
        fifo = optionalObject(json['local_fifo']),
        history = optionalObject(json['history']),
        proposals = DashboardPage(object(json['proposal_page'])),
        orders = DashboardPage(object(json['order_page'])),
        risk = object(json['risk_policy']) {
    if (json['schema_version'] != 1 ||
        json['mode'] != 'paper' ||
        json['mobile_read_only'] != true ||
        json['order_execution_enabled'] != false ||
        json['live_trading_enabled'] != false ||
        json['provider_network_used'] != false ||
        json['profitability_validated'] != false ||
        json['push_notification_sent'] != false) {
      throw const DashboardFailure(
        'Servidor incompatible con el modo Paper de solo lectura.',
      );
    }
    final account = optionalObject(snapshot['account']);
    final id = snapshot['id'];
    if (id == null) {
      if (account != null ||
          snapshot['captured_at_utc'] != null ||
          snapshot['stale'] != null ||
          history != null) {
        invalid();
      }
    } else {
      if (intValue(id) == 0 || account == null) invalid();
      dateValue(snapshot['captured_at_utc']);
      boolValue(snapshot['stale']);
      if (account['currency'] != 'USD') invalid();
      stringValue(account['status']);
      for (final key in [
        'equity_usd',
        'cash_usd',
        'buying_power_usd',
        'equity_minus_reference_usd',
        'initial_reference_usd',
      ]) {
        if (amount(account[key]) == null) invalid();
      }
    }
    if (!bindingConsistent &&
        (account != null || fifo != null || history != null || orders.items.isNotEmpty)) {
      invalid();
    }
    if (!historyConsistent && history != null) invalid();
    final historyData = history;
    if (historyData != null) {
      stringValue(historyData['status']);
      final rows = objectList(historyData['points'], limit: 40);
      if (intValue(historyData['point_count']) != rows.length) invalid();
      DateTime? prior;
      var missing = 0;
      for (final row in rows) {
        final time = dateValue(row['timestamp_utc']);
        if (prior != null && !time.isAfter(prior)) invalid();
        prior = time;
        final value = amount(row['equity_usd']);
        if (value == null) missing++;
        points.add(EquityPoint(time, value));
      }
      if (intValue(historyData['missing_equity_points']) != missing) invalid();
      amount(historyData['raw_sampled_equity_change_pct']);
      amount(historyData['raw_sampled_equity_drawdown_pct']);
    }
    final fifoData = fifo;
    if (fifoData != null) {
      stringValue(fifoData['status']);
      for (final key in ['submission_count', 'unresolved_count', 'sale_count',
        'fully_matched_sale_count']) {
        intValue(fifoData[key]);
      }
      for (final key in ['matched_gross_pnl_usd', 'complete_local_gross_pnl_estimate_usd',
        'win_rate_fully_matched_sales_pct', 'profit_factor_fully_matched_sales']) {
        amount(fifoData[key]);
      }
      if (fifoData['net_realized_pnl_usd'] != null) invalid();
      stringList(fifoData['limitations']);
      for (final sale in objectList(fifoData['recent_sales'], limit: 10)) {
        intValue(sale['sell_submission_id']);
        stringValue(sale['symbol']);
        boolValue(sale['fully_matched']);
        amount(sale['sold_quantity']);
        amount(sale['matched_quantity']);
        amount(sale['matched_gross_pnl_usd']);
      }
    }
    for (final proposal in proposals.items) {
      intValue(proposal['id']);
      for (final key in ['symbol', 'category', 'direction', 'state', 'bar_date',
        'hypothesis']) {
        stringValue(proposal[key]);
      }
      dateValue(proposal['expires_at_utc']);
      stringList(proposal['reason_codes']);
    }
    for (final order in orders.items) {
      intValue(order['id']);
      for (final key in ['symbol', 'side', 'state', 'lifecycle']) {
        stringValue(order[key]);
      }
      boolValue(order['attention_required']);
      boolValue(order['blocks_new_submissions']);
      dateValue(order['updated_at_utc']);
      for (final key in ['requested_qty', 'filled_qty', 'progress_pct']) {
        amount(order[key]);
      }
    }
    for (final key in ['paused', 'margin_allowed', 'shorts_allowed', 'limits_calibrated']) {
      boolValue(risk[key]);
    }
    for (final key in ['capital_cap_usd', 'equity_floor_usd', 'max_position_pct',
      'max_total_exposure_pct', 'risk_budget_per_hypothesis_pct',
      'max_decline_vs_previous_close_pct', 'max_positions']) {
      if (amount(risk[key]) == null) invalid();
    }
    stringValue(risk['policy_version']);
  }

  final DateTime generatedAt;
  final bool bindingConsistent;
  final bool historyConsistent;
  final Json snapshot;
  final Json? fifo;
  final Json? history;
  final DashboardPage proposals;
  final DashboardPage orders;
  final Json risk;
  final List<EquityPoint> points = [];

  Json? get account => optionalObject(snapshot['account']);
  DateTime? get capturedAt => snapshot['captured_at_utc'] == null
      ? null
      : dateValue(snapshot['captured_at_utc']);
  bool get stale => snapshot['stale'] == true;
}
