import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:audioplayers/audioplayers.dart';
import 'package:ehs_sos_guard/ehs_sos_guard.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:permission_handler/permission_handler.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'alarm.dart';
import 'api.dart';
import 'ui.dart';

/// EHS SOS — the community emergency app of an EasyHotSpot box (the box's /sos/ module), downloaded from the box.
///
/// It finds the box on the Wi-Fi, keeps a token, and shows the big SOS button, the alerts, the numbers to call and
/// the voice notes. In front it follows the box every 3 seconds; behind, the guard (plugins/ehs_sos_guard) keeps
/// listening with the screen off: the siren on the alarm volume, the alert on the lock screen, answers from there.
void main() {
  WidgetsFlutterBinding.ensureInitialized();
  runApp(const SosApp());
}

final navKey = GlobalKey<NavigatorState>();

class SosApp extends StatelessWidget {
  const SosApp({super.key});

  @override
  Widget build(BuildContext context) => MaterialApp(
        title: 'EHS SOS',
        navigatorKey: navKey,
        debugShowCheckedModeBanner: false,
        theme: sosTheme(),
        home: const Home(),
      );
}

class Home extends StatefulWidget {
  const Home({super.key});

  @override
  State<Home> createState() => _HomeState();
}

class _HomeState extends State<Home> with WidgetsBindingObserver {
  SharedPreferences? _p;
  SosApi? api;
  SosInfo? info;
  final feed = ValueNotifier<Feed?>(null);
  bool looking = true, online = false, front = true;
  String? note;

