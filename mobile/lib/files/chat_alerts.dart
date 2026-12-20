import 'dart:async';
import 'dart:collection';

import 'package:ehs_tunnel/ehs_alerts.dart';
import 'package:flutter/widgets.dart';
import 'package:permission_handler/permission_handler.dart';

import '../api.dart';
import '../models.dart';
import '../store.dart';
import 'files_api.dart';

/// New messages in the file server chat, wherever you are in the app:
///  - the app in front: the phone's notification sound, and a banner (a soft note in the chat you are reading);
///  - the app in the background: a notification per chat, with the phone's sound.
/// Started by the Files home and by the box screen; it runs while one of them is open. Muted chats and your own
/// messages make no sound (the box leaves them out).
class ChatAlerts with WidgetsBindingObserver {
  ChatAlerts._();
  static final ChatAlerts i = ChatAlerts._();

  final ValueNotifier<int> unread = ValueNotifier(0);
  final ValueNotifier<bool> soundOn = ValueNotifier(true);

  /// The chat on screen (ChatScreen sets it): its messages get the soft note from there.
  String? openChat;

  /// Who shows a banner for a message from another chat: the screen opened last.
  final List<void Function(Map m)> _banners = [];

  FilesApi? _api;
  int _users = 0;
  Timer? _t;
  String? _since;
  bool _front = true;
  bool _busy = false;
  final LinkedHashSet<String> _rung = LinkedHashSet<String>();
  final Prefs _prefs = Prefs();

  Future<void> start(BoxProfile box) async {
    final a = _api;
    if (a != null && a.box.gateway == box.gateway && a.box.token == box.token) {
      _users++;
      return;
    }
    stop(force: true);
    _users = 1;
    _api = FilesApi(box);
    _since = DateTime.now().toUtc().toIso8601String();
    WidgetsBinding.instance.addObserver(this);
    soundOn.value = await _prefs.chatSound();
    _t = Timer.periodic(const Duration(seconds: 6), (_) => _poll());
    _poll();
    _askOnce();
  }

  void stop({bool force = false}) {
    if (!force) {
      _users--;
      if (_users > 0) return;
    }
    _users = 0;
    _t?.cancel();
    _t = null;
    _api?.close();
    _api = null;
    WidgetsBinding.instance.removeObserver(this);
  }

  void pushBanner(void Function(Map m) show) => _banners.add(show);
  void popBanner(void Function(Map m) show) => _banners.remove(show);

  Future<void> setSound(bool on) async {
    soundOn.value = on;
    await _prefs.setChatSound(on);
    if (on) await EhsAlerts.sound();
  }

  /// Once per message, whoever sees it first (this poll or the open chat).
  bool _first(String chat, String at) {
    final key = '$chat|$at';
    if (_rung.contains(key)) return false;
    _rung.add(key);
    while (_rung.length > 200) {
      _rung.remove(_rung.first);
    }
    return true;
  }

  /// The open chat got messages from someone else: one soft note. In the background they are left to the poll,
  /// which shows a notification instead.
  Future<void> heard(String chat, List<String> ats, {bool muted = false}) async {
    if (!_front) return;
    var fresh = false;
    for (final at in ats) {
      if (_first(chat, at)) fresh = true;
    }
    if (fresh && !muted && soundOn.value) await EhsAlerts.sound(soft: true);
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    _front = state == AppLifecycleState.resumed;
    if (_front) _poll();
  }

  Future<void> _askOnce() async {
    if (await _prefs.chatAsked()) return;
    await _prefs.setChatAsked();
    try {
      await Permission.notification.request(); // Android 13+: may the app show the chat's notifications?
    } catch (_) {}
  }

  Future<void> _poll() async {
    final api = _api;
    if (api == null || _busy || _since == null) return;
    _busy = true;
    try {
      final r = await api.get('chats/sync?since=${Uri.encodeComponent(_since!)}');
      _since = (r['now'] as String?) ?? _since;
      unread.value = (r['unread'] as num?)?.toInt() ?? 0;
      final news = [
        for (final m in ((r['messages'] as List?) ?? const []).cast<Map>())
          if (_front && m['chat'] == openChat) m else if (_first('${m['chat']}', '${m['at']}')) m,
      ];
      if (news.isEmpty || !soundOn.value) return;
      if (_front) {
        final elsewhere = [for (final m in news) if (m['chat'] != openChat) m];
        if (elsewhere.isEmpty) return; // the chat on screen plays its own soft note
        await EhsAlerts.sound();
        if (_banners.isNotEmpty) _banners.last(elsewhere.last);
      } else {
        final last = <String, Map>{}; // one notification per chat: its newest message
        for (final m in news) {
          last['${m['chat']}'] = m;
        }
        var shown = false;
        for (final m in last.values) {
          final title = '${m['title'] ?? 'Chat'}';
          final who = '${m['sender'] ?? ''}';
          final text = (who.isNotEmpty && who != title ? '$who: ' : '') + '${m['text'] ?? ''}';
          if (await EhsAlerts.notify('${m['chat']}', title, text)) shown = true;
        }
        if (!shown) await EhsAlerts.sound(); // notifications not allowed: at least the sound
      }
    } on ApiError catch (e) {
      if (e.status == 401 || e.status == 403) stop(force: true); // chat is not for this phone
    } catch (_) {
      // the box is out of reach for a moment
    } finally {
      _busy = false;
    }
  }
}
