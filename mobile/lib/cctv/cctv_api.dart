import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:http/http.dart' as http;

import '../api.dart';
import '../models.dart';

/// The box's CCTV, through the private tunnel: /api/v1/cctv/…  (box module "cctv").
///
/// Live video: the box's streaming engine sends HLS to the phone (`/cctv/rtc/api/stream.m3u8`, a signed token in
/// the address because video players cannot add headers to every request); without the engine, pictures every
/// second.  Recordings stream with Range, so playback seeks.  Nothing of the cameras is ever opened to the internet.
class CctvApi {
  final BoxProfile box;
  final http.Client _c = http.Client();
  String? _token;
  DateTime _tokenAt = DateTime.fromMillisecondsSinceEpoch(0);
  Map<String, dynamic> me = const {};
  CctvApi(this.box);

  String get origin => 'http://${box.gateway}';
  String get base => '$origin/api/v1/cctv/';
  Uri u(String p) => Uri.parse(base + p);
  Map<String, String> get auth => {'Authorization': 'Link ${box.token}', 'User-Agent': 'EasyHotSpot-app/1'};
  Map<String, String> get _h => {...auth, 'Content-Type': 'application/json', 'Accept': 'application/json'};

  Future<Map<String, dynamic>> get(String p) => _send(() => _c.get(u(p), headers: _h).timeout(const Duration(seconds: 20)));
  Future<Map<String, dynamic>> post(String p, [Map<String, dynamic>? body]) =>
      _send(() => _c.post(u(p), headers: _h, body: jsonEncode(body ?? {})).timeout(const Duration(seconds: 60)));

  Future<Map<String, dynamic>> _send(Future<http.Response> Function() call) async {
    try {
      final r = await call();
      Map<String, dynamic> j = {};
      try {
        final d = jsonDecode(utf8.decode(r.bodyBytes));
        if (d is Map) j = Map<String, dynamic>.from(d);
      } catch (_) {}
      if (r.statusCode >= 400) {
        throw ApiError((j['error'] ?? j['detail'] ?? 'The box answered with error ${r.statusCode}.').toString(), r.statusCode);
      }
      return j;
    } on ApiError {
      rethrow;
    } on TimeoutException {
      throw ApiError('The box took too long to answer. Check the tunnel and try again.');
    } on SocketException {
      throw ApiError('Cannot reach the box through the tunnel.');
    } on http.ClientException {
      throw ApiError('The connection to the box was interrupted.');
    }
  }

  Future<Map<String, dynamic>> loadMe() async => me = await get('me');
  bool get engine => ((me['engine'] ?? const {}) as Map)['running'] == true;
  bool get canAct => me['can_act'] == true;

  /// A token for addresses the video player opens itself (HLS); renewed every few hours.
  Future<String> streamToken() async {
    if (_token == null || DateTime.now().difference(_tokenAt) > const Duration(hours: 5)) {
      final r = await get('token');
      _token = r['token'] as String;
      _tokenAt = DateTime.now();
    }
    return _token!;
  }

  Future<Uri> hls(String stream) async =>
      Uri.parse('$origin/cctv/rtc/api/stream.m3u8?src=${Uri.encodeQueryComponent(stream)}&mp4&t=${await streamToken()}');

  String snapshot(String camId, {bool big = false}) =>
      '${base}cameras/$camId/snapshot.jpg?size=${big ? 'big' : 'small'}&_=${DateTime.now().millisecondsSinceEpoch}';
  String abs(String path) => path.startsWith('http') ? path : '$origin$path';

  void close() => _c.close();
}
