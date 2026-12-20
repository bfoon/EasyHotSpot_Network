import 'dart:async';
import 'dart:io';

import 'package:ehs_tunnel/ehs_alerts.dart';
import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';
import 'package:image_picker/image_picker.dart';

import '../brand.dart';
import 'chat_alerts.dart';
import 'files_api.dart';
import 'files_ui.dart';
import 'outbox.dart';

/// Chat between the people who use the box's file server. Photos and videos go as originals (no recompression),
/// documents of any size go resumably, and files already on the server are sent instantly.
class ChatList extends StatefulWidget {
  final FilesApi api;
  final Map me;
  const ChatList({super.key, required this.api, required this.me});
  @override
  State<ChatList> createState() => _ChatListState();
}

class _ChatListState extends State<ChatList> {
  List<Map>? chats;
  Timer? t;

  @override
  void initState() {
    super.initState();
    _load();
    t = Timer.periodic(const Duration(seconds: 6), (_) => _load());
  }

  @override
  void dispose() {
    t?.cancel();
    super.dispose();
  }

  Future<void> _load() async {
    try {
      final r = await widget.api.get('chats');
      if (mounted) setState(() => chats = (r['chats'] as List).cast<Map>());
    } catch (_) {}
  }

  Future<void> _new() async {
    final r = await widget.api.get('people');
    if (!mounted) return;
    final ppl = (r['people'] as List).cast<Map>();
    final picked = <Map>{};
    final go = await showModalBottomSheet<bool>(
      context: context,
      isScrollControlled: true,
      showDragHandle: true,
      builder: (c) => StatefulBuilder(
        builder: (c, set) => DraggableScrollableSheet(
          expand: false,
          initialChildSize: .7,
          builder: (c, sc) => Column(children: [
            Padding(
              padding: const EdgeInsets.fromLTRB(20, 0, 12, 4),
              child: Row(children: [
                const Expanded(child: Text('New chat', style: TextStyle(fontSize: 18, fontWeight: FontWeight.w700))),
                FilledButton(onPressed: picked.isEmpty ? null : () => Navigator.pop(c, true), child: Text(picked.length > 1 ? 'New group' : 'Chat')),
              ]),
            ),
            const Padding(padding: EdgeInsets.symmetric(horizontal: 20), child: Text('Pick one person, or several for a group.')),
            Expanded(
              child: ListView(controller: sc, children: [
                for (final p in ppl)
                  CheckboxListTile(
                    value: picked.contains(p),
                    onChanged: (v) => set(() => v == true ? picked.add(p) : picked.remove(p)),
                    secondary: Avatar(p['name'] as String),
                    title: Text(p['name'] as String),
                    subtitle: Text((p['title'] ?? '') as String),
                  ),
              ]),
            ),
          ]),
        ),
      ),
    );
    if (go != true || !mounted) return;
    Map<String, dynamic> body = {'users': [for (final p in picked) p['id']]};
    if (picked.length > 1) {
      final t = await askText(context, 'Group name', value: picked.map((p) => (p['name'] as String).split(' ').first).join(', '), ok: 'Create');
      if (t == null) return;
      body = {...body, 'title': t, 'group': true};
    }
    try {
      final c = (await widget.api.post('chats', body))['chat'] as Map;
      if (mounted) _open(c);
    } catch (e) {
      if (mounted) say(context, '$e');
    }
  }

  Future<void> _open(Map c) async {
    await Navigator.of(context).push(MaterialPageRoute(builder: (_) => ChatScreen(api: widget.api, me: widget.me, chat: c)));
    _load();
  }

