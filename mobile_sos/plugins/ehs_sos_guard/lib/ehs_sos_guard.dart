import 'package:flutter/services.dart';

/// Background alerts for the EHS SOS app (Android: android/…/SosGuardPlugin.java).
///
/// While it is on, a small service listens to the box with the screen off: the siren plays on the alarm volume, the
/// alert shows on the lock screen with "I'm coming" / "I'm safe" buttons, voice notes are announced. Elsewhere
/// (iOS, tests) every call does nothing and answers false / null.
class SosGuard {
  static const _ch = MethodChannel('gm.easysolutions/ehs_sos_guard');

  static Future<Object?> _call(String method, [Map<String, Object?>? args]) async {
    try {
      return await _ch.invokeMethod<Object>(method, args);
    } on MissingPluginException {
      return null;
    } on PlatformException {
      return null;
    }
  }

  /// Background alerts on, for the box at [base] (e.g. http://login.hotspot) with this phone's [token].
  static Future<bool> start({required String base, required String token, String area = '', String ua = ''}) async =>
      await _call('start', {'base': base, 'token': token, 'area': area, 'ua': ua}) == true;

  static Future<void> stop() async {
    await _call('stop');
  }

  /// {running, on, state (listening / away / signin / off), last (ms), notifications, battery, fullScreen, siren}
  static Future<Map<String, Object?>> status() async {
    final m = await _call('status');
    return m is Map ? Map<String, Object?>.from(m) : <String, Object?>{};
  }

  /// The app saw a new alert first: the siren rings once for it (false when it already rang).
  static Future<bool> ring(String id, String level) async => await _call('ring', {'id': id, 'level': level}) == true;

  static Future<void> siren(bool on, {int seconds = 60}) async {
    await _call('siren', {'on': on, 'seconds': seconds});
  }

  /// The alert a notification was tapped for ("voice" for a voice note), once; null when none.
  static Future<String?> opened() async {
    final v = await _call('opened');
    return v is String && v.isNotEmpty ? v : null;
  }

  static Future<void> cancel(String id) async {
    await _call('cancel', {'id': id});
  }

  /// Android's page "let this app run in the background" (battery optimisation).
  static Future<void> askBattery() async {
    await _call('askBattery');
  }

  /// Android 14+: the page that allows alerts to open full screen over the lock screen.
  static Future<void> fullScreenSettings() async {
    await _call('fullScreenSettings');
  }

  /// Talk to the box over the Wi-Fi, also while Android sends the internet over mobile data (a hotspot before its
  /// voucher is not Android's default network). true: on the Wi-Fi now. The plugin does it by itself when it starts;
  /// asking again before looking for the box makes sure of it.
  static Future<bool> useWifi() async => await _call('wifi') == true;

  /// The Wi-Fi's gateway address — the box itself on most EasyHotSpot networks.
  static Future<String?> gateway() async {
    final v = await _call('gateway');
    return v is String && v.isNotEmpty ? v : null;
  }

  /// What the Wi-Fi says about itself: {ip (this phone), gateway, dhcp (its DHCP server), dns [servers], portal (the
  /// captive-portal address it announced)} — where the box may be. Empty: no Wi-Fi.
  static Future<Map<String, Object?>> hints() async {
    final v = await _call('hints');
    return v is Map ? Map<String, Object?>.from(v) : <String, Object?>{};
  }

  /// A spot in the phone's map app (false when there is none).
  static Future<bool> showOnMap(double lat, double lon) async =>
      await _call('view', {'url': 'geo:$lat,$lon?q=$lat,$lon'}) == true;

  /// The phone's dialler with [number] — calling works without the Wi-Fi.
  static Future<void> dial(String number) async {
    await _call('dial', {'number': number});
  }
}
