import 'package:flutter/material.dart';

import 'tradepilot/api.dart';
import 'tradepilot/dashboard.dart';
import 'tradepilot/alerts/api.dart';
import 'tradepilot/alerts/bridge.dart';
import 'tradepilot/alerts/center.dart';
import 'tradepilot/alerts/controller.dart';

void main() => runApp(const NotificationsApp());

class NotificationsApp extends StatefulWidget {
  const NotificationsApp({super.key});
  @override
  State<NotificationsApp> createState() => _NotificationsAppState();
}

class _NotificationsAppState extends State<NotificationsApp> with WidgetsBindingObserver {
  final dashboard = DashboardApi();
  late final NoticeController notices;

  @override
  void initState() {
    super.initState();
    notices = NoticeController(load: NoticeApi().load, bridge: AndroidNoticeBridge());
    WidgetsBinding.instance.addObserver(this);
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;
      final lifecycle = WidgetsBinding.instance.lifecycleState;
      notices.setForeground(lifecycle == null || lifecycle == AppLifecycleState.resumed);
    });
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    notices.setForeground(state == AppLifecycleState.resumed);
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    notices.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => TradePilotDashboardApp(
    load: dashboard.load,
    noticesAction: NoticeBell(controller: notices),
  );
}
