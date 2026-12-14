import 'dart:async';

import 'package:ehs_talk/ehs_talk.dart';
import 'package:flutter/material.dart';
import 'package:shared_preferences/shared_preferences.dart';

/// EHS Talk for customers: find the box on the Wi-Fi, sign in with a voucher code or member login (or as a visitor),
/// then chats, calls and voice notes — all through the box, free on its Wi-Fi.
void main() => runApp(const TalkApp());

final navKey = GlobalKey<NavigatorState>();

class TalkApp extends StatelessWidget {
  const TalkApp({super.key});
  @override
  Widget build(BuildContext context) => MaterialApp(
        title: 'EHS Talk',
        navigatorKey: navKey,
        debugShowCheckedModeBanner: false,
        theme: ThemeData(colorSchemeSeed: talkGreen, useMaterial3: true),
        home: const Start(),
      );
}

class Start extends StatefulWidget {
  const Start({super.key});
  @override
  State<Start> createState() => _StartState();
}

class _StartState extends State<Start> {
  TalkApi? api;
  TalkMe? me;
  final phone = TalkPhone();
  String? error;
  bool busy = true;

  @override
  void initState() {
    super.initState();
    phone.onIncoming = (_) {
      final ctx = navKey.currentContext;
      if (ctx != null && api != null) TalkHome.openCall(ctx, api!, phone);
    };
    _resume();
  }

  /// Where the box is: the address used last time, else the hotspot's own name for the box.
  Future<void> _resume() async {
    final p = await SharedPreferences.getInstance();
    final base = p.getString('base');
    final token = p.getString('token');
    if (base != null && token != null) {
      final a = TalkApi(base, token: token);
      try {
        final m = await a.me();
        await _ready(a, m);
        return;
      } catch (_) {}
    }
    setState(() => busy = false);
  }

  Future<String?> _find(String typed) async {
    final candidates = <String>[];
    var t = typed.trim();
    if (t.isNotEmpty) {
      if (!t.contains('://')) t = 'http://$t';
      final u = Uri.parse(t);
      candidates.add('http://${u.authority}');
    }
    candidates.addAll(['http://login.hotspot', 'http://login.wifi']);
    for (final c in candidates) {
      try {
        await TalkApi(c).get('directory?q=').timeout(const Duration(seconds: 4));
        return c;
      } on TalkError catch (e) {
        if (e.status == 401) return c; // the Talk API answered "sign in first": that is the box
      } catch (_) {}
    }
    return null;
  }

  Future<void> _ready(TalkApi a, TalkMe m) async {
    final p = await SharedPreferences.getInstance();
    await p.setString('base', a.base);
    await p.setString('token', a.token ?? '');
    setState(() {
      api = a;
      me = m;
      busy = false;
    });
    if (m.canCall) {
      phone.connect(wsUrl: a.wsUrl, host: a.host, user: m.sipUser!, password: m.sipPassword!, name: m.name);
    }
  }

  Future<void> _signOut() async {
    await api?.signOut();
    phone.disconnect();
    final p = await SharedPreferences.getInstance();
    await p.remove('token');
    setState(() {
      me = null;
      api = null;
    });
  }

  @override
  Widget build(BuildContext context) {
    if (busy) return const Scaffold(body: Center(child: CircularProgressIndicator()));
    if (api != null && me != null) {
      return ListenableBuilder(
        listenable: phone,
        builder: (_, __) => TalkHome(api: api!, phone: phone, me: me!, onSignOut: _signOut,
            onMeChanged: (m) => setState(() => me = m)),
      );
    }
    return SignIn(find: _find, onSignedIn: _ready);
  }
}

class SignIn extends StatefulWidget {
  final Future<String?> Function(String typed) find;
  final Future<void> Function(TalkApi api, TalkMe me) onSignedIn;
  const SignIn({super.key, required this.find, required this.onSignedIn});
  @override
  State<SignIn> createState() => _SignInState();
}

