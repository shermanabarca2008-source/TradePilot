import 'dart:async';
import 'dart:convert';
import 'dart:io';

import '../models.dart';
import '../alerts/models.dart';

final _hostPattern = RegExp(
  r'^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.ts\.net$',
);
final _tokenPattern = RegExp(r'^[0-9a-f]{64}$');

class RemoteApi {
  RemoteApi(String host, String token)
    : _host = host, _token = token {
    if (!_hostPattern.hasMatch(host) || host.contains(RegExp(r'\s')) ||
        !_tokenPattern.hasMatch(token) || token.length != 64) {
      throw const DashboardFailure('Host privado o token inválido.');
    }
  }

  final String _host, _token;

  Future<Json> _request(String path, {bool pause = false}) async {
    const timeout = Duration(seconds: 12);
    const maxBytes = 512 * 1024;
    final client = HttpClient()
      ..connectionTimeout = timeout
      ..findProxy = (_) => 'DIRECT';
    try {
      return await (() async {
        final uri = Uri.https(_host, path);
        final request = pause ? await client.postUrl(uri) : await client.getUrl(uri);
        request.followRedirects = false;
        request.headers.set(HttpHeaders.authorizationHeader, 'Bearer $_token');
        request.headers.set(HttpHeaders.acceptHeader, 'application/json');
        if (pause) {
          request.headers.contentType = ContentType.json;
          request.write(jsonEncode({'paused': true}));
        }
        final response = await request.close();
        if (response.statusCode == HttpStatus.unauthorized) {
          throw const DashboardFailure('Token rechazado. Cierra sesión y comprueba el token.');
        }
        if (response.statusCode != HttpStatus.ok) {
          throw DashboardFailure('Servidor privado: HTTP ${response.statusCode}.');
        }
        if (response.headers.contentType?.mimeType != 'application/json' ||
            response.contentLength > maxBytes) invalid();
        final bytes = <int>[];
        await for (final chunk in response) {
          if (bytes.length + chunk.length > maxBytes) invalid();
          bytes.addAll(chunk);
        }
        return object(jsonDecode(utf8.decode(bytes)));
      })().timeout(timeout);
    } on DashboardFailure {
      rethrow;
    } catch (_) {
      // No presentar detalles de TLS, URI, cabeceras ni token en los errores.
      throw const DashboardFailure('Sin respuesta HTTPS válida. Comprueba Tailscale y el servidor.');
    } finally {
      client.close(force: true);
    }
  }

  Future<DashboardSnapshot> dashboard() async =>
      DashboardSnapshot.fromJson(await _request('/mobile/v1/dashboard'));
  Future<NoticeFeed> notices() async =>
      NoticeFeed.fromJson(await _request('/mobile/v1/notices'));

  Future<Json> monitor() async {
    final data = await _request('/mobile/v1/monitor/status');
    if (data['mode'] != 'paper' || data['monitor_only'] != true ||
        data['order_execution_enabled'] != false ||
        data['live_trading_enabled'] != false ||
        data['automatic_order_submission'] != false ||
        data['provider_network_used_for_status'] != false ||
        data['daily_limit'] != 12) invalid();
    intValue(data['daily_attempts']);
    intValue(data['daily_remaining']);
    dateValue(data['next_eligible_at_utc']);
    return data;
  }

  Future<void> pause() async {
    final data = await _request('/mobile/v1/settings/pause', pause: true);
    if (data['mode'] != 'paper' || data['order_execution_enabled'] != false ||
        data['live_trading_enabled'] != false || data['effective_paused'] != true ||
        object(data['settings'])['persistent_paused'] != true) invalid();
  }
}
