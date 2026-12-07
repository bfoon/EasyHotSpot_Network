import 'package:easyhotspot_app/models.dart';
import 'package:flutter_test/flutter_test.dart';

// Made by the box (apps/link/services/tunnel.py app_payload) — the app must read it unchanged.
const sample = 'ehslink:eyJ2IjoxLCJuYW1lIjoiS3VuZGEgTmV0IiwiYm94IjoiRUhTLUFCQ0QtRUZHSC0yMzQ1LUpLTE0iLCJrIjoiQk9YS0VZQk9YS0VZQk9YS0VZQk9YS0VZQk9YS0VZQk9YS0VZQk9YS0VZPSIsImEiOiIxMC4yNTAuMTcuMi8zMiIsInAiOiJQSE9ORVBSSVZQSE9ORVBSSVZQSE9ORVBSSVZQSE9ORVBSSVZQSE9ORVA9IiwidCI6ImVoc2xfdGVzdCIsImciOiIxMC4yNTAuMTcuMSIsIm4iOlsiMTAuMjUwLjE3LjAvMjQiXSwiZSI6W1sibGFuIiwiMTkyLjE2OC4xLjEwOjUxODIxIl0sWyJyZWxheSIsInJlbGF5LmV4YW1wbGUuY29tOjQwMDAwIl1dLCJsIjpbImh0dHA6Ly8xOTIuMTY4LjEuMTAiXSwicm9sZSI6ImFkbWluIiwiZGV2IjoieCJ9';

void main() {
  test('reads the pairing code from the box', () {
    final b = BoxProfile.fromPairing(sample);
    expect(b.name, 'Kunda Net');
    expect(b.gateway, '10.250.17.1');
    expect(b.canChange, isTrue);
    expect(b.endpoints.map((e) => e.kind), ['lan', 'relay']);
  });

  test('builds a WireGuard config and tries the path that worked last first', () {
    final b = BoxProfile.fromPairing(sample);
    final conf = b.wgConfig(b.endpoints.last);
    expect(conf, contains('Endpoint = relay.example.com:40000'));
    expect(conf, contains('Address = 10.250.17.2/32'));
    b.lastPath = 'relay';
    expect(b.tryOrder().first.kind, 'relay');
    final again = BoxProfile.fromJson(b.toJson());
    expect(again.lastPath, 'relay');
  });

  test('refuses anything else', () {
    expect(() => BoxProfile.fromPairing('https://example.com'), throwsFormatException);
  });
}
