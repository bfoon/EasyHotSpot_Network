import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:math' as math;

import 'package:http/http.dart' as http;

/// The box's community emergency API (/sos/… on the box: apps/panic/public.py) and what it sends back.

const appVersion = String.fromEnvironment('EHS_VERSION', defaultValue: '1.0.2');
const appBuild = String.fromEnvironment('EHS_BUILD', defaultValue: '0');

/// The box shows "app" next to phones that send this (SosDevice.uses_app).
const userAgent = 'EHS-SOS/$appVersion (Android; build $appBuild)';

class SosError implements Exception {
  final String message;
  final int status;
  final bool _reached;
  SosError(this.message, [this.status = 0, this._reached = false]);
  bool get signedOut => status == 401;

  /// Something answered at that address (a router's page, another server) — it just was not the box.
  bool get reached => _reached || status > 0;
  @override
  String toString() => message;
}

String _s(Object? v) => v == null ? '' : v.toString();
int _i(Object? v) => v is num ? v.toInt() : int.tryParse(_s(v)) ?? 0;
double? _d(Object? v) => v is num ? v.toDouble() : double.tryParse(_s(v));
DateTime? _t(Object? v) => _s(v).isEmpty ? null : DateTime.tryParse(_s(v));
Map<String, dynamic> _m(Object? v) => v is Map ? Map<String, dynamic>.from(v) : <String, dynamic>{};
List<Map<String, dynamic>> _l(Object? v) => v is List ? v.map(_m).toList() : <Map<String, dynamic>>[];

class Contact {
  final String name, number;
  const Contact(this.name, this.number);
  factory Contact.fromJson(Map<String, dynamic> j) => Contact(_s(j['name']), _s(j['number']));
  Map<String, String> toJson() => {'name': name, 'number': number};
}

/// The place: its name, the numbers to call, landmarks, what to do — and how the box knows this phone.
class SosInfo {
  final String title, area, instructions, who;
  final List<Contact> contacts;
  final List<String> places;
  final int hold, voiceSeconds;
  final String myName, myPhone;
  final bool responder, blocked;

  SosInfo({
    required this.title,
    required this.area,
    required this.instructions,
    required this.who,
    required this.contacts,
    required this.places,
    required this.hold,
    required this.voiceSeconds,
    required this.myName,
    required this.myPhone,
    required this.responder,
    required this.blocked,
  });

  factory SosInfo.fromJson(Map<String, dynamic> j) {
    final me = _m(j['me']);
    return SosInfo(
      title: _s(j['title']).isEmpty ? 'Community emergency' : _s(j['title']),
      area: _s(j['area']),
      instructions: _s(j['instructions']),
      who: _s(j['who']),
      contacts: _l(j['contacts']).map(Contact.fromJson).where((c) => c.number.isNotEmpty).toList(),
      places: (j['places'] is List ? j['places'] as List : const []).map(_s).where((p) => p.isNotEmpty).toList(),
      hold: math.max(1, math.min(5, _i(j['hold']))),
      voiceSeconds: _i(j['voice_seconds']) > 0 ? _i(j['voice_seconds']) : 60,
      myName: _s(me['name']),
      myPhone: _s(me['phone']),
      responder: me['responder'] == true,
      blocked: me['blocked'] == true,
    );
  }
}

class Counts {
  final int coming, safe, need, seen;
  const Counts(this.coming, this.safe, this.need, this.seen);
  factory Counts.fromJson(Map<String, dynamic> j) => Counts(_i(j['coming']), _i(j['safe']), _i(j['need']), _i(j['seen']));
}

class Alert {
  final String id, kind, icon, level, status, title, text, place, network, partner, from, answer, phone;
  final DateTime? at;
  final bool mine, official, hasSpot;
  final double? lat, lon, accuracy;
  final Counts counts;

  Alert({
    required this.id,
    required this.kind,
    required this.icon,
    required this.level,
    required this.status,
    required this.title,
    required this.text,
    required this.place,
    required this.network,
    required this.partner,
    required this.from,
    required this.answer,
    required this.phone,
    required this.at,
    required this.mine,
    required this.official,
    required this.hasSpot,
    required this.lat,
    required this.lon,
    required this.accuracy,
    required this.counts,
  });

