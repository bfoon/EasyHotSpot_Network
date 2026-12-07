import 'dart:async';
import 'dart:io';

import 'package:ehs_tunnel/ehs_tunnel.dart';
import 'package:flutter/foundation.dart';
import 'package:http/http.dart' as http;

import 'models.dart';

enum TunnelState { off, connecting, on, failed }

/// Brings up the WireGuard tunnel to one box and finds the path that works:
/// office network → internet (direct) → relay.  Each try is checked by reaching the box *through* the
/// tunnel, so "connected" always means the box answered, not just that Android started a VPN.
///
/// A watchdog then keeps it alive: if the WireGuard handshake goes stale, the box stops answering, or
/// another VPN app takes over, it finds a path again by itself.
class Tunnel extends ChangeNotifier {
  TunnelState state = TunnelState.off;
  BoxProfile? box;
  Endpoint? path;
  String message = '';
  String? errorCode; // 'VPN_NOT_AUTHORIZED', … for the screens to offer the right fix
  TunnelStats? stats;
  DateTime? since;
  int reconnects = 0;

  Timer? _watch;
  StreamSubscription<String>? _android;
  bool _busy = false;

  bool get nativeTunnel => Platform.isAndroid; // iPhone: the WireGuard app carries the tunnel (README)

  void _set(TunnelState s, String m) {
    state = s;
    message = m;
    notifyListeners();
  }

  Future<bool> _boxAnswers(BoxProfile b, {Duration timeout = const Duration(seconds: 5)}) async {
    final end = DateTime.now().add(timeout);
    final c = http.Client();
    try {
      while (DateTime.now().isBefore(end)) {
        try {
          final r = await c.get(Uri.parse('http://${b.gateway}/healthz')).timeout(const Duration(seconds: 2));
          if (r.statusCode < 500) return true;
        } catch (_) {}
        await Future.delayed(const Duration(milliseconds: 400));
      }
      return false;
    } finally {
      c.close();
    }
  }

  Future<bool> connect(BoxProfile b, {bool quiet = false}) async {
    if (_busy) return false;
    _busy = true;
    try {
      return await _connect(b, quiet: quiet);
    } catch (e) {
      // never let a tunnel problem take the app down
      errorCode = 'FAILED';
      _set(TunnelState.failed, 'The tunnel could not start: $e');
      return false;
    } finally {
      _busy = false;
    }
  }

  Future<bool> _connect(BoxProfile b, {bool quiet = false}) async {
    _watch?.cancel();
    box = b;
    errorCode = null;
    if (!quiet) path = null;
    _set(TunnelState.connecting, quiet ? 'Reconnecting…' : 'Connecting…');

    if (!nativeTunnel) {
      // the WireGuard app must be on with this box's profile
      final ok = await _boxAnswers(b, timeout: const Duration(seconds: 4));
      if (ok) {
        since = DateTime.now();
        _set(TunnelState.on, 'Through the WireGuard app');
      } else {
        _set(TunnelState.failed, 'Switch on this box in the WireGuard app, then try again.');
      }
      return ok;
    }

    // Android's "Connection request" dialog (first time only)
    try {
      if (!await EhsTunnel.prepare()) {
        errorCode = 'VPN_NOT_AUTHORIZED';
        _set(TunnelState.failed, 'EasyHotSpot needs the VPN permission to reach your box privately.');
        return false;
      }
    } on TunnelException catch (e) {
      errorCode = e.code;
      _set(TunnelState.failed, e.message);
      return false;
    }

    String last = 'The box did not answer on any path. Is it online? Check System → Phone app & tunnel.';
    for (final ep in b.tryOrder()) {
      _set(TunnelState.connecting, 'Trying ${ep.label.toLowerCase()}…');
      try {
        await EhsTunnel.up(b.wgConfig(ep));
      } on TunnelException catch (e) {
        if (e.notAllowed) {
          errorCode = e.code;
          _set(TunnelState.failed, e.message);
          return false;
        }
        last = e.message;
        continue;
      }
      if (await _boxAnswers(b, timeout: Duration(seconds: ep.kind == 'lan' ? 4 : 8))) {
        path = ep;
        b.lastPath = ep.kind;
        since = DateTime.now();
        _set(TunnelState.on, ep.label);
        _startWatch();
        return true;
      }
    }
    try {
      await EhsTunnel.down();
    } catch (_) {}
    errorCode = 'NO_PATH';
    _set(TunnelState.failed, last);
    return false;
  }

  void _startWatch() {
    _watch?.cancel();
    _watch = Timer.periodic(const Duration(seconds: 15), (_) => _check());
    _android ??= EhsTunnel.states.listen((s) {
      // e.g. another VPN app was switched on: ours is gone
      if (s == 'down' && state == TunnelState.on && !_busy) _check();
    }, onError: (_) {});
  }

  Future<void> _check() async {
    final b = box;
    if (b == null || state != TunnelState.on || _busy) return;
    try {
      stats = await EhsTunnel.stats();
      notifyListeners();
    } catch (_) {}
    final stale = stats != null &&
        (!stats!.up || (stats!.sinceHandshake != null && stats!.sinceHandshake! > const Duration(minutes: 3)));
    if (stale || !await _boxAnswers(b, timeout: const Duration(seconds: 6))) {
      // network changed (Wi-Fi ↔ mobile data) or the path died: find one again
      reconnects++;
      await connect(b, quiet: true);
    }
  }

  /// For the tunnel sheet: refresh the numbers now.
  Future<void> refreshStats() async {
    if (!nativeTunnel || state != TunnelState.on) return;
    try {
      stats = await EhsTunnel.stats();
      notifyListeners();
    } catch (_) {}
  }

  Future<void> disconnect() async {
    _watch?.cancel();
    await _android?.cancel();
    _android = null;
    if (nativeTunnel) {
      try {
        await EhsTunnel.down();
      } catch (_) {}
    }
    path = null;
    stats = null;
    since = null;
    reconnects = 0;
    _set(TunnelState.off, '');
  }
}
