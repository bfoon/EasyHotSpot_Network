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
