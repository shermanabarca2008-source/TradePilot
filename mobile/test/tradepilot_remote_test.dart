import 'package:flutter_test/flutter_test.dart';

import '../lib/tradepilot/models.dart';
import '../lib/tradepilot/remote/api.dart';

void main() {
  final token = List.filled(64, 'a').join();
  test('acepta únicamente host privado y token válido', () {
    expect(() => RemoteApi('tradepilot.personal.ts.net', token), returnsNormally);
  });
  test('rechaza URLs, puertos, espacios, IPs y hosts ajenos', () {
    for (final host in [
      'https://tradepilot.personal.ts.net', 'tradepilot.personal.ts.net:443',
      'tradepilot.personal.ts.net/path', 'tradepilot.personal.ts.net\n',
      '127.0.0.1', 'example.org', 'tradepilot.personal.ts.net.example.org',
      'tradepilot.personal.ts.net@evil.org', '',
    ]) {
      expect(() => RemoteApi(host, token), throwsA(isA<DashboardFailure>()));
    }
  });
  test('rechaza token vacío, inválido o demasiado largo', () {
    for (final bad in ['', 'secret', '${token}a', '${token.substring(1)}g']) {
      expect(() => RemoteApi('tradepilot.personal.ts.net', bad),
          throwsA(isA<DashboardFailure>()));
    }
  });
}
