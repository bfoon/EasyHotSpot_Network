import 'dart:convert';

import 'package:flutter_secure_storage/flutter_secure_storage.dart';

import 'models.dart';

/// Paired boxes live in the phone's secure storage (Android Keystore / iOS Keychain): they hold private keys.
class BoxStore {
  static const _key = 'ehs.boxes.v1';
  final _s = const FlutterSecureStorage(aOptions: AndroidOptions(encryptedSharedPreferences: true));

  Future<List<BoxProfile>> load() async {
    final raw = await _s.read(key: _key);
    if (raw == null || raw.isEmpty) return [];
    try {
      return [for (final j in jsonDecode(raw) as List) BoxProfile.fromJson(Map<String, dynamic>.from(j as Map))];
    } catch (_) {
      return [];
    }
  }

  Future<void> save(List<BoxProfile> boxes) =>
      _s.write(key: _key, value: jsonEncode([for (final b in boxes) b.toJson()]));
}

/// Small app settings, kept next to the keys.
class Prefs {
  final _s = const FlutterSecureStorage(aOptions: AndroidOptions(encryptedSharedPreferences: true));

  Future<bool> lockEnabled() async => (await _s.read(key: 'ehs.lock')) == '1';
  Future<void> setLock(bool on) => _s.write(key: 'ehs.lock', value: on ? '1' : '0');

  Future<bool> vpnExplained() async => (await _s.read(key: 'ehs.vpn_explained')) == '1';
  Future<void> setVpnExplained() => _s.write(key: 'ehs.vpn_explained', value: '1');

  /// Chat: a sound for new messages (on unless switched off).
  Future<bool> chatSound() async => (await _s.read(key: 'ehs.chat_sound')) != '0';
  Future<void> setChatSound(bool on) => _s.write(key: 'ehs.chat_sound', value: on ? '1' : '0');

  /// Chat: Android 13+ asked once whether the app may show notifications.
  Future<bool> chatAsked() async => (await _s.read(key: 'ehs.chat_asked')) == '1';
  Future<void> setChatAsked() => _s.write(key: 'ehs.chat_asked', value: '1');
}
