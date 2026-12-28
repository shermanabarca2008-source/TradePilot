import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/foundation.dart';

import 'models.dart';

/// No configurable remote hosts, keys, or write methods.
class DashboardApi {
  DashboardApi();

  static final Uri endpoint =
      Uri.parse('http://127.0.0.1:8001/mobile/v1/dashboard');

  Future<DashboardSnapshot> load() async {
    if (!kDebugMode) {
      throw const DashboardFailure('La conexión USB local solo está habilitada en debug.');
    }
    const timeout = Duration(seconds: 8);
    const maxBytes = 512 * 1024;
    final client = HttpClient()
      ..connectionTimeout = timeout
      ..findProxy = (_) => 'DIRECT';
    try {
      return await (() async {
        final request = await client.getUrl(endpoint);
        request.followRedirects = false;
        request.headers.set(HttpHeaders.acceptHeader, 'application/json');
        final response = await request.close();
        if (response.statusCode != HttpStatus.ok) {
          throw DashboardFailure(
            'El servidor local respondió HTTP ${response.statusCode}.',
          );
        }
        if (response.headers.contentType?.mimeType != 'application/json' ||
            response.contentLength > maxBytes) {
          invalid();
        }
        final bytes = <int>[];
        await for (final chunk in response) {
          if (bytes.length + chunk.length > maxBytes) invalid();
          bytes.addAll(chunk);
        }
        return DashboardSnapshot.fromJson(object(jsonDecode(utf8.decode(bytes))));
      })().timeout(timeout);
    } on TimeoutException {
      throw const DashboardFailure('El servidor local no respondió a tiempo.');
    } on SocketException {
      throw const DashboardFailure(
        'Sin conexión con FastAPI. Comprueba USB y adb reverse.',
      );
    } on HttpException {
      throw const DashboardFailure('No se pudo leer el servidor local.');
    } on FormatException {
      invalid();
    } finally {
      client.close(force: true);
    }
  }
}