  factory Alert.fromJson(Map<String, dynamic> j) => Alert(
        id: _s(j['id']),
        kind: _s(j['kind']),
        icon: _s(j['icon']).isEmpty ? '🆘' : _s(j['icon']),
        level: _s(j['level']).isEmpty ? 'emergency' : _s(j['level']),
        status: _s(j['status']),
        title: _s(j['title']),
        text: _s(j['text']),
        place: _s(j['place']),
        network: _s(j['network']),
        partner: _s(j['partner']),
        from: _s(j['from']),
        answer: _s(j['answer']),
        phone: _s(j['phone']),
        at: _t(j['at']),
        mine: j['mine'] == true,
        official: j['official'] == true,
        hasSpot: j['has_spot'] == true,
        lat: _d(j['lat']),
        lon: _d(j['lon']),
        accuracy: _d(j['accuracy']),
        counts: Counts.fromJson(_m(j['counts'])),
      );

  bool get active => status == 'active';
  bool get open => status == 'active' || status == 'handled';

  /// "I'm safe / I need help" (a check-in, an official emergency) — otherwise "I'm coming".
  bool get asksSafe => kind == 'checkin' || (official && kind != 'clear' && (level == 'emergency' || level == 'warning'));

  /// The siren (emergencies, warnings, drills) — check-ins, all-clear and information get the phone's own sound.
  bool get loud => kind != 'checkin' && kind != 'clear' && level != 'info';

  int get rank => const {'emergency': 3, 'warning': 2, 'info': 1, 'drill': 0}[level] ?? 0;

  String get where => [place, network.isEmpty ? '' : '$network Wi-Fi', partner.isEmpty ? '' : 'at $partner']
      .where((s) => s.isNotEmpty)
      .join(' · ');

  String get levelLabel => const {
        'emergency': 'EMERGENCY',
        'warning': 'WARNING',
        'info': 'INFORMATION',
        'drill': 'DRILL — PRACTICE ONLY'
      }[level] ??
      'ALERT';

  /// Should this phone ring for it? The web app's rule: active, someone else's, under 30 minutes old, and (a
  /// check-in) not answered yet.
  bool ringsAt(DateTime? now) {
    if (!active || mine) return false;
    if (kind == 'checkin' && answer.isNotEmpty) return false;
    final a = at, n = now;
    if (a != null && n != null && n.difference(a).inMinutes >= 30) return false;
    return true;
  }
}

class VoiceMsg {
  final String id, from, url, alert, network;
  final int seconds;
  final DateTime? at, expires;
  final bool mine;
  VoiceMsg({
    required this.id,
    required this.from,
    required this.url,
    required this.alert,
    required this.network,
    required this.seconds,
    required this.at,
    required this.expires,
    required this.mine,
  });
  factory VoiceMsg.fromJson(Map<String, dynamic> j) => VoiceMsg(
        id: _s(j['id']),
        from: _s(j['from']),
        url: _s(j['url']),
        alert: _s(j['alert']),
        network: _s(j['network']),
        seconds: _i(j['seconds']),
        at: _t(j['at']),
        expires: _t(j['expires']),
        mine: j['mine'] == true,
      );
}

class Feed {
  final int v, listening;
  final DateTime? now;
  final List<Alert> alerts;
  final List<VoiceMsg> voice;
  Feed({required this.v, required this.listening, required this.now, required this.alerts, required this.voice});
  factory Feed.fromJson(Map<String, dynamic> j) => Feed(
        v: _i(j['v']),
        listening: _i(j['listening']),
        now: _t(j['now']),
        alerts: _l(j['alerts']).map(Alert.fromJson).toList(),
        voice: _l(j['voice']).map(VoiceMsg.fromJson).toList(),
      );

  Alert? byId(String id) {
    for (final a in alerts) {
      if (a.id == id) return a;
    }
    return null;
  }