  @override
  Widget build(BuildContext context) => Scaffold(
        appBar: AppBar(title: const Text('Chat'), actions: [
          ValueListenableBuilder<bool>(
            valueListenable: ChatAlerts.i.soundOn,
            builder: (c, on, _) => IconButton(
              tooltip: on ? 'Sound for new messages: on' : 'Sound for new messages: off',
              icon: Icon(on ? Icons.notifications_active_outlined : Icons.notifications_off_outlined),
              onPressed: () async {
                await ChatAlerts.i.setSound(!on);
                if (c.mounted) say(c, !on ? 'New messages make a sound' : 'New messages are silent');
              },
            ),
          ),
        ]),
        floatingActionButton: FloatingActionButton(onPressed: _new, child: const Icon(Icons.edit_outlined)),
        body: chats == null
            ? const Center(child: CircularProgressIndicator())
            : RefreshIndicator(
                onRefresh: _load,
                child: chats!.isEmpty
                    ? ListView(children: const [
                        SizedBox(height: 120),
                        Icon(Icons.forum_outlined, size: 56),
                        SizedBox(height: 10),
                        Center(child: Text('Start a chat with ✎')),
                        Padding(
                          padding: EdgeInsets.all(24),
                          child: Text('Messages and files stay on your organisation\'s own server, encrypted.', textAlign: TextAlign.center),
                        ),
                      ])
                    : ListView.separated(
                        itemCount: chats!.length,
                        separatorBuilder: (_, __) => const Divider(height: 1, indent: 76),
                        itemBuilder: (c, i) {
                          final x = chats![i];
                          final n = (x['unread'] ?? 0) as int;
                          return ListTile(
                            leading: x['kind'] == 'group'
                                ? const CircleAvatar(radius: 24, backgroundColor: Color(0xFF0C4DA2), child: Icon(Icons.groups, color: Colors.white))
                                : Avatar(x['title'] as String, r: 24),
                            title: Row(children: [
                              Expanded(child: Text(x['title'] as String, maxLines: 1, overflow: TextOverflow.ellipsis, style: TextStyle(fontWeight: n > 0 ? FontWeight.w800 : FontWeight.w600))),
                              Text(ago(x['last_at'] as String?), style: Theme.of(c).textTheme.bodySmall),
                            ]),
                            subtitle: Row(children: [
                              if (x['pinned'] == true) const Padding(padding: EdgeInsets.only(right: 4), child: Icon(Icons.push_pin, size: 14)),
                              Expanded(child: Text((x['preview'] ?? '') as String, maxLines: 1, overflow: TextOverflow.ellipsis)),
                              if (x['muted'] == true) const Icon(Icons.notifications_off_outlined, size: 16),
                              if (n > 0)
                                Container(
                                  margin: const EdgeInsets.only(left: 6),
                                  padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 1),
                                  decoration: BoxDecoration(color: Brand.green, borderRadius: BorderRadius.circular(10)),
                                  child: Text('$n', style: const TextStyle(color: Colors.white, fontSize: 12, fontWeight: FontWeight.w700)),
                                ),
                            ]),
                            onTap: () => _open(x),
                          );
                        },
                      ),
              ),
      );
}

class ChatScreen extends StatefulWidget {
  final FilesApi api;
  final Map me;
  final Map chat;
  const ChatScreen({super.key, required this.api, required this.me, required this.chat});
  @override
  State<ChatScreen> createState() => _ChatScreenState();
}

class _Pending {
  final String name;
  final File? file;
  String? id;
  double progress = 0;
  String? error;
  _Pending(this.name, {this.file, this.id});
}

class _ChatScreenState extends State<ChatScreen> {
  FilesApi get api => widget.api;
  String get cid => widget.chat['id'] as String;
  final List<Map> msgs = [];
  final text = TextEditingController();
  final sc = ScrollController();
  final List<_Pending> pending = [];
  Map? reply;
  String? last;
  String? readUpto;
  List typing = [];
  bool more = false;
  Timer? poll;
  DateTime typedAt = DateTime(2000);
  late Map chat = widget.chat;
  late final Outbox outbox = Outbox(api.box.gateway);
  bool sending = false;

  Map _local(Map<String, dynamic> o) => {
        'id': 'local-${o['client_id']}', 'client_id': o['client_id'], 'local': o['state'], 'kind': 'text', 'at': o['at'],
        'mine': true, 'sender': '', 'text': o['text'], 'deleted': false, 'edited': null, 'reply': o['reply'],
        'reactions': const {}, 'files': const [], 'names': o['names'] ?? const [],
      };

  /// A message from the box replaces its local copy (same client id) — never a second bubble.
  bool _merge(Map m) {
    final i = msgs.indexWhere((x) => x['id'] == m['id'] || (m['client_id'] != null && m['client_id'] != '' && x['client_id'] == m['client_id']));
    if (i >= 0) {
      msgs[i] = m;
      return false;
    }
    msgs.add(m);
    return true;
  }

  Future<bool> _deliver(Map<String, dynamic> o) async {
    o['state'] = 'sending';
    await outbox.put(o);
    if (mounted) setState(() => _merge(_local(o)));
    try {
      final r = await api.post('chats/${o['chat']}', {
        'text': o['text'], 'files': o['files'], 'reply_to': o['reply_to'], 'client_id': o['client_id'],
      });
      await outbox.drop(o['client_id'] as String);
      if (mounted) setState(() => _merge(r['message'] as Map));
      return true;
    } catch (e) {
      o['state'] = 'failed';
      o['error'] = '$e';
      await outbox.put(o);
      if (mounted) setState(() => _merge(_local(o)));
      return false;
    }
  }

  Future<void> _retryOutbox() async {
    for (final o in (await outbox.all()).where((x) => x['chat'] == cid)) {
      final age = DateTime.now().difference(DateTime.tryParse(o['at'] as String? ?? '') ?? DateTime(2000));
      if (o['state'] == 'sending' && age.inSeconds < 15) continue; // still on its way
      await _deliver(o);
    }
  }


