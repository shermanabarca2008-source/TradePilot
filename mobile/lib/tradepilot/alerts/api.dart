import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/foundation.dart';

import '../models.dart';
import 'models.dart';

class NoticeApi {
  static final endpoint = Uri.parse('http://127.0.0.1:8001/mobile/v1/notices');

  Future<NoticeFeed> load() async {
    if (!kDebugMode) {
      throw const DashboardFailure('Avisos USB habilitados solo en debug.');
    }
    const timeout = Duration(seconds: 8);
    const maxBytes = 256 * 1024;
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
          throw DashboardFailure('Servidor de avisos: HTTP ${response.statusCode}.');
        }
        if (response.headers.contentType?.mimeType != 'application/json' ||
            response.contentLength > maxBytes) invalid();
        final bytes = <int>[];
        await for (final chunk in response) {
          if (bytes.length + chunk.length > maxBytes) invalid();
          bytes.addAll(chunk);
        }
        return NoticeFeed.fromJson(object(jsonDecode(utf8.decode(bytes))));
      })().timeout(timeout);
    } on TimeoutException {
      throw const DashboardFailure('El servidor de avisos no respondió a tiempo.');
    } on SocketException {
      throw const DashboardFailure('Sin conexión USB con el servidor de avisos.');
    } on HttpException {
      throw const DashboardFailure('No se pudo leer el servidor de avisos.');
    } on FormatException {
      invalid();
    } finally {
      client.close(force: true);
    }
  }
}
