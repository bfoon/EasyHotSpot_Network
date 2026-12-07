import 'dart:async';

import 'package:flutter/services.dart';

/// A failure from the tunnel, with a message fit for the screen.
class TunnelException implements Exception {
  final String code;
  final String message;
  TunnelException(this.code, this.message);

  /// The user said no to Android's "Connection request" dialog, or never saw it.
  bool get notAllowed => code == 'VPN_NOT_AUTHORIZED' || code == 'DENIED';

  @override
  String toString() => message;
}

/// How the tunnel is doing right now.
class TunnelStats {
  final bool up;
  final int rx, tx;
  final DateTime? handshake;
  TunnelStats({required this.up, this.rx = 0, this.tx = 0, this.handshake});

  /// WireGuard re-handshakes every 2 minutes while traffic flows; older than ~3 means the path is dead.
  Duration? get sinceHandshake => handshake == null ? null : DateTime.now().difference(handshake!);
}

/// EasyHotSpot's WireGuard tunnel (Android).  One tunnel at a time; [up] again replaces it.
class EhsTunnel {
  static const _ch = MethodChannel('gm.easysolutions/ehs_tunnel');
  static const _ev = EventChannel('gm.easysolutions/ehs_tunnel/state');

  /// 'up' / 'down' as Android reports it (e.g. "down" when another VPN app takes over).
  static Stream<String> get states => _ev.receiveBroadcastStream().map((e) => '$e');

  /// Shows Android's VPN permission dialog the first time; true once allowed.
  static Future<bool> prepare() async => await _call<bool>('prepare') ?? false;

  /// Brings the tunnel up with a wg-quick config. Throws [TunnelException].
  static Future<void> up(String wgQuickConfig) => _call('up', {'config': wgQuickConfig});

  static Future<void> down() => _call('down');

  static Future<TunnelStats> stats() async {
    final m = Map<String, dynamic>.from(await _call<Map>('stats') ?? const {});
    final hs = (m['handshake'] as num?)?.toInt() ?? 0;
    return TunnelStats(
      up: m['state'] == 'up',
      rx: (m['rx'] as num?)?.toInt() ?? 0,
      tx: (m['tx'] as num?)?.toInt() ?? 0,
      handshake: hs > 0 ? DateTime.fromMillisecondsSinceEpoch(hs) : null,
    );
  }

  static Future<String> version() async => await _call<String>('version') ?? '';

  static Future<T?> _call<T>(String method, [Map<String, dynamic>? args]) async {
    try {
      return await _ch.invokeMethod<T>(method, args);
    } on PlatformException catch (e) {
      throw TunnelException(e.code, e.message ?? 'The tunnel failed (${e.code}).');
    } on MissingPluginException {
      throw TunnelException('UNSUPPORTED', 'This phone build has no built-in tunnel.');
    }
  }
}