  @override
  void initState() {
    super.initState();
    ChatAlerts.i.openChat = cid; // its messages get a soft note from here, not the full sound
    EhsAlerts.cancel(cid);       // its notification goes
    _first();
    poll = Timer.periodic(const Duration(milliseconds: 2500), (_) => _tick());
  }

  @override
  void dispose() {
    poll?.cancel();
    if (ChatAlerts.i.openChat == cid) ChatAlerts.i.openChat = null;
    super.dispose();
  }

  Future<void> _first() async {
    try {
      final r = await api.get('chats/$cid');
      msgs
        ..clear()
        ..addAll((r['messages'] as List).cast<Map>());
      last = r['now'] as String;
      readUpto = r['read_upto'] as String?;
      more = r['more'] == true;
      chat = r['chat'] as Map;
      for (final o in (await outbox.all()).where((x) => x['chat'] == cid)) {
        _merge(_local(o)); // what was written here but never reached the box
      }
      if (mounted) setState(() {});
      _bottom();
      api.post('chats/$cid/action', {'action': 'read'});
      _retryOutbox();
    } catch (e) {
      if (mounted) say(context, '$e');
    }
  }

  Future<void> _tick() async {
    if (last == null) return;
    try {
      final r = await api.get('chats/$cid?after=${Uri.encodeComponent(last!)}');
      last = r['now'] as String;
      readUpto = r['read_upto'] as String?;
      var fresh = false;
      final heard = <Map>[];
      for (final m in (r['messages'] as List).cast<Map>()) {
        if (_merge(m)) {
          fresh = true;
          if (m['mine'] != true && m['deleted'] != true) heard.add(m);
        }
      }
      if (heard.isNotEmpty) ChatAlerts.i.heard(cid, [for (final m in heard) '${m['at']}'], muted: chat['muted'] == true);
      typing = r['typing'] as List;
      if (mounted) setState(() {});
      if (fresh) {
        _bottom();
        api.post('chats/$cid/action', {'action': 'read'});
      }
    } catch (_) {}
  }

  Future<void> _older() async {
    if (msgs.isEmpty) return;
    final r = await api.get('chats/$cid?before=${Uri.encodeComponent(msgs.first['at'] as String)}');
    setState(() {
      msgs.insertAll(0, (r['messages'] as List).cast<Map>());
      more = r['more'] == true;
    });
  }

  void _bottom() => WidgetsBinding.instance.addPostFrameCallback((_) {
        if (sc.hasClients) sc.animateTo(sc.position.maxScrollExtent, duration: const Duration(milliseconds: 250), curve: Curves.easeOut);
      });

  Future<void> _attachLocal(List<File> files) async {
    for (final f in files) {
      final p = _Pending(f.uri.pathSegments.last, file: f);
      setState(() => pending.add(p));
      api.upload(f, folder: chat['folder'] as String, onProgress: (s, t) {
        if (mounted) setState(() => p.progress = t == 0 ? 1 : s / t);
      }).then((r) {
        if (mounted) setState(() => p.id = r['id'] as String);
      }, onError: (Object e) {
        if (mounted) setState(() => p.error = '$e');
      });
    }
  }

