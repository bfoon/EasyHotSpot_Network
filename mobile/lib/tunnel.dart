import 'dart:async';
import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:http/http.dart' as http;
import 'package:wireguard_flutter/wireguard_flutter.dart';

import 'models.dart';

enum TunnelState { off, connecting, on, failed }

/// Brings up the WireGuard tunnel to one box and finds the path that works:
/// office network → internet (direct) → relay.  Each try is checked by reaching the box *through* the
/// tunnel, so "connected" always means the box answered, not just that Android started a VPN.
class Tunnel extends ChangeNotifier {
  final _wg = WireGuardFlutter.instance;
  bool _ready = false;
  TunnelState state = TunnelState.off;
  BoxProfile? box;
  Endpoint? path;
  String message = '';
  Timer? _watch;

  bool get nativeTunnel => Platform.isAndroid; // iPhone: the WireGuard app carries the tunnel (README)

  Future<void> _init() async {
    if (_ready) return;
    await _wg.initialize(interfaceName: 'ehs');
    _ready = true;
  }

  Future<bool> _boxAnswers(BoxProfile b, {Duration timeout = const Duration(seconds: 5)}) async {
    final end = DateTime.now().add(timeout);
    while (DateTime.now().isBefore(end)) {
      try {
        final r = await http.get(Uri.parse('http://${b.gateway}/healthz')).timeout(const Duration(seconds: 2));
        if (r.statusCode < 500) return true;
      } catch (_) {}
      await Future.delayed(const Duration(milliseconds: 500));
    }
    return false;
  }

  Future<bool> connect(BoxProfile b) async {
    _watch?.cancel();
    box = b;
    state = TunnelState.connecting;
    message = 'Connecting…';
    notifyListeners();
    if (!nativeTunnel) {
      // the WireGuard app must be on with this box's profile
      final ok = await _boxAnswers(b, timeout: const Duration(seconds: 4));
      state = ok ? TunnelState.on : TunnelState.failed;
      message = ok ? 'Through the WireGuard app' : 'Switch on this box in the WireGuard app, then try again.';
      notifyListeners();
      return ok;
    }
    try {
      await _init();
    } catch (e) {
      state = TunnelState.failed;
      message = 'VPN not allowed: $e';
      notifyListeners();
      return false;
    }
    for (final ep in b.tryOrder()) {
      message = 'Trying ${ep.label}…';
      notifyListeners();
      try {
        await _wg.stopVpn();
      } catch (_) {}
      try {
        await _wg.startVpn(
          serverAddress: ep.address,
          wgQuickConfig: b.wgConfig(ep),
          providerBundleIdentifier: 'gm.easysolutions.easyhotspot.WGExtension',
        );
      } catch (e) {
        message = 'VPN refused: $e';
        continue;
      }
      if (await _boxAnswers(b, timeout: Duration(seconds: ep.kind == 'lan' ? 4 : 8))) {
        path = ep;
        b.lastPath = ep.kind;
        state = TunnelState.on;
        message = ep.label;
        notifyListeners();
        _watch = Timer.periodic(const Duration(seconds: 20), (_) => _check());
        return true;
      }
    }
    state = TunnelState.failed;
    message = 'The box did not answer on any path. Is it online? Check System → Phone app & tunnel.';
    notifyListeners();
    return false;
  }

  Future<void> _check() async {
    final b = box;
    if (b == null || state != TunnelState.on) return;
    if (!await _boxAnswers(b, timeout: const Duration(seconds: 6))) {
      // network changed (Wi-Fi ↔ mobile data): find a path again
      await connect(b);
    }
  }

  Future<void> disconnect() async {
    _watch?.cancel();
    if (nativeTunnel && _ready) {
      try {
        await _wg.stopVpn();
      } catch (_) {}
    }
    state = TunnelState.off;
    path = null;
    message = '';
    notifyListeners();
  }
}
