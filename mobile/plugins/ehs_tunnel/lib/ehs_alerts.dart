import 'package:flutter/services.dart';

/// The file server chat's alerts: the phone's own notification sound, and a notification when the app is in the
/// background (Android: EhsAlerts.java). Elsewhere (iOS) the system alert sound and a tap of vibration.
class EhsAlerts {
  static const _ch = MethodChannel('gm.easysolutions/ehs_alerts');

  /// A new message: 'sound', 'vibrate' (the phone is on vibrate) or 'silent'. [soft]: quieter, no vibration
  /// (the chat you are reading).
  static Future<String> sound({bool soft = false}) async {
    try {
      return await _ch.invokeMethod<String>('sound', {'soft': soft}) ?? 'sound';
    } on MissingPluginException {
      await SystemSound.play(SystemSoundType.alert);
      if (!soft) await HapticFeedback.mediumImpact();
      return 'sound';
    } on PlatformException {
      return 'silent';
    }
  }

  /// A notification for chat [id] (one per chat; a newer one replaces it). false: notifications are not allowed.
  static Future<bool> notify(String id, String title, String text) async {
    try {
      return await _ch.invokeMethod<bool>('notify', {'id': id, 'title': title, 'text': text}) ?? false;
    } on MissingPluginException {
      return false;
    } on PlatformException {
      return false;
    }
  }

  /// The chat was opened: its notification goes.
  static Future<void> cancel(String id) async {
    try {
      await _ch.invokeMethod('cancel', {'id': id});
    } on MissingPluginException {
      // nothing to take away
    } on PlatformException {
      // nothing to take away
    }
  }
}