  /// This phone's own alert that is still open (after pressing SOS).
  Alert? get mine {
    for (final a in alerts) {
      if (a.mine && a.open) return a;
    }
    return null;
  }
}

class Hello {
  final SosInfo info;
  final Feed feed;
  final String? token;
  Hello(this.info, this.feed, this.token);
}

/// Where the box may be, in the order to try: what the person typed, the address that worked last time, the Wi-Fi's
/// gateway, what the Wi-Fi says about itself (wifiHints: its DHCP server, DNS servers, captive-portal address), then
/// the names every EasyHotSpot box answers on its own Wi-Fi.
List<String> candidates({String? saved, String? typed, String? gateway, List<String> hints = const []}) {
  final out = <String>[];
  void add(String? raw) {
    var t = (raw ?? '').trim();
    if (t.isEmpty) return;
    if (!t.contains('://')) t = 'http://$t';
    final u = Uri.tryParse(t);
    if (u == null || u.host.isEmpty) return;
    final c = '${u.scheme}://${u.authority}';
    if (!out.contains(c)) out.add(c);
  }

  add(typed);
  add(saved);
  add(gateway);
  hints.forEach(add);
  add('http://login.hotspot');
  add('http://login.wifi');
  return out;
}

bool _private(String ip) {
  final p = ip.split('.').map(int.tryParse).toList();
  if (p.length != 4 || p.any((x) => x == null || x < 0 || x > 255)) return false;
  final a = p[0]!, b = p[1]!;
  return a == 10 || (a == 172 && b >= 16 && b < 32) || (a == 192 && b == 168) || (a == 100 && b >= 64 && b < 128);
}

/// The Wi-Fi's own hints (SosGuard.hints) as places to look: its DHCP server (the box on its own hotspot, and on a
/// MikroTik that lets the box hand out addresses), its DNS servers and its captive-portal address — local ones only:
/// 8.8.8.8 is never the box.
List<String> wifiHints(Map<String, Object?> h) {
  final out = <String>[];
  void ip(Object? v) {
    final s = v?.toString() ?? '';
    if (_private(s) && !out.contains('http://$s')) out.add('http://$s');
  }

  ip(h['dhcp']);
  final dns = h['dns'];
  if (dns is List) dns.forEach(ip);
  final portal = Uri.tryParse(h['portal']?.toString() ?? '');
  if (portal != null && portal.host.isNotEmpty && portal.scheme == 'http') {
    final c = '${portal.scheme}://${portal.authority}';
    if (!out.contains(c)) out.add(c);
  }
  return out;
}

/// What looking at one address found (SosApi.probe).
class Probe {
  final String base;

  /// the box's SOS pulse answered: the box
  final bool box;

  /// something answered (a router's page, another server), or the box itself
  final bool reached;
  final String why;
  const Probe(this.base, {this.box = false, this.reached = false, this.why = ''});
}

/// Why an address did not answer, in words for the screen.
String whyNot(Object e) {
  if (e is TimeoutException) return 'no answer';
  if (e is SocketException) {
    final m = '${e.message} ${e.osError?.message ?? ''}'.toLowerCase();
    final code = e.osError?.errorCode ?? 0;
    if (m.contains('host lookup') || m.contains('no address associated')) return 'name not found on this Wi-Fi';
    if (code == 111 || m.contains('refused')) return 'refused';
    if (code == 113 || code == 101 || m.contains('unreachable')) return 'no way there from this Wi-Fi';
    return 'can\'t reach it';
  }
  if (e is SosError) return e.message;
  return 'can\'t reach it';
}

/// The box behind a router. A MikroTik that shows the box's portal says on its own login page where the box is: a copy
/// of the portal carries `window.EHS_SOS_BASE="http://…"` (the live emergency button), the live hand-off sends phones to
/// `http://…/portal/r/…`, a TapTap design links its SOS block to `http://…/sos/`. → "http://host[:port]" or null.
String? boxFromPage(String html) {
  final patterns = [
    RegExp(r'''EHS_SOS_BASE\s*=\s*["'](https?://[^"'/\s]+)'''),
    RegExp(r'''["'](https?://[^"'/\s]+)/portal/r/'''),
    RegExp(r'''["'](https?://[^"'/\s]+)/sos/'''),
  ];
  for (final p in patterns) {
    final m = p.firstMatch(html);
    if (m != null) return m.group(1);
  }
  return null;
}