  /// What the last search found, address by address — shown under Connect, so a phone that can't find the box says
  /// why (and the staff can see which address the box should be on).
  List<String> report = const [];
  String phoneAt = '';
  List<Contact> savedNumbers = const [];
  Map<String, Object?> guard = const {};
  bool guardWanted = true, autoplay = true;
  final address = TextEditingController(), name = TextEditingController(), phone = TextEditingController();
  Timer? _tick, _hello, _retry;
  bool _ticking = false;
  int? _v;
  final _known = <String>{}, _heard = <String>{};
  bool _voicePrimed = false;
  String? _alarmOpen;
  final _player = AudioPlayer();
  String? playing;
  StreamSubscription<void>? _played;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _played = _player.onPlayerComplete.listen((_) {
      if (mounted) setState(() => playing = null);
    });
    _boot();
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _tick?.cancel();
    _hello?.cancel();
    _retry?.cancel();
    _played?.cancel();
    _player.dispose();
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState s) {
    front = s == AppLifecycleState.resumed;
    if (front) {
      _poll();
      _opened();
      _guardStatus();
    }
  }

  Future<void> _boot() async {
    final p = await SharedPreferences.getInstance();
    _p = p;
    guardWanted = p.getBool('guard') ?? true;
    autoplay = p.getBool('autoplay') ?? true;
    try {
      savedNumbers = (jsonDecode(p.getString('numbers') ?? '[]') as List)
          .map((e) => Contact.fromJson(Map<String, dynamic>.from(e as Map)))
          .toList();
    } catch (_) {
      savedNumbers = const [];
    }
    await _connect();
  }

  /// Finds the box: the typed address, the last one, the Wi-Fi's gateway, its DHCP server, DNS servers and portal
  /// address, login.hotspot, login.wifi — all asked at once — and, on a MikroTik's Wi-Fi, the box the router's login
  /// page points to.
  Future<void> _connect() async {
    _retry?.cancel();
    setState(() {
      looking = true;
      note = null;
    });
    // over the Wi-Fi even when Android sends the internet over mobile data (no voucher yet: no internet yet)
    final onWifi = await SosGuard.useWifi();
    final p = _p;
    final token = p?.getString('token') ?? '';
    final h = await SosGuard.hints();
    final hg = h['gateway']?.toString() ?? '';
    final gw = hg.isNotEmpty ? hg : await SosGuard.gateway();
    phoneAt = [
      if ((h['ip'] ?? '').toString().isNotEmpty) 'this phone ${h['ip']}',
      if ((gw ?? '').isNotEmpty) 'gateway $gw',
      if ((h['dhcp'] ?? '').toString().isNotEmpty) 'DHCP ${h['dhcp']}',
    ].join(' · ');
    final list = candidates(saved: p?.getString('base'), typed: address.text, gateway: gw, hints: wifiHints(h));
    final lines = <String>[if (!onWifi) 'Not on a Wi-Fi: the app looks over mobile data, where no box is'];
    String? why;
    String show(String base) => base.replaceFirst('http://', '');

    Future<bool> attempt(String c) async {
      final a = SosApi(c, token: token);
      try {
        final hello = await a.hello(seconds: 8);
        await _ready(a, hello);
        return true;
      } on SosError catch (e) {
        if (e.status == 403 || e.status == 400) why = e.message; // a box answered, but refused: say why
        lines.add('${show(c)} — the box answered: ${e.message}');
      } catch (e) {
        lines.add('${show(c)} — ${whyNot(e)}');
      }
      return false;
    }

    // every address at once: which one is the box? (a GET of its pulse — nothing is made on the box)
    final probes = await Future.wait(list.map((c) => SosApi.probe(c)));
    for (final pr in probes) {
      if (!pr.box) lines.add('${show(pr.base)} — ${pr.why}');
    }
    for (final pr in probes.where((x) => x.box)) {
      if (await attempt(pr.base)) return;
    }
    // something answered that is not the box — the Wi-Fi of a MikroTik that hands its customers to the box: the
    // router's login page says where the box is
    final seen = probes.map((x) => x.base).toSet();
    for (final pr in probes.where((x) => x.reached && !x.box)) {
      final box = await SosApi.boxBehind(pr.base);
      if (box == null || !seen.add(box)) continue;
      lines.add('${show(pr.base)} — its login page points to ${show(box)}');
      if (await attempt(box)) return;
    }
    if (!mounted) return;
    setState(() {
      looking = false;
      online = false;
      report = lines;
      note = why ??
          (probes.any((x) => x.reached)
              ? 'This Wi-Fi answers, but no emergency box was found on it. Type the box\'s address below (the staff '
                  'know it, or read it on the box\'s /sos/ page), then Connect.'
              : 'Nothing answers on this Wi-Fi. Connect to the Wi-Fi of the place (no voucher is needed), then try again.');
    });
    _retry = Timer(const Duration(seconds: 15), () {
      if (front && info == null) _connect();
    });
  }

  Future<void> _ready(SosApi a, Hello h) async {
    final p = _p;
    if (p != null) {
      await p.setString('base', a.base);
      await p.setString('token', a.token);
      await p.setString('numbers', jsonEncode(h.info.contacts.map((c) => c.toJson()).toList()));
    }
    if (!mounted) return;
    setState(() {
      api = a;
      info = h.info;
      looking = false;
      online = true;
      note = null;
      report = const [];
      savedNumbers = h.info.contacts;
      if (name.text.isEmpty) name.text = h.info.myName;
      if (phone.text.isEmpty) phone.text = h.info.myPhone;
    });
    _apply(h.feed);
    _tick?.cancel();
    _hello?.cancel();
    _tick = Timer.periodic(const Duration(seconds: 3), (_) => _poll());
    _hello = Timer.periodic(const Duration(minutes: 1), (_) => _rehello());
    await _startGuard(first: true);
    _opened();
  }

  /// "Anything new?" — the pulse (a tiny file), and the feed only when it changed.
  Future<void> _poll() async {
    final a = api;
    if (a == null || !front || _ticking) return;
    _ticking = true;
    try {
      final v = await a.pulse();
      if (v != _v) {
        _apply(await a.feed());
        _v = v;
      }
      if (!online && mounted) setState(() => online = true);
    } on SosError catch (e) {
      if (e.signedOut) {
        await _rehello();
      } else if (online && mounted) {
        setState(() => online = false);
      }
    } catch (_) {
      if (online && mounted) setState(() => online = false);
    } finally {
      _ticking = false;
    }
  }

  Future<void> _rehello() async {
    final a = api;
    if (a == null || !front) return;
    try {
      final h = await a.hello();
      if (h.token != null) await _p?.setString('token', a.token);
      if (!mounted) return;
      setState(() {
        info = h.info;
        online = true;
      });
      _apply(h.feed);
      if (h.token != null) await _startGuard(); // the guard needs the new token too
    } on SosError catch (_) {
      if (mounted) setState(() => online = false);
    }
  }

  /// New alerts ring (the loudest opens full screen); new voice notes play when that is on.
  void _apply(Feed f) {
    feed.value = f;
    if (mounted) setState(() {});
    Alert? loudest;
    for (final a in f.alerts) {
      if (_known.contains(a.id) || !a.ringsAt(f.now)) continue;
      _known.add(a.id);
      api?.act(a.id, 'seen').then((_) {}, onError: (_) {});
      if (loudest == null || a.rank > loudest.rank) loudest = a;
    }
    VoiceMsg? newest;
    for (final v in f.voice) {
      if (_heard.add(v.id) && _voicePrimed && !v.mine) newest ??= v;
    }
    _voicePrimed = true;
    if (newest != null && autoplay && front && playing == null && loudest == null) _play(newest);
    if (loudest != null) _alarm(loudest);
  }

  Future<void> _alarm(Alert a) async {
    if (a.loud) {
      await SosGuard.ring(a.id, a.level); // once for each alert, whoever (this screen or the guard) saw it first
    } else {
      SystemSound.play(SystemSoundType.alert);
      HapticFeedback.heavyImpact();
    }
    if (!front) return;
    final open = _alarmOpen == null ? null : feed.value?.byId(_alarmOpen!);
    if (open != null && open.open && open.rank > a.rank) return;
    _openAlarm(a.id, replace: open != null);
  }

  void _openAlarm(String id, {bool replace = false}) {
    final nav = navKey.currentState, a = api;
    if (nav == null || a == null || _alarmOpen == id) return;
    if (replace) nav.popUntil((r) => r.isFirst);
    _alarmOpen = id;
    nav
        .push(MaterialPageRoute<void>(
          fullscreenDialog: true,
          builder: (_) => AlarmPage(alertId: id, api: a, feed: feed, numbers: info?.contacts ?? savedNumbers),
        ))
        .then((_) {
      if (_alarmOpen == id) _alarmOpen = null;
      SosGuard.siren(false);
    });
  }

  /// The app was opened from a notification: straight to that alert.
  Future<void> _opened() async {
    final id = await SosGuard.opened();
    if (id == null || !mounted) return;
    if (id == 'voice') {
      toast(context, 'The voice notes are further down.');
      return;
    }
    if (feed.value?.byId(id) == null) await _poll();
    if (feed.value?.byId(id) != null) _openAlarm(id);
  }

  Future<void> _play(VoiceMsg v) async {
    final a = api;
    if (a == null) return;
    if (playing == v.id) {
      await _player.stop();
      if (mounted) setState(() => playing = null);
      return;
    }
    await _player.stop();
    if (mounted) setState(() => playing = v.id);
    try {
      await _player.play(UrlSource(a.url(v.url)));
    } catch (_) {
      if (mounted) {
        setState(() => playing = null);
        toast(context, 'This voice note is no longer on the box.');
      }
    }
  }

  // ───────────────────────────── background alerts
  Future<void> _startGuard({bool first = false}) async {
    final a = api, i = info;
    if (a == null || i == null) return;
    if (guardWanted) {
      if (first && Platform.isAndroid) await Permission.notification.request();
      await SosGuard.start(base: a.base, token: a.token, area: i.area, ua: userAgent);
    }
    await _guardStatus();
    final p = _p;
    if (first && guardWanted && p != null && !(p.getBool('askedBattery') ?? false) && guard['battery'] == false && mounted) {
      await p.setBool('askedBattery', true);
      final ok = await showDialog<bool>(
        context: context,
        builder: (c) => AlertDialog(
          title: const Text('Ring even when the phone is asleep'),
          content: const Text('Android pauses apps to save battery. Allow EHS SOS to run in the background so an '
              'emergency always reaches you — it uses very little.'),
          actions: [
            TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('Later')),
            FilledButton(onPressed: () => Navigator.pop(c, true), child: const Text('Allow')),
          ],
        ),
      );
      if (ok == true) await SosGuard.askBattery();
    }
  }

  Future<void> _guardStatus() async {
    final s = await SosGuard.status();
    if (mounted) setState(() => guard = s);
  }

  Future<void> _setGuard(bool on) async {
    guardWanted = on;
    await _p?.setBool('guard', on);
    if (on) {
      await _startGuard();
    } else {
      await SosGuard.stop();
      await _guardStatus();
    }
  }

  // ───────────────────────────── SOS
  Future<void> _panic() async {
    final a = api, i = info;
    if (a == null || i == null) return;
    Alert? sent;
    String? err;
    try {
      sent = await a.panic();
    } on SosError catch (e) {
      err = e.message;
    }
    if (sent == null) {
      if (!mounted) return;
      await showDialog<void>(
        context: context,
        builder: (c) => AlertDialog(
          title: const Text('The alert did not go out'),
          content: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text(err ?? 'The box did not answer.'),
            const SizedBox(height: 14),
            const Text('Call for help now:'),
            const SizedBox(height: 8),
            NumberChips(numbers: i.contacts.isNotEmpty ? i.contacts : savedNumbers),
          ]),
          actions: [TextButton(onPressed: () => Navigator.pop(c), child: const Text('Close'))],
        ),
      );
      return;
    }
    final id = sent.id;
    _known.add(id);
    _poll();
    if (!mounted) return;
    await showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      backgroundColor: sosCard,
      showDragHandle: true,
      builder: (_) => SentSheet(api: a, alertId: id, feed: feed, info: i),
    );
  }

  Future<void> _saveMe() async {
    final a = api;
    if (a == null) return;
    try {
      final h = await a.hello(name: name.text.trim(), phone: phone.text.trim());
      if (!mounted) return;
      setState(() => info = h.info);
      toast(context, 'Saved.');
    } on SosError catch (e) {
      if (mounted) toast(context, e.message);
    }
  }

  // ───────────────────────────── screens
  @override
  Widget build(BuildContext context) {
    final i = info;
    if (i == null) return _finding();
    final f = feed.value;
    final mine = f?.mine;
    return Scaffold(
      appBar: AppBar(
        titleSpacing: 16,
        title: Row(children: [
          Container(
            width: 38,
            height: 38,
            alignment: Alignment.center,
            decoration: BoxDecoration(color: sosRed, borderRadius: BorderRadius.circular(12)),
            child: const Text('SOS', style: TextStyle(fontWeight: FontWeight.w900, fontSize: 12, color: Colors.white)),
          ),
          const SizedBox(width: 10),
          Expanded(
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text(i.title, style: const TextStyle(fontSize: 16, fontWeight: FontWeight.w800), overflow: TextOverflow.ellipsis),
              Text(i.area, style: const TextStyle(fontSize: 12, color: sosDim), overflow: TextOverflow.ellipsis),
            ]),
          ),
        ]),
        actions: [
          Container(
            margin: const EdgeInsets.only(right: 12),
            padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
            decoration: BoxDecoration(color: sosCard, borderRadius: BorderRadius.circular(999), border: Border.all(color: sosLine)),
            child: Row(children: [
              Icon(Icons.circle, size: 9, color: online ? sosGreen : sosDim),
              const SizedBox(width: 6),
              Text(online ? 'Connected' : 'Away', style: const TextStyle(fontSize: 12, color: sosDim)),
            ]),
          ),
        ],
      ),
      body: RefreshIndicator(
        onRefresh: () async {
          _v = null;
          await _poll();
        },
        child: ListView(padding: const EdgeInsets.fromLTRB(16, 4, 16, 32), children: [
          if (!online)
            Container(
              margin: const EdgeInsets.only(top: 8),
              padding: const EdgeInsets.all(14),
              decoration: BoxDecoration(
                  color: const Color(0xFF3B1515), borderRadius: BorderRadius.circular(16), border: Border.all(color: sosRed)),
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                const Text('Not connected to the box.', style: TextStyle(fontWeight: FontWeight.w800)),
                const Text('Get closer to the Wi-Fi — or call directly:', style: TextStyle(color: sosDim)),
                const SizedBox(height: 10),
                NumberChips(numbers: i.contacts),
              ]),
            ),
          AlertList(alerts: f?.alerts ?? const [], now: f?.now, onOpen: (a) => _openAlarm(a.id)),
          const SizedBox(height: 22),
          Center(child: HoldButton(seconds: i.hold, enabled: !i.blocked, onFire: _panic)),
          const SizedBox(height: 14),
          Text(
            i.blocked
                ? 'This phone may not raise alerts here. Call the numbers below.'
                : mine != null
                    ? 'Your alert is on — ${mine.counts.coming} coming to help. Press again to add details.'
                    : 'Hold ${i.hold} seconds: every phone here is alerted, with a siren, and the staff.',
            textAlign: TextAlign.center,
            style: const TextStyle(color: sosDim, fontSize: 15),
          ),
          const SizedBox(height: 18),
          RecordButton(
            maxSeconds: i.voiceSeconds,
            onDone: (File file, int secs) async {
              await api?.sendVoice(file, secs);
              if (mounted) toast(context, 'Your voice note went to every phone. It is deleted after 24 hours.');
            },
          ),
          const Padding(
            padding: EdgeInsets.only(top: 8),
            child: Text('Voice notes go to every phone with the app and are deleted from the box after 24 hours.',
                textAlign: TextAlign.center, style: TextStyle(color: sosDim, fontSize: 12.5)),
          ),
          Panel(
            title: 'Emergency numbers',
            child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
              if (i.contacts.isEmpty) const Text('None set on this box.', style: TextStyle(color: sosDim)),
              NumberChips(numbers: i.contacts),
              if (i.instructions.isNotEmpty)
                Container(
                  margin: const EdgeInsets.only(top: 12),
                  padding: const EdgeInsets.all(12),
                  decoration: BoxDecoration(color: const Color(0xFF2E2412), borderRadius: BorderRadius.circular(12)),
                  child: Text(i.instructions),
                ),
            ]),
          ),
          Panel(
            title: 'Voice notes (last 24 hours)',
            child: VoiceList(notes: f?.voice ?? const [], now: f?.now, playing: playing, onPlay: _play),
          ),
          _guardPanel(),
          _mePanel(i),
          Padding(
            padding: const EdgeInsets.only(top: 18),
            child: Text(
              '${f != null && f.listening > 1 ? '${f.listening} phones are listening nearby · ' : ''}'
              'Works on the Wi-Fi of ${i.area.isEmpty ? 'this place' : i.area}, no internet needed · v$appVersion',
              textAlign: TextAlign.center,
              style: const TextStyle(color: sosDim, fontSize: 12),
            ),
          ),
        ]),
      ),
    );
  }

  Widget _guardPanel() {
    final running = guard['running'] == true;
    final notif = guard['notifications'] != false, battery = guard['battery'] != false, full = guard['fullScreen'] != false;
    final state = '${guard['state'] ?? ''}';
    final status = !guardWanted
        ? 'Off — alerts only reach you while this app is open.'
        : !running
            ? 'Starting…'
            : state == 'away'
                ? 'On — waiting for the Wi-Fi of the box.'
                : state == 'signin'
                    ? 'On — open the app on the Wi-Fi once to reconnect.'
                    : 'On — the siren rings even with the screen off.';
    return Panel(
      title: 'Alerts with the screen off',
      child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        SwitchListTile(
          contentPadding: EdgeInsets.zero,
          value: guardWanted,
          onChanged: _setGuard,
          title: const Text('Background alerts'),
          subtitle: Text(status, style: TextStyle(color: guardWanted && running && state == 'listening' ? sosGreen : sosDim)),
        ),
        if (guardWanted && !notif)
          _fix('Allow notifications', 'Without them the alert cannot show on the lock screen.', () async {
            final s = await Permission.notification.request();
            if (!s.isGranted) await openAppSettings();
            await _guardStatus();
          }),
        if (guardWanted && !battery)
          _fix('Let SOS run in the background', 'Android pauses apps to save battery — an emergency must not wait.', () async {
            await SosGuard.askBattery();
            await _guardStatus();
          }),
        if (guardWanted && !full)
          _fix('Show alerts over the lock screen', 'Android 14 asks for this once.', () async {
            await SosGuard.fullScreenSettings();
            await _guardStatus();
          }),
        const SizedBox(height: 6),
        OutlinedButton.icon(
          onPressed: () => SosGuard.siren(true, seconds: 3),
          icon: const Icon(Icons.volume_up),
          label: const Text('Test the siren (3 seconds)'),
        ),
      ]),
    );
  }

  Widget _fix(String title, String why, Future<void> Function() go) => Container(
        margin: const EdgeInsets.only(bottom: 8),
        padding: const EdgeInsets.all(12),
        decoration: BoxDecoration(color: const Color(0xFF3B2A10), borderRadius: BorderRadius.circular(12)),
        child: Row(children: [
          const Icon(Icons.warning_amber_rounded, color: sosAmber),
          const SizedBox(width: 10),
          Expanded(
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text(title, style: const TextStyle(fontWeight: FontWeight.w700)),
              Text(why, style: const TextStyle(color: sosDim, fontSize: 12.5)),
            ]),
          ),
          TextButton(onPressed: go, child: const Text('Fix')),
        ]),
      );

  Widget _mePanel(SosInfo i) => Panel(
        title: 'You',
        child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
          TextField(
            controller: name,
            maxLength: 60,
            decoration: const InputDecoration(labelText: 'Your name (optional — helps people find you)', counterText: ''),
          ),
          TextField(
            controller: phone,
            maxLength: 30,
            keyboardType: TextInputType.phone,
            decoration: const InputDecoration(labelText: 'Your phone number (only staff and responders see it)', counterText: ''),
          ),
          const SizedBox(height: 10),
          Row(children: [
            FilledButton(onPressed: _saveMe, child: const Text('Save')),
            const SizedBox(width: 12),
            if (i.responder)
              const Chip(avatar: Icon(Icons.health_and_safety, size: 18), label: Text('Responder')),
          ]),
          SwitchListTile(
            contentPadding: EdgeInsets.zero,
            value: autoplay,
            onChanged: (v) {
              setState(() => autoplay = v);
              _p?.setBool('autoplay', v);
            },
            title: const Text('Play voice notes aloud as they arrive'),
          ),
        ]),
      );

  Widget _finding() => Scaffold(
        body: SafeArea(
          child: ListView(padding: const EdgeInsets.all(24), children: [
            const SizedBox(height: 30),
            Center(
              child: Container(
                width: 120,
                height: 120,
                alignment: Alignment.center,
                decoration: const BoxDecoration(
                  shape: BoxShape.circle,
                  gradient: RadialGradient(center: Alignment(-0.3, -0.4), colors: [Color(0xFFFF6B5E), sosRed, sosRedDark]),
                ),
                child: const Text('SOS', style: TextStyle(fontSize: 36, fontWeight: FontWeight.w900, color: Colors.white, letterSpacing: 2)),
              ),
            ),
            const SizedBox(height: 22),
            const Text('EHS SOS', textAlign: TextAlign.center, style: TextStyle(fontSize: 26, fontWeight: FontWeight.w900)),
            const SizedBox(height: 8),
            Text(
              looking ? 'Looking for the emergency box on this Wi-Fi…' : (note ?? ''),
              textAlign: TextAlign.center,
              style: const TextStyle(color: sosDim, fontSize: 16),
            ),
            const SizedBox(height: 18),
            if (looking) const LinearProgressIndicator(color: sosRed),
            if (!looking) ...[
              TextField(
                controller: address,
                keyboardType: TextInputType.url,
                decoration: const InputDecoration(
                    labelText: 'Box address (optional)', hintText: 'e.g. 10.5.50.1 or login.hotspot', border: OutlineInputBorder()),
              ),
              const SizedBox(height: 12),
              FilledButton(onPressed: _connect, child: const Text('Connect')),
              if (report.isNotEmpty || phoneAt.isNotEmpty)
                Panel(
                  title: 'What the app tried',
                  child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                    if (phoneAt.isNotEmpty)
                      Padding(
                        padding: const EdgeInsets.only(bottom: 6),
                        child: Text(phoneAt, style: const TextStyle(fontWeight: FontWeight.w700)),
                      ),
                    for (final l in report)
                      Padding(
                        padding: const EdgeInsets.only(bottom: 4),
                        child: Text(l, style: const TextStyle(color: sosDim, fontSize: 13, height: 1.3)),
                      ),
                  ]),
                ),
            ],
            if (savedNumbers.isNotEmpty) Panel(title: 'In danger now? Call', child: NumberChips(numbers: savedNumbers)),
            const Panel(
              title: 'How it works',
              child: Text(
                'Connect to the Wi-Fi of the place — no voucher needed. Hold the red button: every phone with the app '
                'and the staff are alerted at once, with a siren. Your neighbours can answer “I’m coming”. Voice notes '
                'go to everyone and are deleted after 24 hours. No internet is used.',
                style: TextStyle(color: sosDim, height: 1.4),
              ),
            ),
          ]),
        ),
      );
}
