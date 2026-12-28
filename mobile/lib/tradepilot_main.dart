import 'package:flutter/material.dart';

import 'tradepilot/api.dart';
import 'tradepilot/dashboard.dart';

void main() {
  final api = DashboardApi();
  runApp(TradePilotDashboardApp(load: api.load));
}
