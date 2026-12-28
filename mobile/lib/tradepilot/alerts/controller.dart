import 'dart:async';

import 'package:flutter/foundation.dart';

import '../models.dart';
import 'bridge.dart';
import 'models.dart';

class NoticeController extends ChangeNotifier {
  NoticeController({required this.load, required this.bridge, DateTime Function()? clock})
      : clock = clock ?? DateTime.now;

  final Future<NoticeFeed> Function() load;
  final NoticeBridge bridge;
  final DateTime Function() clock;
  Timer? _timer;
  NoticeMemory? _memory;
  bool _closed = false;
  bool foreground = false;
  bool busy = false;
  NoticeFeed? feed;
  String? connectionError;
  String? bridgeError;
  String? message;
  AndroidNoticeStatus android = const AndroidNoticeStatus();

  bool get ready => _memory != null;
  NoticePreferences get preferences => _memory?.preferences ?? const NoticePreferences();

  void _emit() {
    if (!_closed) notifyListeners();
  }

  void setForeground(bool active) {
    if (_closed || foreground == active) return;
    foreground = active;
    _timer?.cancel();
    _timer = null;
    if (active) {
      unawaited(poll());
      _timer = Timer.periodic(const Duration(seconds: 30), (_) => unawaited(poll()));
    }
    _emit();
  }

  Future<void> poll() async {
    if (!foreground || busy || _closed) return;
    busy = true;
    _emit();
    try {
      late final NoticeFeed fresh;
      // Keep the native settings usable even if the USB server is unavailable.
      try {
        _memory ??= await bridge.read();
        android = await bridge.status();
        bridgeError = null;
      } catch (_) {
        bridgeError = 'Preferencias o permisos de Android no disponibles.';
      }
      try {
        fresh = await load();
        if (_closed || !foreground) return;
        feed = fresh;
        connectionError = null;
      } catch (error) {
        feed = null; // never show stale candidates as actionable
        connectionError = error is DashboardFailure ? error.message : 'No se pudo leer la bandeja.';
        return;
      }
      if (_memory == null || bridgeError != null || _closed || !foreground) return;
      final plan = planNotices(_memory!, fresh, clock().toUtc());
      try {
        // Durable dedup before posting; a crash here can miss a notice, not replay it.
        await bridge.write(plan.memory);
        _memory = plan.memory;
        var posted = 0;
        for (final item in plan.toPost) {
          if (_closed || !foreground || !item.eligibleNow(clock().toUtc())) break;
          if (android.permits(item.kind)) {
            try {
              if (await bridge.post(tag: item.key, kind: item.kind,
                  title: item.title, message: item.message)) posted++;
            } catch (_) {
              bridgeError = 'Android rechazó algún aviso. Consulta la bandeja.';
            }
          }
        }
        if (plan.toPost.isNotEmpty) {
          message = '$posted de ${plan.toPost.length} avisos aceptados por Android. '
              'No confirma que se hayan leído.';
        }
      } catch (_) {
        bridgeError = 'No se guardó la deduplicación; no se enviaron avisos.';
      }
    } finally {
      busy = false;
      _emit();
    }
  }

  Future<void> updatePreferences(NoticePreferences next) async {
    if (busy || _closed || _memory == null) return;
    busy = true;
    _emit();
    try {
      final nextMemory = _memory!.withPreferences(next);
      await bridge.write(nextMemory);
      _memory = nextMemory;
      bridgeError = null;
    } catch (_) {
      bridgeError = 'No se guardaron los cambios.';
    } finally {
      busy = false;
      _emit();
    }
  }

  Future<void> askPermission() async {
    if (busy || _closed || !foreground) return;
    busy = true;
    _emit();
    try {
      android = await bridge.requestPermission();
      message = android.allowed
          ? 'Permiso de Android habilitado.'
          : 'Revisa el diálogo o los ajustes de notificaciones de Android.';
      bridgeError = null;
    } catch (_) {
      bridgeError = 'No se pudo solicitar el permiso de Android.';
    } finally {
      busy = false;
      _emit();
    }
  }

  Future<void> demo() async {
    if (busy || _closed || !foreground || !preferences.enabled) return;
    busy = true;
    _emit();
    try {
      android = await bridge.status();
      final kind = preferences.proposals && android.permits('proposal') ? 'proposal' :
          preferences.orders && android.permits('order') ? 'order' : null;
      final ok = kind != null && foreground && !_closed &&
          await bridge.post(tag: 'demo', kind: kind,
              title: 'TradePilot · aviso de prueba',
              message: 'Demostración local. No es una propuesta ni una orden real.');
      message = ok ? 'Prueba aceptada por Android. Revisa la barra de notificaciones.'
          : 'Android no aceptó el aviso. Comprueba permiso y canal.';
      bridgeError = null;
    } catch (_) {
      bridgeError = 'No se pudo emitir la prueba local.';
    } finally {
      busy = false;
      _emit();
    }
  }

  @override
  void dispose() {
    _closed = true;
    foreground = false;
    _timer?.cancel();
    super.dispose();
  }
}
