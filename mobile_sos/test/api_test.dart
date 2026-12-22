import 'dart:async';
import 'dart:io';

import 'package:ehs_sos_app/api.dart';
import 'package:flutter_test/flutter_test.dart';

Map<String, dynamic> alert(Map<String, dynamic> over) => {
      'id': 'a1', 'kind': 'fire', 'icon': '🔥', 'level': 'emergency', 'status': 'active', 'title': 'Fire — Awa',
      'text': '', 'place': 'Main gate', 'network': 'Market', 'partner': '', 'at': '2026-12-21T10:00:00+00:00',
      'ended_at': null, 'from': 'Awa', 'mine': false, 'answer': '',
      'counts': {'coming': 2, 'safe': 0, 'need': 0, 'seen': 5}, 'has_spot': true, 'official': false,
      ...over,
    };

void main() {
  final now = DateTime.parse('2026-12-21T10:05:00+00:00');

  test('an alert from the box is read the way the web app reads it', () {
    final a = Alert.fromJson(alert({}));
    expect(a.where, 'Main gate · Market Wi-Fi');
    expect(a.counts.coming, 2);
    expect(a.loud, isTrue);
    expect(a.asksSafe, isFalse);
    expect(a.ringsAt(now), isTrue);
    expect(a.levelLabel, 'EMERGENCY');
    expect(a.lat, isNull); // the exact spot only goes to responders
  });

  test('which alerts ring', () {
    expect(Alert.fromJson(alert({'mine': true})).ringsAt(now), isFalse);
    expect(Alert.fromJson(alert({'status': 'ended'})).ringsAt(now), isFalse);
    expect(Alert.fromJson(alert({'at': '2026-12-21T09:20:00+00:00'})).ringsAt(now), isFalse); // 45 minutes old
    final checkin = Alert.fromJson(alert({'kind': 'checkin', 'level': 'info', 'official': true}));
    expect(checkin.ringsAt(now), isTrue);
    expect(checkin.loud, isFalse);
    expect(checkin.asksSafe, isTrue);
    expect(Alert.fromJson(alert({'kind': 'checkin', 'level': 'info', 'answer': 'safe'})).ringsAt(now), isFalse);
    expect(Alert.fromJson(alert({'kind': 'official', 'official': true, 'level': 'warning'})).asksSafe, isTrue);
    expect(Alert.fromJson(alert({'level': 'drill'})).rank, 0);
  });

  test('the feed and the place', () {
    final f = Feed.fromJson({
      'v': 17, 'now': '2026-12-21T10:05:00+00:00', 'listening': 12,
      'alerts': [alert({}), alert({'id': 'a2', 'mine': true, 'status': 'handled'})],
      'voice': [
        {'id': 'v1', 'from': 'Awa', 'seconds': 4, 'at': '2026-12-21T10:01:00+00:00', 'alert': null, 'network': 'Market',
         'expires': '2026-12-22T10:01:00+00:00', 'url': '/sos/api/voice/v1?t=abc', 'mine': false}
      ],
    });
    expect(f.v, 17);
    expect(f.byId('a1')?.title, 'Fire — Awa');
    expect(f.mine?.id, 'a2');
    expect(f.voice.single.alert, '');
    expect(SosApi('http://login.hotspot').url(f.voice.single.url), 'http://login.hotspot/sos/api/voice/v1?t=abc');
    final i = SosInfo.fromJson({
      'title': 'Market emergency', 'area': 'Serrekunda Market', 'hold': 9, 'voice_seconds': 60,
      'contacts': [{'name': 'Police', 'number': '117'}, {'name': 'Empty', 'number': ''}], 'places': ['Main gate'],
      'me': {'name': 'Awa', 'phone': '', 'responder': true, 'blocked': false},
    });
    expect(i.hold, 5);
    expect(i.contacts.single.number, '117');
    expect(i.responder, isTrue);
  });

  test('where to look for the box', () {
    expect(candidates(), ['http://login.hotspot', 'http://login.wifi']);
    expect(candidates(saved: 'http://10.5.50.1', typed: ' 10.5.50.1 ', gateway: '10.5.50.1'),
        ['http://10.5.50.1', 'http://login.hotspot', 'http://login.wifi']);
    expect(candidates(typed: 'http://box.local:8080/sos/').first, 'http://box.local:8080');
    // what the Wi-Fi says: its DHCP server and DNS (the box on its own hotspot), before the well-known names
    expect(candidates(gateway: '172.16.0.1', hints: ['http://10.10.10.2', 'http://172.16.0.1']),
        ['http://172.16.0.1', 'http://10.10.10.2', 'http://login.hotspot', 'http://login.wifi']);
  });

  test('the Wi-Fi\'s own hints, local addresses only', () {
    expect(
        wifiHints({
          'ip': '172.16.3.44', 'gateway': '172.16.0.1', 'dhcp': '10.10.10.2',
          'dns': ['172.16.0.1', '8.8.8.8', '10.10.10.2'], 'portal': 'http://10.5.50.1/portal/api/captive',
        }),
        ['http://10.10.10.2', 'http://172.16.0.1', 'http://10.5.50.1']);
    expect(wifiHints({'dns': ['1.1.1.1'], 'portal': 'https://captive.example.com/api'}), isEmpty);
    expect(wifiHints({}), isEmpty);
  });

  test('why an address did not answer, in words', () {
    expect(whyNot(TimeoutException('x')), 'no answer');
    expect(whyNot(const SocketException('Failed host lookup: \'login.hotspot\'')), 'name not found on this Wi-Fi');
    expect(whyNot(const SocketException('Connection refused', osError: OSError('Connection refused', 111))), 'refused');
    expect(whyNot(const SocketException('x', osError: OSError('No route to host', 113))), 'no way there from this Wi-Fi');
    expect(whyNot(SosError('This box doesn\'t know the network your phone is on (172.16.9.5).', 403)),
        contains('172.16.9.5'));
  });

  test('the box behind a MikroTik, from the router\'s login page', () {
    // a copy of the box's portal on the router (apps/panic/services/portal.py remote_parts)
    expect(boxFromPage('<head><script>window.EHS_SOS_BASE="http://192.168.1.10";</script>'), 'http://192.168.1.10');
    // the live hand-off (apps/mikrotik/services/portal.py handoff)
    expect(boxFromPage('<form id="ehs-hand" method="get" action="http://ehs.box/portal/r/3f2a/">'), 'http://ehs.box');
    expect(boxFromPage("img.src='http://10.0.0.2:8080/portal/r/3f2a/ping.gif?t='"), 'http://10.0.0.2:8080');
    // a TapTap design's SOS block pointing at the box
    expect(boxFromPage('{"type":"sos","url":"http://10.0.0.2/sos/"}'), 'http://10.0.0.2');
    // the router's own page says nothing
    expect(boxFromPage('<form action="\$(link-login-only)" method="post">'), isNull);
    expect(SosError('x', 0, true).reached, isTrue);
    expect(SosError('Not connected to the box.').reached, isFalse);
    expect(SosError('refused', 404).reached, isTrue);
  });

  test('how far and which way', () {
    final d = distance(13.4549, -16.5790, 13.4559, -16.5790); // 0.001° north
    expect(d, closeTo(111, 2));
    expect(compass(bearing(13.4549, -16.5790, 13.4559, -16.5790)), 'north');
    expect(compass(bearing(13.4549, -16.5790, 13.4549, -16.5780)), 'east');
    expect(metres(111.2), '110 m');
    expect(metres(2400), '2.4 km');
    expect(mmss(75), '1:15');
    expect(ago(DateTime.parse('2026-12-21T10:01:00+00:00'), now), '4 min ago');
    expect(userAgent.startsWith('EHS-SOS/'), isTrue); // the box shows "app" next to these phones
  });
}
