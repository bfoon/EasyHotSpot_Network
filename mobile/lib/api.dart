import 'dart:convert';

import 'package:http/http.dart' as http;

import 'models.dart';

class ApiError implements Exception {
  final String message;
  ApiError(this.message);
  @override
  String toString() => message;
}

/// The box's mobile API, reached through the tunnel at its tunnel address.  The token only works there.
class Api {
  final BoxProfile box;
  Api(this.box);

  Uri _u(String p) => Uri.parse('http://${box.gateway}/api/v1/m/$p');
  Map<String, String> get _h => {'Authorization': 'Link ${box.token}', 'Content-Type': 'application/json'};

  Future<Map<String, dynamic>> get(String p) async {
    final r = await http.get(_u(p), headers: _h).timeout(const Duration(seconds: 15));
    return _decode(r);
  }

  Future<Map<String, dynamic>> post(String p, [Map<String, dynamic>? body]) async {
    final r = await http.post(_u(p), headers: _h, body: jsonEncode(body ?? {})).timeout(const Duration(seconds: 60));
    return _decode(r);
  }

  Map<String, dynamic> _decode(http.Response r) {
    Map<String, dynamic> j = {};
    try {
      j = Map<String, dynamic>.from(jsonDecode(utf8.decode(r.bodyBytes)) as Map);
    } catch (_) {}
    if (r.statusCode >= 400) {
      throw ApiError((j['error'] ?? j['detail'] ?? 'Error ${r.statusCode}').toString());
    }
    return j;
  }
}
