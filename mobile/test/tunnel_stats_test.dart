import 'package:ehs_tunnel/ehs_tunnel.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  test('a fresh handshake is alive, an old one is stale', () {
    final fresh = TunnelStats(up: true, handshake: DateTime.now().subtract(const Duration(seconds: 30)));
    final old = TunnelStats(up: true, handshake: DateTime.now().subtract(const Duration(minutes: 5)));
    expect(fresh.sinceHandshake! < const Duration(minutes: 3), isTrue);
    expect(old.sinceHandshake! > const Duration(minutes: 3), isTrue);
    expect(TunnelStats(up: false).sinceHandshake, isNull);
  });

  test('a refused VPN is reported as "not allowed"', () {
    expect(TunnelException('VPN_NOT_AUTHORIZED', 'x').notAllowed, isTrue);
    expect(TunnelException('DNS_RESOLUTION_FAILURE', 'x').notAllowed, isFalse);
  });
}