  Future<void> _attach() async {
    final a = await showModalBottomSheet<String>(
      context: context,
      showDragHandle: true,
      builder: (c) => SafeArea(
        child: Wrap(children: [
          ListTile(leading: const Icon(Icons.photo_library_outlined), title: const Text('Photos & videos'), subtitle: const Text('Sent as originals — full quality'), onTap: () => Navigator.pop(c, 'media')),
          ListTile(leading: const Icon(Icons.photo_camera_outlined), title: const Text('Camera'), onTap: () => Navigator.pop(c, 'camera')),
          ListTile(leading: const Icon(Icons.attach_file), title: const Text('Document or any file'), subtitle: const Text('Any size'), onTap: () => Navigator.pop(c, 'file')),
          ListTile(leading: const Icon(Icons.folder_outlined), title: const Text('From the server'), subtitle: const Text('Instant — nothing to upload'), onTap: () => Navigator.pop(c, 'server')),
        ]),
      ),
    );
    if (a == null) return;
    if (a == 'media') {
      // requestFullMetadata keeps EXIF (date, place); no maxWidth/quality = the original file, untouched
      final picked = await ImagePicker().pickMultipleMedia(requestFullMetadata: true);
      await _attachLocal([for (final x in picked) File(x.path)]);
    } else if (a == 'camera') {
      final x = await ImagePicker().pickImage(source: ImageSource.camera, requestFullMetadata: true);
      if (x != null) await _attachLocal([File(x.path)]);
    } else if (a == 'file') {
      final r = await FilePicker.platform.pickFiles(allowMultiple: true);
      if (r != null) await _attachLocal([for (final f in r.files) if (f.path != null) File(f.path!)]);
    } else if (a == 'server') {
      final r = await api.get('recent');
      if (!mounted) return;
      final files = (r['files'] as List).cast<Map>();
      final chosen = <Map>{};
      final ok = await showModalBottomSheet<bool>(
        context: context,
        isScrollControlled: true,
        showDragHandle: true,
        builder: (c) => StatefulBuilder(
          builder: (c, set) => DraggableScrollableSheet(
            expand: false,
            initialChildSize: .75,
            builder: (c, s) => Column(children: [
              Padding(
                padding: const EdgeInsets.fromLTRB(20, 0, 12, 0),
                child: Row(children: [
                  const Expanded(child: Text('Recent files', style: TextStyle(fontSize: 18, fontWeight: FontWeight.w700))),
                  FilledButton(onPressed: chosen.isEmpty ? null : () => Navigator.pop(c, true), child: Text('Send ${chosen.length}')),
                ]),
              ),
              Expanded(
                child: ListView(controller: s, children: [
                  for (final f in files)
                    CheckboxListTile(
                      value: chosen.contains(f),
                      onChanged: (v) => set(() => v == true ? chosen.add(f) : chosen.remove(f)),
                      secondary: ClipRRect(borderRadius: BorderRadius.circular(6), child: FileThumb(api: api, f: f, size: 42)),
                      title: Text(f['name'] as String, maxLines: 1, overflow: TextOverflow.ellipsis),
                      subtitle: Text('${fsize(f['size'] as num)} · ${f['folder_name']}'),
                    ),
                ]),
              ),
            ]),
          ),
        ),
      );
      if (ok == true) setState(() => pending.addAll([for (final f in chosen) _Pending(f['name'] as String, id: f['id'] as String)..progress = 1]));
    }
  }

  Future<void> _send() async {
    if (sending) return; // one press, one message
    final t = text.text.trim();
    if (t.isEmpty && pending.isEmpty) return;
    final rep = reply;
    final waiting = List<_Pending>.of(pending);
    final o = <String, dynamic>{
      'client_id': Outbox.newId(), 'chat': cid, 'text': t, 'files': <String>[], 'reply_to': rep?['id'],
      'reply': rep == null ? null : {'id': rep['id'], 'sender': rep['sender'], 'text': (rep['text'] as String).isEmpty ? '📎 file' : rep['text']},
      'names': [for (final p in waiting) p.name], 'at': DateTime.now().toUtc().toIso8601String(), 'state': 'sending',
    };
    setState(() {
      sending = true;
      pending.clear();
      reply = null;
      text.clear();
      _merge(_local(o)); // on screen at once, with a clock
    });
    await outbox.put(o); // and saved on the phone before anything goes out
    _bottom();
    try {
      while (waiting.any((p) => p.id == null && p.error == null)) {
        await Future.delayed(const Duration(milliseconds: 300));
      }
      o['files'] = [for (final p in waiting) if (p.id != null) p.id];
      if (t.isEmpty && (o['files'] as List).isEmpty) {
        await outbox.drop(o['client_id'] as String);
        setState(() => msgs.removeWhere((m) => m['client_id'] == o['client_id']));
        return;
      }
      await _deliver(o);
    } finally {
      if (mounted) setState(() => sending = false);
    }
  }