class SosApi {
  final String base;
  String token;
  final http.Client _c = http.Client();

  SosApi(this.base, {this.token = ''});

  Map<String, String> get _h => {
        'Accept': 'application/json',
        'User-Agent': userAgent,
        if (token.isNotEmpty) 'Authorization': 'Sos $token',
      };

  Uri _u(String path) => Uri.parse('$base$path');

  /// A path from the box ("/sos/api/voice/…") as a full address.
  String url(String path) => path.startsWith('http') ? path : '$base$path';

  Future<Map<String, dynamic>> _json(Future<http.Response> Function() send, {int seconds = 10}) async {
    late http.Response r;
    try {
      r = await send().timeout(Duration(seconds: seconds));
    } on TimeoutException {
      throw SosError('The box does not answer.');
    } on SocketException catch (e) {
      throw SosError('Not connected to the box (${whyNot(e)}).');
    } on http.ClientException {
      throw SosError('Not connected to the box.');
    }
    var j = <String, dynamic>{};
    try {
      final d = jsonDecode(utf8.decode(r.bodyBytes));
      if (d is Map) j = Map<String, dynamic>.from(d);
    } catch (_) {
      // not JSON: a router's page, a proxy's error
    }
    if (r.statusCode >= 400) {
      final msg = _s(j['error']);
      throw SosError(msg.isNotEmpty ? msg : 'The box answered ${r.statusCode}.', r.statusCode);
    }
    return j;
  }

  Future<Map<String, dynamic>> get(String path, {int seconds = 10}) =>
      _json(() => _c.get(_u(path), headers: _h), seconds: seconds);

  Future<Map<String, dynamic>> post(String path, Map<String, Object?> body, {int seconds = 10}) => _json(
      () => _c.post(_u(path), headers: {..._h, 'Content-Type': 'application/json'}, body: jsonEncode(body)),
      seconds: seconds);

  /// The box behind the router at [routerBase]: read the router's login page (what a phone sees before it logs in)
  /// for the box's address. null: the router does not say (its own page) or does not answer.
  static Future<String?> boxBehind(String routerBase, {int seconds = 4}) async {
    final c = http.Client();
    try {
      for (final path in const ['/login', '/']) {
        try {
          final r = await c
              .get(Uri.parse('$routerBase$path'), headers: {'User-Agent': userAgent, 'Accept': 'text/html'})
              .timeout(Duration(seconds: seconds));
          final b = boxFromPage(utf8.decode(r.bodyBytes, allowMalformed: true));
          if (b != null) return b;
        } catch (_) {
          // not this page
        }
      }
      return null;
    } finally {
      c.close();
    }
  }

  /// Is the box at [base]? A GET of its pulse (a tiny file — nothing is made on the box), so every address can be
  /// asked at once. A router's login page or another server answers too, but not with the pulse.
  static Future<Probe> probe(String base, {int seconds = 4}) async {
    final c = http.Client();
    try {
      final r = await c
          .get(Uri.parse('$base/sos/pulse'), headers: {'User-Agent': userAgent, 'Accept': 'application/json'})
          .timeout(Duration(seconds: seconds));
      Object? j;
      try {
        j = jsonDecode(utf8.decode(r.bodyBytes));
      } catch (_) {
        j = null;
      }
      if (r.statusCode == 200 && j is Map && j['v'] is num) return Probe(base, box: true, reached: true);
      return Probe(base, reached: true, why: r.statusCode == 404 ? 'answers, but has no emergency app' : 'answers, but is not the box');
    } catch (e) {
      return Probe(base, why: whyNot(e));
    } finally {
      c.close();
    }
  }