class _SignInState extends State<SignIn> {
  String how = 'voucher';
  final code = TextEditingController(), user = TextEditingController(), pass = TextEditingController(),
      name = TextEditingController(), box = TextEditingController();
  String? err;
  bool working = false;

  Future<void> _go() async {
    setState(() {
      working = true;
      err = null;
    });
    try {
      final base = await widget.find(box.text);
      if (base == null) {
        setState(() => err = "Can't find the box. Connect to its Wi-Fi, or type the address on the poster.");
        return;
      }
      final a = TalkApi(base);
      final m = await a.signIn({
        'how': how,
        'code': code.text,
        'user': user.text,
        'password': pass.text,
        'name': name.text,
      });
      await widget.onSignedIn(a, m);
    } on TalkError catch (e) {
      setState(() => err = e.message);
    } finally {
      if (mounted) setState(() => working = false);
    }
  }

  @override
  Widget build(BuildContext context) => Scaffold(
        body: Container(
          decoration: const BoxDecoration(
            gradient: LinearGradient(
                begin: Alignment.topCenter, end: Alignment.bottomCenter, colors: [talkDark, talkGreen, Color(0xFFF0F2F5)],
                stops: [0, .35, .35]),
          ),
          child: SafeArea(
            child: ListView(padding: const EdgeInsets.all(20), children: [
              const SizedBox(height: 24),
              const Icon(Icons.chat_bubble, size: 56, color: Colors.white),
              const SizedBox(height: 8),
              const Text('EHS Talk', textAlign: TextAlign.center,
                  style: TextStyle(color: Colors.white, fontSize: 28, fontWeight: FontWeight.w700)),
              const Text('Free calls, messages and voice notes on this Wi-Fi', textAlign: TextAlign.center,
                  style: TextStyle(color: Color(0xFFD6F0E2))),
              const SizedBox(height: 24),
              Card(
                child: Padding(
                  padding: const EdgeInsets.all(16),
                  child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
                    SegmentedButton<String>(
                      segments: const [
                        ButtonSegment(value: 'voucher', label: Text('Voucher')),
                        ButtonSegment(value: 'member', label: Text('Member')),
                        ButtonSegment(value: 'guest', label: Text('Visitor')),
                      ],
                      selected: {how},
                      onSelectionChanged: (s) => setState(() => how = s.first),
                    ),
                    const SizedBox(height: 12),
                    if (how == 'voucher')
                      TextField(controller: code, textCapitalization: TextCapitalization.characters,
                          decoration: const InputDecoration(labelText: 'Your voucher code')),
                    if (how == 'member') ...[
                      TextField(controller: user, decoration: const InputDecoration(labelText: 'Username')),
                      TextField(controller: pass, obscureText: true, decoration: const InputDecoration(labelText: 'Password')),
                    ],
                    if (how == 'guest')
                      const Text('Visitors can at least reach support. With a voucher you can reach everyone.',
                          style: TextStyle(color: Colors.black54)),
                    TextField(controller: name, decoration: const InputDecoration(labelText: 'Your name (others see it)')),
                    ExpansionTile(
                      tilePadding: EdgeInsets.zero,
                      title: const Text('Box address (only if it is not found)', style: TextStyle(fontSize: 14)),
                      children: [
                        TextField(controller: box, keyboardType: TextInputType.url,
                            decoration: const InputDecoration(hintText: 'e.g. 10.5.50.1')),
                      ],
                    ),
                    if (err != null) Padding(padding: const EdgeInsets.only(top: 8),
                        child: Text(err!, style: const TextStyle(color: Colors.red))),
                    const SizedBox(height: 12),
                    FilledButton(onPressed: working ? null : _go,
                        child: working ? const SizedBox(height: 20, width: 20, child: CircularProgressIndicator(strokeWidth: 2)) : const Text('Start')),
                  ]),
                ),
              ),
            ]),
          ),
        ),
      );
}