  Future<void> _msgSheet(Map m) async {
    final reactions = (widget.me['reactions'] as List? ?? ['👍', '❤️', '😂', '😮', '😢', '🙏']).cast<String>();
    final a = await showModalBottomSheet<String>(
      context: context,
      showDragHandle: true,
      builder: (c) => SafeArea(
        child: Column(mainAxisSize: MainAxisSize.min, children: [
          Padding(
            padding: const EdgeInsets.symmetric(horizontal: 12),
            child: Row(mainAxisAlignment: MainAxisAlignment.spaceEvenly, children: [
              for (final e in reactions.take(7))
                InkWell(onTap: () => Navigator.pop(c, 'rx:$e'), borderRadius: BorderRadius.circular(30), child: Padding(padding: const EdgeInsets.all(8), child: Text(e, style: const TextStyle(fontSize: 26)))),
            ]),
          ),
          const Divider(),
          ListTile(leading: const Icon(Icons.reply), title: const Text('Reply'), onTap: () => Navigator.pop(c, 'reply')),
          if ((m['files'] as List).isNotEmpty) ListTile(leading: const Icon(Icons.create_new_folder_outlined), title: const Text('Save to my files'), onTap: () => Navigator.pop(c, 'save')),
          if (m['mine'] == true && (m['text'] as String).isNotEmpty) ListTile(leading: const Icon(Icons.edit_outlined), title: const Text('Edit'), onTap: () => Navigator.pop(c, 'edit')),
          if (m['mine'] == true || chat['admin'] == true) ListTile(leading: const Icon(Icons.delete_outline), title: const Text('Delete for everyone'), onTap: () => Navigator.pop(c, 'delete')),
        ]),
      ),
    );
    if (a == null || !mounted) return;
    try {
      Map? r;
      if (a.startsWith('rx:')) {
        r = await api.post('messages/${m['id']}', {'action': 'react', 'emoji': a.substring(3)});
      } else if (a == 'reply') {
        setState(() => reply = m);
      } else if (a == 'edit') {
        final t = await askText(context, 'Edit message', value: m['text'] as String);
        if (t == null) return;
        r = await api.post('messages/${m['id']}', {'action': 'edit', 'text': t});
      } else if (a == 'delete') {
        r = await api.post('messages/${m['id']}', {'action': 'delete'});
      } else if (a == 'save') {
        final to = await pickFolder(context, api, title: 'Save to', ok: 'Save in');
        if (to == null) return;
        for (final f in (m['files'] as List).cast<Map>()) {
          await api.post('files/${f['id']}/action', {'action': 'save', 'to': to});
        }
        if (mounted) say(context, 'Saved — full quality, no extra space used');
      }
      if (r != null) {
        final nm = r['message'] as Map;
        setState(() => msgs[msgs.indexWhere((x) => x['id'] == nm['id'])] = nm);
      }
    } catch (e) {
      if (mounted) say(context, '$e');
    }
  }