  /// The box's pulse: a number that changes whenever something happened. null: not an SOS box.
  Future<int?> pulse({int seconds = 4}) async {
    final j = await get('/sos/pulse', seconds: seconds);
    final v = j['v'];
    return v is num ? v.toInt() : null;
  }

  /// The app opens (and every minute): the place, the numbers, the feed — and a token the first time.
  Future<Hello> hello({String? name, String? phone, int seconds = 10}) async {
    final j = await post(
        '/sos/api/hello',
        {
          'token': token,
          'secure': true, // voice, location and notifications all work in the app
          if (name != null) 'name': name,
          if (phone != null) 'phone': phone,
        },
        seconds: seconds);
    final t = _s(j['token']);
    if (t.isNotEmpty) token = t;
    if (j['info'] is! Map || j['feed'] is! Map) throw SosError('This is not an EasyHotSpot emergency box.', 0, true);
    return Hello(SosInfo.fromJson(_m(j['info'])), Feed.fromJson(_m(j['feed'])), t.isEmpty ? null : t);
  }

  Future<Feed> feed() async => Feed.fromJson(await get('/sos/api/feed'));

  Future<Alert> panic({String kind = 'help', String text = '', String place = ''}) async {
    final j = await post('/sos/api/panic', {'kind': kind, 'text': text, 'place': place});
    return Alert.fromJson(_m(j['alert']));
  }

  /// update (kind, text, place, lat, lon, accuracy) · cancel · coming · safe · need · seen · note (text)
  Future<Alert> act(String id, String action, [Map<String, Object?> more = const {}]) async {
    final j = await post('/sos/api/alerts/$id', {'action': action, ...more});
    return Alert.fromJson(_m(j['alert']));
  }

  Future<void> sendVoice(File file, int seconds, {String? alert}) async {
    final rq = http.MultipartRequest('POST', _u('/sos/api/voice'))
      ..headers.addAll(_h)
      ..fields['seconds'] = '$seconds'
      ..files.add(await http.MultipartFile.fromPath('audio', file.path, filename: 'voice.m4a'));
    if (alert != null) rq.fields['alert'] = alert;
    await _json(() async => http.Response.fromStream(await _c.send(rq)), seconds: 60);
  }
}

// ───────────────────────────── helpers the screens use

/// Metres between two points on the earth.
double distance(double lat1, double lon1, double lat2, double lon2) {
  const r = 6371000.0;
  double rad(double d) => d * math.pi / 180;
  final dLat = rad(lat2 - lat1), dLon = rad(lon2 - lon1);
  final a = math.sin(dLat / 2) * math.sin(dLat / 2) +
      math.cos(rad(lat1)) * math.cos(rad(lat2)) * math.sin(dLon / 2) * math.sin(dLon / 2);
  return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a));
}

/// Degrees from north (0–360) to go from the first point to the second.
double bearing(double lat1, double lon1, double lat2, double lon2) {
  double rad(double d) => d * math.pi / 180;
  final y = math.sin(rad(lon2 - lon1)) * math.cos(rad(lat2));
  final x = math.cos(rad(lat1)) * math.sin(rad(lat2)) - math.sin(rad(lat1)) * math.cos(rad(lat2)) * math.cos(rad(lon2 - lon1));
  return (math.atan2(y, x) * 180 / math.pi + 360) % 360;
}

String compass(double deg) =>
    const ['north', 'north-east', 'east', 'south-east', 'south', 'south-west', 'west', 'north-west'][((deg + 22.5) % 360) ~/ 45];

String metres(double m) => m < 1000 ? '${(m / 10).round() * 10} m' : '${(m / 1000).toStringAsFixed(m < 10000 ? 1 : 0)} km';

String ago(DateTime? t, [DateTime? now]) {
  if (t == null) return '';
  final s = (now ?? DateTime.now()).difference(t).inSeconds;
  if (s < 60) return 'just now';
  if (s < 3600) return '${s ~/ 60} min ago';
  if (s < 86400) return '${s ~/ 3600} h ago';
  return '${s ~/ 86400} d ago';
}

String mmss(int seconds) => '${seconds ~/ 60}:${(seconds % 60).toString().padLeft(2, '0')}';
