import 'dart:convert';

import 'package:flutter/services.dart';

import '../models.dart';
import 'models.dart';

abstract class NoticeBridge {
  Future<NoticeMemory> read();
  Future<void> write(NoticeMemory memory);
  Future<AndroidNoticeStatus> status();
  Future<AndroidNoticeStatus> requestPermission();
  Future<bool> post({required String tag, required String kind,
    required String title, required String message});
}

class AndroidNoticeBridge implements NoticeBridge {
  static const _channel = MethodChannel('tradepilot/notifications_v1');

  @override
  Future<NoticeMemory> read() async {
    final raw = await _channel.invokeMethod<String>('readState');
    return raw == null ? const NoticeMemory() : NoticeMemory.fromJson(object(jsonDecode(raw)));
  }

  @override
  Future<void> write(NoticeMemory memory) async {
    final ok = await _channel.invokeMethod<bool>('writeState', {'data': jsonEncode(memory.toJson())});
    if (ok != true) throw const DashboardFailure('No se guardaron las preferencias de avisos.');
  }

  Future<AndroidNoticeStatus> _status(String method) async {
    final raw = await _channel.invokeMapMethod<String, dynamic>(method);
    return AndroidNoticeStatus.fromJson(object(raw));
  }

  @override
  Future<AndroidNoticeStatus> status() => _status('status');

  @override
  Future<AndroidNoticeStatus> requestPermission() => _status('requestPermission');

  @override
  Future<bool> post({required String tag, required String kind,
    required String title, required String message}) async {
    return await _channel.invokeMethod<bool>('show', {
      'tag': tag, 'kind': kind, 'title': title, 'message': message,
    }) ?? false;
  }
}