  @override
  Widget build(BuildContext context) {
    final cs = Theme.of(context).colorScheme;
    final group = chat['kind'] == 'group';
    return Scaffold(
      appBar: AppBar(
        titleSpacing: 0,
        title: Row(children: [
          group ? const CircleAvatar(backgroundColor: Color(0xFF0C4DA2), child: Icon(Icons.groups, color: Colors.white)) : Avatar(chat['title'] as String),
          const SizedBox(width: 10),
          Expanded(
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text(chat['title'] as String, maxLines: 1, overflow: TextOverflow.ellipsis),
              Text(typing.isNotEmpty ? 'typing…' : (group ? '${(chat['people'] as List).length + 1} people' : 'private · encrypted on the box'),
                  style: TextStyle(fontSize: 12, color: typing.isNotEmpty ? Brand.green : cs.outline)),
            ]),
          ),
        ]),
        actions: [
          IconButton(
              tooltip: 'Photos & files',
              icon: const Icon(Icons.perm_media_outlined),
              onPressed: () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => _ChatMedia(api: api, cid: cid)))),
          PopupMenuButton<String>(
            onSelected: (v) async {
              await api.post('chats/$cid/action', {'action': v});
              if (v == 'leave' && context.mounted) Navigator.pop(context);
              _first();
            },
            itemBuilder: (_) => [
              PopupMenuItem(value: chat['muted'] == true ? 'unmute' : 'mute', child: Text(chat['muted'] == true ? 'Notifications on' : 'Mute')),
              PopupMenuItem(value: chat['pinned'] == true ? 'unpin' : 'pin', child: Text(chat['pinned'] == true ? 'Unpin' : 'Pin to top')),
              PopupMenuItem(value: 'leave', child: Text(group ? 'Leave group' : 'Remove chat')),
            ],
          ),
        ],
      ),
      body: Column(children: [
        Expanded(
          child: ListView.builder(
            controller: sc,
            padding: const EdgeInsets.fromLTRB(10, 10, 10, 10),
            itemCount: msgs.length + (more ? 1 : 0),
            itemBuilder: (c, i) {
              if (more && i == 0) return Center(child: TextButton(onPressed: _older, child: const Text('Earlier messages')));
              final m = msgs[i - (more ? 1 : 0)];
              final prev = i - (more ? 1 : 0) > 0 ? msgs[i - (more ? 1 : 0) - 1] : null;
              final day = _day(m['at'] as String);
              final showDay = prev == null || _day(prev['at'] as String) != day;
              return Column(children: [
                if (showDay)
                  Container(
                    margin: const EdgeInsets.symmetric(vertical: 10),
                    padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 3),
                    decoration: BoxDecoration(color: cs.surfaceContainerHigh, borderRadius: BorderRadius.circular(10)),
                    child: Text(day, style: const TextStyle(fontSize: 12)),
                  ),
                m['kind'] == 'system'
                    ? Padding(padding: const EdgeInsets.all(6), child: Text(m['text'] as String, style: TextStyle(color: cs.outline, fontSize: 12)))
                    : _Bubble(api: api, m: m, group: group, seen: readUpto != null && (DateTime.tryParse(readUpto!)?.isAfter(DateTime.parse(m['at'] as String).subtract(const Duration(milliseconds: 1))) ?? false),
                        all: msgs, onLong: () => _msgSheet(m), onRetry: () async {
                          final o = (await outbox.all()).where((x) => x['client_id'] == m['client_id']).firstOrNull;
                          if (o != null) await _deliver(o);
                        }),
              ]);
            },
          ),
        ),
        if (reply != null)
          Container(
            margin: const EdgeInsets.fromLTRB(10, 0, 10, 4),
            padding: const EdgeInsets.fromLTRB(10, 6, 0, 6),
            decoration: BoxDecoration(color: cs.surfaceContainerHigh, borderRadius: BorderRadius.circular(10), border: const Border(left: BorderSide(color: Brand.green, width: 3))),
            child: Row(children: [
              Expanded(child: Text('${reply!['sender']}: ${(reply!['text'] as String).isEmpty ? '📎 file' : reply!['text']}', maxLines: 1, overflow: TextOverflow.ellipsis)),
              IconButton(onPressed: () => setState(() => reply = null), icon: const Icon(Icons.close, size: 18)),
            ]),
          ),
        if (pending.isNotEmpty)
          SizedBox(
            height: 76,
            child: ListView(scrollDirection: Axis.horizontal, padding: const EdgeInsets.symmetric(horizontal: 10), children: [
              for (final p in pending)
                Container(
                  width: 70,
                  margin: const EdgeInsets.only(right: 6),
                  decoration: BoxDecoration(color: cs.surfaceContainerHigh, borderRadius: BorderRadius.circular(10)),
                  child: Stack(fit: StackFit.expand, children: [
                    ClipRRect(
                      borderRadius: BorderRadius.circular(10),
                      child: p.file != null && kindOf(p.name) == 'image'
                          ? Image.file(p.file!, fit: BoxFit.cover, cacheWidth: 140)
                          : Center(child: Padding(padding: const EdgeInsets.all(4), child: Text(p.name, maxLines: 3, overflow: TextOverflow.ellipsis, style: const TextStyle(fontSize: 10)))),
                    ),
                    if (p.id == null) Positioned(left: 0, right: 0, bottom: 0, child: LinearProgressIndicator(value: p.error != null ? 1 : p.progress, color: p.error != null ? Colors.red : null)),
                    Positioned(top: -6, right: -6, child: IconButton(icon: const Icon(Icons.cancel, size: 18), onPressed: () => setState(() => pending.remove(p)))),
                  ]),
                ),
            ]),
          ),
        SafeArea(
          top: false,
          child: Padding(
            padding: const EdgeInsets.fromLTRB(6, 4, 6, 6),
            child: Row(crossAxisAlignment: CrossAxisAlignment.end, children: [
              IconButton(onPressed: _attach, icon: const Icon(Icons.add_circle_outline)),
              Expanded(
                child: TextField(
                  controller: text,
                  minLines: 1,
                  maxLines: 6,
                  textCapitalization: TextCapitalization.sentences,
                  decoration: InputDecoration(
                    hintText: 'Message',
                    filled: true,
                    contentPadding: const EdgeInsets.symmetric(horizontal: 16, vertical: 10),
                    border: OutlineInputBorder(borderRadius: BorderRadius.circular(24), borderSide: BorderSide.none),
                  ),
                  onChanged: (_) {
                    if (DateTime.now().difference(typedAt).inSeconds > 3) {
                      typedAt = DateTime.now();
                      api.post('chats/$cid/action', {'action': 'typing'}).catchError((_) => <String, dynamic>{});
                    }
                  },
                ),
              ),
              const SizedBox(width: 4),
              IconButton.filled(
                onPressed: sending ? null : _send, // disabled until the box has the message
                icon: sending ? const SizedBox(width: 20, height: 20, child: CircularProgressIndicator(strokeWidth: 2.5)) : const Icon(Icons.send),
              ),
            ]),
          ),
        ),
      ]),
    );
  }

  String _day(String iso) {
    final d = DateTime.parse(iso).toLocal(), n = DateTime.now();
    if (d.year == n.year && d.month == n.month && d.day == n.day) return 'Today';
    final y = n.subtract(const Duration(days: 1));
    if (d.year == y.year && d.month == y.month && d.day == y.day) return 'Yesterday';
    return '${d.day}/${d.month}/${d.year}';
  }
}

class _Bubble extends StatelessWidget {
  final FilesApi api;
  final Map m;
  final bool group, seen;
  final List<Map> all;
  final VoidCallback onLong;
  final VoidCallback? onRetry;
  const _Bubble({required this.api, required this.m, required this.group, required this.seen, required this.all, required this.onLong, this.onRetry});

