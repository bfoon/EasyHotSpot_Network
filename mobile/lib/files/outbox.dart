import 'dart:convert';
import 'dart:io';
import 'dart:math';

import 'package:path_provider/path_provider.dart';

/// Chat messages written on this phone that the box has not confirmed yet. Each one is saved here before it is
/// sent and carries a client id the phone makes up: sending it again (after a slow or lost answer, or after the
/// app was closed) can never create a second message — the box answers with the one it already has.
class Outbox {
  final String box;
  Outbox(this.box);

  static String newId() {
    final r = Random.secure();
    return '${DateTime.now().millisecondsSinceEpoch.toRadixString(36)}-${List.generate(8, (_) => r.nextInt(36).toRadixString(36)).join()}';
  }

  Future<File> _file() async {
    final dir = await getApplicationSupportDirectory();
    final safe = box.replaceAll(RegExp(r'[^A-Za-z0-9]'), '_');
    return File('${dir.path}/chat-outbox-$safe.json');
  }

  Future<List<Map<String, dynamic>>> all() async {
    try {
      final f = await _file();
      if (!await f.exists()) return [];
      final d = jsonDecode(await f.readAsString());
      return [for (final x in (d as List)) Map<String, dynamic>.from(x as Map)];
    } catch (_) {
      return [];
    }
  }

  Future<void> _write(List<Map<String, dynamic>> list) async {
    final f = await _file();
    final tmp = File('${f.path}.tmp');
    await tmp.writeAsString(jsonEncode(list), flush: true);
    await tmp.rename(f.path);
  }

  Future<void> put(Map<String, dynamic> o) async {
    final list = (await all()).where((x) => x['client_id'] != o['client_id']).toList()..add(o);
    await _write(list);
  }

  Future<void> drop(String clientId) async {
    await _write((await all()).where((x) => x['client_id'] != clientId).toList());
  }
}
