import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:http/http.dart' as http;

import 'models.dart';

class ApiError implements Exception {
  final String message;
  final int status;
  ApiError(this.message, [this.status = 0]);

  /// The box no longer knows this phone (revoked on the box): pairing again is the only fix.
  bool get revoked => status == 401 || status == 403;

  @override
  String toString() => message;
}

/// The box's mobile API, reached through the tunnel at its tunnel address.  The token only works there.
class Api {
  final BoxProfile box;
  final http.Client _c = http.Client();
  Api(this.box);

  Uri _u(String p) => Uri.parse('http://${box.gateway}/api/v1/m/$p');
  Map<String, String> get _h => {
        'Authorization': 'Link ${box.token}',
        'Content-Type': 'application/json',
        'Accept': 'application/json',
        'User-Agent': 'EasyHotSpot-app/1',
      };

  Future<Map<String, dynamic>> get(String p) =>
      _send(() => _c.get(_u(p), headers: _h).timeout(const Duration(seconds: 15)));

  Future<Map<String, dynamic>> post(String p, [Map<String, dynamic>? body]) =>
      _send(() => _c.post(_u(p), headers: _h, body: jsonEncode(body ?? {})).timeout(const Duration(seconds: 60)));

  Future<Map<String, dynamic>> _send(Future<http.Response> Function() call) async {
    try {
      return _decode(await call());
    } on ApiError {
      rethrow;
    } on TimeoutException {
      throw ApiError('The box took too long to answer. The tunnel may have dropped — pull down to retry.');
    } on SocketException {
      throw ApiError('Cannot reach the box through the tunnel. Check your connection and try again.');
    } on http.ClientException {
      throw ApiError('The connection to the box was interrupted. Try again.');
    } on FormatException {
      throw ApiError('The box sent an answer this app does not understand. Update the app or the box.');
    }
  }

  Map<String, dynamic> _decode(http.Response r) {
    Map<String, dynamic> j = {};
    try {
      final d = jsonDecode(utf8.decode(r.bodyBytes));
      if (d is Map) j = Map<String, dynamic>.from(d);
    } catch (_) {}
    if (r.statusCode == 401 || r.statusCode == 403) {
      throw ApiError(
          (j['error'] ?? 'This phone is no longer allowed on the box. Pair it again: System → Phone app & tunnel.').toString(),
          r.statusCode);
    }
    if (r.statusCode >= 400) {
      throw ApiError((j['error'] ?? j['detail'] ?? 'The box answered with error ${r.statusCode}.').toString(), r.statusCode);
    }
    return j;
  }

  void close() => _c.close();
}