  @override
  Widget build(BuildContext context) {
    final cs = Theme.of(context).colorScheme;
    final mine = m['mine'] == true;
    final files = (m['files'] as List).cast<Map>();
    final media = files.where((f) => f['kind'] == 'image' || f['kind'] == 'video').toList();
    final docs = files.where((f) => !media.contains(f)).toList();
    final rx = (m['reactions'] as Map? ?? {});
    final at = DateTime.parse(m['at'] as String).toLocal();
    final bg = mine ? (Theme.of(context).brightness == Brightness.dark ? const Color(0xFF1E4D36) : const Color(0xFFDFF3E8)) : cs.surfaceContainerHigh;
    void view(Map f) {
      final allMedia = [for (final x in all) ...((x['files'] as List).cast<Map>().where((y) => y['kind'] == 'image' || y['kind'] == 'video'))];
      Navigator.of(context).push(MaterialPageRoute(builder: (_) => Viewer(api: api, list: allMedia, index: allMedia.indexWhere((y) => y['id'] == f['id']).clamp(0, allMedia.length - 1), me: const {}, reload: () {})));
    }

    return Align(
      alignment: mine ? Alignment.centerRight : Alignment.centerLeft,
      child: GestureDetector(
        onLongPress: m['deleted'] == true || m['local'] != null ? null : onLong,
        onTap: m['local'] == 'failed' ? onRetry : null,
        child: Container(
          constraints: BoxConstraints(maxWidth: MediaQuery.of(context).size.width * .8),
          margin: const EdgeInsets.symmetric(vertical: 3),
          child: Column(crossAxisAlignment: mine ? CrossAxisAlignment.end : CrossAxisAlignment.start, children: [
            Container(
              padding: const EdgeInsets.fromLTRB(10, 7, 10, 5),
              decoration: BoxDecoration(
                color: bg,
                borderRadius: BorderRadius.only(
                  topLeft: const Radius.circular(16), topRight: const Radius.circular(16),
                  bottomLeft: Radius.circular(mine ? 16 : 4), bottomRight: Radius.circular(mine ? 4 : 16)),
              ),
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                if (group && !mine) Text(m['sender'] as String, style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 12, color: Color(0xFF0C4DA2))),
                if (m['reply'] != null)
                  Container(
                    margin: const EdgeInsets.only(bottom: 4, top: 2),
                    padding: const EdgeInsets.fromLTRB(8, 4, 8, 4),
                    decoration: BoxDecoration(color: Colors.black.withValues(alpha: .05), borderRadius: BorderRadius.circular(6), border: const Border(left: BorderSide(color: Brand.green, width: 3))),
                    child: Text('${m['reply']['sender']}: ${m['reply']['text']}', maxLines: 2, overflow: TextOverflow.ellipsis, style: const TextStyle(fontSize: 12)),
                  ),
                if (media.isNotEmpty)
                  Padding(
                    padding: const EdgeInsets.only(bottom: 4),
                    child: ClipRRect(
                      borderRadius: BorderRadius.circular(10),
                      child: media.length == 1
                          ? GestureDetector(
                              onTap: () => view(media[0]),
                              child: ConstrainedBox(
                                constraints: const BoxConstraints(maxHeight: 320, minWidth: 160),
                                child: Stack(alignment: Alignment.center, children: [
                                  media[0]['thumb'] == true
                                      ? Image.network(api.thumbUrl(media[0]['id'] as String, medium: true), headers: api.auth, fit: BoxFit.cover)
                                      : Container(height: 160, color: Colors.black12, child: Icon(kindIcon(media[0]['kind'] as String?), size: 48)),
                                  if (media[0]['kind'] == 'video') const Icon(Icons.play_circle_fill, size: 54, color: Colors.white),
                                ]),
                              ),
                            )
                          : SizedBox(
                              width: 240,
                              child: GridView.count(
                                crossAxisCount: 2,
                                shrinkWrap: true,
                                physics: const NeverScrollableScrollPhysics(),
                                mainAxisSpacing: 2,
                                crossAxisSpacing: 2,
                                children: [
                                  for (var i = 0; i < media.length && i < 4; i++)
                                    GestureDetector(
                                      onTap: () => view(media[i]),
                                      child: Stack(fit: StackFit.expand, children: [
                                        FileThumb(api: api, f: media[i], size: 120),
                                        if (media[i]['kind'] == 'video') const Center(child: Icon(Icons.play_circle_fill, color: Colors.white)),
                                        if (i == 3 && media.length > 4)
                                          Container(color: Colors.black45, alignment: Alignment.center, child: Text('+${media.length - 4}', style: const TextStyle(color: Colors.white, fontSize: 22, fontWeight: FontWeight.w700))),
                                      ]),
                                    ),
                                ],
                              ),
                            ),
                    ),
                  ),
                for (final f in docs)
                  InkWell(
                    onTap: () => openWithPhone(context, api, f),
                    child: Container(
                      margin: const EdgeInsets.only(bottom: 4),
                      padding: const EdgeInsets.all(8),
                      decoration: BoxDecoration(color: Colors.black.withValues(alpha: .04), borderRadius: BorderRadius.circular(8)),
                      child: Row(mainAxisSize: MainAxisSize.min, children: [
                        Icon(kindIcon(f['kind'] as String?), color: kindColor(f['kind'] as String?), size: 30),
                        const SizedBox(width: 8),
                        Flexible(
                          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                            Text(f['name'] as String, maxLines: 2, overflow: TextOverflow.ellipsis, style: const TextStyle(fontWeight: FontWeight.w600, fontSize: 13)),
                            Text(fsize(f['size'] as num), style: const TextStyle(fontSize: 11)),
                          ]),
                        ),
                      ]),
                    ),
                  ),
                if (m['local'] != null && (m['names'] as List).isNotEmpty)
                  Text('📎 ${(m['names'] as List).join(', ')}', style: const TextStyle(fontSize: 13)),
                if (m['deleted'] == true)
                  Text('This message was deleted', style: TextStyle(fontStyle: FontStyle.italic, color: cs.outline))
                else if ((m['text'] as String).isNotEmpty)
                  SelectableText(m['text'] as String, style: const TextStyle(fontSize: 15)),
                Row(mainAxisSize: MainAxisSize.min, children: [
                  Text('${m['edited'] != null ? 'edited · ' : ''}${at.hour.toString().padLeft(2, '0')}:${at.minute.toString().padLeft(2, '0')}', style: TextStyle(fontSize: 11, color: cs.outline)),
                  if (m['local'] == 'sending') ...[
                    const SizedBox(width: 3),
                    Icon(Icons.schedule, size: 14, color: cs.outline), // saved here, on its way
                  ] else if (m['local'] == 'failed') ...[
                    const SizedBox(width: 4),
                    const Icon(Icons.error_outline, size: 15, color: Colors.red),
                    const Text(' Not sent · tap to try again', style: TextStyle(fontSize: 11, color: Colors.red)),
                  ] else if (mine && m['deleted'] != true) ...[
                    const SizedBox(width: 3),
                    Icon(seen ? Icons.done_all : Icons.done, size: 15, color: seen ? const Color(0xFF2A8BD6) : cs.outline),
                  ],
                ]),
              ]),
            ),
            if (rx.isNotEmpty)
              Container(
                margin: const EdgeInsets.only(top: 2),
                padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 1),
                decoration: BoxDecoration(color: cs.surface, borderRadius: BorderRadius.circular(12), boxShadow: const [BoxShadow(blurRadius: 2, color: Colors.black12)]),
                child: Text(rx.entries.map((e) => '${e.key}${(e.value as int) > 1 ? e.value : ''}').join(' ')),
              ),
          ]),
        ),
      ),
    );
  }
}

