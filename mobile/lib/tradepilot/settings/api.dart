import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/foundation.dart';

import '../models.dart';
import 'models.dart';

/// Fixed loopback endpoints and in-memory bearer only. No orders method.
abstract class ControlClient {
  Future<SettingsSnapshot> read(String token);
  Future<SettingsSnapshot> preferences(String token, Json body);
  Future<SettingsSnapshot> pause(String token);
  Future<SettingsSnapshot> resume(String token, SettingsSnapshot snapshot);
}

class LocalControlApi implements ControlClient {
  static final _read = Uri.parse('http://127.0.0.1:8001/mobile/v1/settings');
  static final _prefs = Uri.parse('http://127.0.0.1:8001/mobile/v1/settings/preferences');
  static final _pause = Uri.parse('http://127.0.0.1:8001/mobile/v1/settings/pause');
  static final tokenPattern = RegExp(r'^[0-9a-f]{64}$');

  @override
  Future<SettingsSnapshot> read(String token) => _request(_read, token);

  @override
  Future<SettingsSnapshot> preferences(String token, Json body) => _request(_prefs, token, body);

  @override
  Future<SettingsSnapshot> pause(String token) => _request(_pause, token, {'paused': true});

  @override
  Future<SettingsSnapshot> resume(String token, SettingsSnapshot snapshot) =>
      _request(_pause, token, snapshot.resumeBody());

  Future<SettingsSnapshot> _request(Uri endpoint, String token, [Json? body]) async {
    if (!kDebugMode) throw const ControlFailure('Control USB disponible solo en debug.');
    if (!tokenPattern.hasMatch(token)) throw const ControlFailure('Introduce el token local de 64 caracteres.');
    const timeout = Duration(seconds: 8);
    const maxBytes = 64 * 1024;
    final client = HttpClient()
      ..connectionTimeout = timeout
      ..findProxy = (_) => 'DIRECT';
    try {
      return await (() async {
        final request = body == null ? await client.getUrl(endpoint) : await client.postUrl(endpoint);
        request.followRedirects = false;
        request.headers.set(HttpHeaders.authorizationHeader, 'Bearer $token');
        request.headers.set(HttpHeaders.acceptHeader, 'application/json');
        if (body != null) {
          request.headers.contentType = ContentType.json;
          request.write(jsonEncode(body));
        }
        final response = await request.close();
        if (response.statusCode != HttpStatus.ok) {
          final code = response.statusCode;
          final text = switch(code) {
            401 => 'Token rechazado o revocado.',
            409 => 'La configuración cambió en otro proceso. Actualiza antes de guardar.',
            503 => 'Control no disponible. Verifica el instalador y estado local.',
            _ => 'El servidor de configuración respondió HTTP $code.',
          };
          throw ControlFailure(text, status: code);
        }
        if (response.headers.contentType?.mimeType != 'application/json' ||
            response.contentLength > maxBytes) invalid();
        final bytes = <int>[];
        await for (final chunk in response) {
          if (bytes.length + chunk.length > maxBytes) invalid();
          bytes.addAll(chunk);
        }
        return SettingsSnapshot.fromJson(object(jsonDecode(utf8.decode(bytes))));
      })().timeout(timeout);
    } on TimeoutException {
      throw const ControlFailure('Tiempo agotado. Consulta el estado antes de repetir.');
    } on SocketException {
      throw const ControlFailure('Sin conexión USB. Comprueba el servidor y adb reverse.');
    } on HttpException {
      throw const ControlFailure('No se confirmó la respuesta local.');
    } on FormatException {
      throw const ControlFailure('Respuesta de configuración inválida.');
    } on DashboardFailure {
      throw const ControlFailure('Respuesta fuera del contrato Paper de configuración.');
    } finally {
      client.close(force: true);
    }
  }
}
