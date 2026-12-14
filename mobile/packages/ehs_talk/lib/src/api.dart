import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:http/http.dart' as http;

import 'models.dart';

class TalkError implements Exception {
  final String message;
  final int status;
  TalkError(this.message, [this.status = 0]);
  bool get signedOut => status == 401;
  @override
  String toString() => message;
}

/// The box's Talk API (/talk/api/…). [base] is how this phone reaches the box: http://login.hotspot on the
/// customers' Wi-Fi, http://<tunnel address> in the EHS app.
class TalkApi {
  final String base;
  String? token;

  /// Sent with the sign-in only: the EHS app proves who the staff member is with its tunnel token.
  final Map<String, String> signInHeaders;
  final http.Client _c = http.Client();

  TalkApi(this.base, {this.token, this.signInHeaders = const {}});

  String get host => Uri.parse(base).host;
  String get wsUrl {
    final u = Uri.parse(base);
    return '${u.scheme == 'https' ? 'wss' : 'ws'}://${u.authority}/talk/ws';
  }

  Uri _u(String p) => Uri.parse('$base/talk/api/$p');
  Map<String, String> get _h => {
        if (token != null) 'Authorization': 'Talk $token',
        'Accept': 'application/json',
        'User-Agent': 'EHS-Talk-app/1',
      };

  /// how: voucher (code, password), member (user, password), guest, staff.
  Future<TalkMe> signIn(Map<String, dynamic> body) async {
    final j = await _send(() => _c.post(_u('signin'),
        headers: {..._h, ...signInHeaders, 'Content-Type': 'application/json'}, body: jsonEncode(body)));
    token = j['token'] as String;
    return TalkMe.fromJson(Map<String, dynamic>.from(j['me'] as Map));
  }

  Future<TalkMe> me() async => TalkMe.fromJson(Map<String, dynamic>.from((await get('me'))['me'] as Map));

  Future<TalkMe> updateMe({String? name, bool? discoverable}) async =>
      TalkMe.fromJson(Map<String, dynamic>.from((await post('me', {
        if (name != null) 'name': name,
        if (discoverable != null) 'discoverable': discoverable,
      }))['me'] as Map));

  Future<List<Chat>> chats() async =>
      ((await get('chats'))['chats'] as List).map((c) => Chat.fromJson(Map<String, dynamic>.from(c as Map))).toList();

  Future<List<Msg>> thread(String withNumber, {bool asSupport = false}) async =>
      ((await get('thread?with=${Uri.encodeComponent(withNumber)}${asSupport ? '&as=support' : ''}'))['messages'] as List)
          .map((m) => Msg.fromJson(Map<String, dynamic>.from(m as Map)))
          .toList();

  Future<Msg> send(String to, String text, {bool asSupport = false}) async => Msg.fromJson(Map<String, dynamic>.from(
      (await post('send', {'to': to, 'text': text, if (asSupport) 'as': 'support'}))['message'] as Map));

  /// A voice note (kind "voice", with its length) or a picture / file.
  Future<Msg> sendFile(String to, File file, {String kind = 'file', int seconds = 0, bool asSupport = false}) async {
    final rq = http.MultipartRequest('POST', _u('send'))
      ..headers.addAll(_h)
      ..fields['to'] = to
      ..fields['kind'] = kind
      ..fields['seconds'] = '$seconds'
      ..files.add(await http.MultipartFile.fromPath('file', file.path));
    if (asSupport) rq.fields['as'] = 'support';
    final j = await _send(() async => http.Response.fromStream(await _c.send(rq)), long: true);
    return Msg.fromJson(Map<String, dynamic>.from(j['message'] as Map));
  }

  /// Anything new since [since] (unix seconds)? Returns (now, chats or null).
  Future<(double, List<Chat>?)> poll(double since) async {
    final j = await get('poll?since=$since');
    final chats = j['news'] == true
        ? (j['chats'] as List).map((c) => Chat.fromJson(Map<String, dynamic>.from(c as Map))).toList()
        : null;
    return ((j['now'] as num).toDouble(), chats);
  }

  Future<List<Person>> directory(String q) async =>
      ((await get('directory?q=${Uri.encodeComponent(q)}'))['people'] as List)
          .map((p) => Person.fromJson(Map<String, dynamic>.from(p as Map)))
          .toList();

  Future<List<CallRow>> calls() async =>
      ((await get('calls'))['calls'] as List).map((c) => CallRow.fromJson(Map<String, dynamic>.from(c as Map))).toList();

  /// Staff: customers online now (with their numbers).
  Future<List<Map<String, dynamic>>> online() async =>
      ((await get('online'))['online'] as List).map((o) => Map<String, dynamic>.from(o as Map)).toList();

  Future<int> broadcast(String text, {bool onlineOnly = true}) async =>
      ((await post('broadcast', {'text': text, 'to': onlineOnly ? 'online' : 'all'}))['sent'] ?? 0) as int;

  Future<void> markRead(String withNumber, {bool asSupport = false}) =>
      post('read', {'with': withNumber, if (asSupport) 'as': 'support'});

  Future<void> signOut() async {
    try {
      await post('signout', {});
    } catch (_) {}
    token = null;
  }

  /// A voice note / picture address the players can open (they cannot send headers).
  String fileUrl(String path) => '$base$path?t=${Uri.encodeComponent(token ?? '')}';

  Future<Map<String, dynamic>> get(String p) => _send(() => _c.get(_u(p), headers: _h));

  Future<Map<String, dynamic>> post(String p, Map<String, dynamic> body) =>
      _send(() => _c.post(_u(p), headers: {..._h, 'Content-Type': 'application/json'}, body: jsonEncode(body)));

  Future<Map<String, dynamic>> _send(Future<http.Response> Function() call, {bool long = false}) async {
    http.Response r;
    try {
      r = await call().timeout(Duration(seconds: long ? 120 : 20));
    } on TimeoutException {
      throw TalkError('The box took too long to answer.');
    } on SocketException {
      throw TalkError('Cannot reach the box. Are you on its Wi-Fi?');
    } on http.ClientException {
      throw TalkError('The connection to the box was interrupted.');
    }
    Map<String, dynamic> j = {};
    try {
      final d = jsonDecode(utf8.decode(r.bodyBytes));
      if (d is Map) j = Map<String, dynamic>.from(d);
    } catch (_) {}
    if (r.statusCode >= 400) {
      throw TalkError('${j['error'] ?? 'The box answered with error ${r.statusCode}.'}', r.statusCode);
    }
    return j;
  }

  void close() => _c.close();
}