class _ChatMedia extends StatelessWidget {
  final FilesApi api;
  final String cid;
  const _ChatMedia({required this.api, required this.cid});
  @override
  Widget build(BuildContext context) => DefaultTabController(
        length: 2,
        child: Scaffold(
          appBar: AppBar(title: const Text('Shared in this chat'), bottom: const TabBar(tabs: [Tab(text: 'Photos & videos'), Tab(text: 'Documents')])),
          body: FutureBuilder<List<Map<String, dynamic>>>(
            future: Future.wait([api.get('chats/$cid/media?kind=media'), api.get('chats/$cid/media?kind=docs')]),
            builder: (c, s) {
              if (!s.hasData) return const Center(child: CircularProgressIndicator());
              final media = (s.data![0]['files'] as List).cast<Map>(), docs = (s.data![1]['files'] as List).cast<Map>();
              return TabBarView(children: [
                GridView.builder(
                  padding: const EdgeInsets.all(2),
                  gridDelegate: const SliverGridDelegateWithMaxCrossAxisExtent(maxCrossAxisExtent: 130, mainAxisSpacing: 2, crossAxisSpacing: 2),
                  itemCount: media.length,
                  itemBuilder: (c, i) => GestureDetector(
                    onTap: () => Navigator.of(c).push(MaterialPageRoute(builder: (_) => Viewer(api: api, list: media, index: i, me: const {}, reload: () {}))),
                    child: FileThumb(api: api, f: media[i], size: 130),
                  ),
                ),
                ListView(children: [for (final f in docs) FileRow(api: api, f: f, onTap: () => openWithPhone(c, api, f))]),
              ]);
            },
          ),
        ),
      );
}
