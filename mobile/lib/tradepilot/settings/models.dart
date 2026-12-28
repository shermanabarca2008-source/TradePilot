import '../models.dart';

const plannedModes = <String>[
  'manual_confirmation',
  'cancellation_window',
  'automatic',
];

const modeLabels = <String, String>{
  'manual_confirmation': 'Aprobación manual',
  'cancellation_window': 'Ventana de cancelación',
  'automatic': 'Automático',
};

class ControlFailure implements Exception {
  const ControlFailure(this.message, {this.status});
  final String message;
  final int? status;
  @override
  String toString() => message;
}

class SettingsSnapshot {
  SettingsSnapshot.fromJson(Json raw)
      : settings = object(raw['settings']),
        environmentPaused = boolValue(raw['environment_paused']),
        effectivePaused = boolValue(raw['effective_paused']),
        effectiveRiskCap = amount(raw['effective_risk_cap_usd']) {
    if (raw['schema_version'] != 1 ||
        raw['mode'] != 'paper' ||
        raw['settings_only'] != true ||
        raw['provider_network_used'] != false ||
        raw['order_execution_enabled'] != false ||
        raw['automation_enabled'] != false ||
        raw['live_trading_enabled'] != false ||
        raw['preferences_applied_to_strategy'] != false ||
        raw['active_execution_workflow'] != 'manual_cli_only' ||
        effectiveRiskCap != 300) invalid();
    revision = intValue(settings['revision']);
    plannedMode = stringValue(settings['planned_mode']);
    plannedCapital = intValue(settings['planned_capital_usd']);
    plannedWindow = intValue(settings['planned_cancel_seconds']);
    persistentPaused = boolValue(settings['persistent_paused']);
    updatedAt = dateValue(settings['updated_at_utc']);
    if (revision < 1 || !plannedModes.contains(plannedMode) ||
        plannedCapital < 100 || plannedCapital > 300 ||
        plannedWindow < 30 || plannedWindow > 300 ||
        effectivePaused != (environmentPaused || persistentPaused)) invalid();
  }

  final Json settings;
  final bool environmentPaused, effectivePaused;
  final double? effectiveRiskCap;
  late final int revision, plannedCapital, plannedWindow;
  late final String plannedMode;
  late final bool persistentPaused;
  late final DateTime updatedAt;

  Json preferencesBody({required String mode, required int capital, required int window}) => {
    'expected_revision': revision,
    'planned_mode': mode,
    'planned_capital_usd': capital,
    'planned_cancel_seconds': window,
  };

  Json resumeBody() => {
    'paused': false,
    'expected_revision': revision,
    'confirmation': 'REANUDAR PAPER',
  };
}
