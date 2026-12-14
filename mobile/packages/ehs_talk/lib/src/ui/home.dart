import 'dart:async';

import 'package:flutter/material.dart';

import '../api.dart';
import '../models.dart';
import '../phone.dart';
import 'call.dart';
import 'chat.dart';
import 'common.dart';

/// Chats · Calls · Keypad (· Online, for staff). Used full screen by the EHS Talk app and as the
/// "Calls" tab of the EHS app.
class TalkHome extends StatefulWidget {
  final TalkApi api;
  final TalkPhone phone;
  final TalkMe me;
  final bool showAppBar;
  final VoidCallback? onSignOut;
  final void Function(TalkMe me)? onMeChanged;
  const TalkHome({super.key, required this.api, required this.phone, required this.me, this.showAppBar = true,
      this.onSignOut, this.onMeChanged});

  /// Show the call screen (placing a call to [number], or for the call ringing now when [number] is empty).
  static Future<void> openCall(BuildContext context, TalkApi api, TalkPhone phone,
      {String number = '', String name = ''}) async {
    if (number.isNotEmpty) {
      if (!phone.registered) {
        talkToast(context, 'Connecting to the call server… try again in a moment.');
        return;
      }
      final ok = await phone.dial(number);
      if (!ok) return;
    }
    if (!context.mounted) return;
    await Navigator.of(context).push(MaterialPageRoute(
      fullscreenDialog: true,
      builder: (_) => CallScreen(
        phone: phone,
        number: number,
        name: name,
        onUnanswered: (n, nm) {
          if (!context.mounted) return;
          talkToast(context, 'No answer — leave a voice note.');
          Navigator.of(context).push(MaterialPageRoute(builder: (_) => ChatScreen(api: api, number: n, name: nm)));
        },
      ),
    ));
  }

  @override
  State<TalkHome> createState() => _TalkHomeState();
}

class _TalkHomeState extends State<TalkHome> with SingleTickerProviderStateMixin {
  late final TabController _tabs = TabController(length: widget.me.isStaff ? 4 : 3, vsync: this);
  List<Chat> _chats = [];
  List<CallRow> _calls = [];
  List<Map<String, dynamic>> _online = [];
  double _since = 0;
  Timer? _poll;
  final _dial = TextEditingController();

  TalkMe get me => widget.me;

  @override
  void initState() {
    super.initState();
    _refresh();
    _poll = Timer.periodic(const Duration(seconds: 4), (_) => _check());
    widget.phone.addListener(_phoneChanged);
  }

  @override
  void dispose() {
    _poll?.cancel();
    widget.phone.removeListener(_phoneChanged);
    _tabs.dispose();
    _dial.dispose();
    super.dispose();
  }

  void _phoneChanged() {
    if (mounted) setState(() {});
    if (!widget.phone.busy) _loadCalls();
  }

  Future<void> _refresh() async {
    try {
      final c = await widget.api.chats();
      if (mounted) setState(() => _chats = c);
    } catch (_) {}
    _loadCalls();
    if (me.isStaff) {
      try {
        final o = await widget.api.online();
        if (mounted) setState(() => _online = o);
      } catch (_) {}
    }
  }

  Future<void> _loadCalls() async {
    try {
      final c = await widget.api.calls();
      if (mounted) setState(() => _calls = c);
    } catch (_) {}
  }

  Future<void> _check() async {
    try {
      final (now, chats) = await widget.api.poll(_since);
      _since = now;
      if (chats != null && mounted) setState(() => _chats = chats);
    } catch (_) {}
  }

  void _openChat(String number, String name, {bool asSupport = false}) => Navigator.of(context).push(MaterialPageRoute(
      builder: (_) => ChatScreen(
            api: widget.api,
            number: number,
            name: name,
            asSupport: asSupport,
            onCall: asSupport || number == me.supportNumber && !me.canSupport
                ? null
                : () => TalkHome.openCall(context, widget.api, widget.phone, number: number, name: name),
          ))).then((_) => _refresh());

  void _call(String number, String name) =>
      TalkHome.openCall(context, widget.api, widget.phone, number: number, name: name);

  @override
  Widget build(BuildContext context) {
    final unread = _chats.fold<int>(0, (n, c) => n + c.unread);
    final tabs = TabBar(
      controller: _tabs,
      labelColor: Colors.white,
      unselectedLabelColor: Colors.white70,
      indicatorColor: Colors.white,
      tabs: [
        Tab(child: Row(mainAxisSize: MainAxisSize.min, children: [
          const Text('Chats'),
          if (unread > 0) ...[const SizedBox(width: 6), Badge(label: Text('$unread'))],
        ])),
        const Tab(text: 'Calls'),
        const Tab(text: 'Keypad'),
        if (me.isStaff) Tab(text: 'Online (${_online.length})'),
      ],
    );
    final body = TabBarView(controller: _tabs, children: [
      _chatsPane(),
      _callsPane(),
      _keypad(),
      if (me.isStaff) _onlinePane(),
    ]);
    final status = Row(children: [
      Icon(Icons.phone, size: 14, color: widget.phone.registered ? Colors.white : Colors.white38),
      const SizedBox(width: 4),
      Text(widget.phone.status, style: const TextStyle(fontSize: 12, color: Colors.white70)),
    ]);
    return Scaffold(
      appBar: AppBar(
        backgroundColor: talkGreen,
        foregroundColor: Colors.white,
        automaticallyImplyLeading: widget.showAppBar,
        title: InkWell(
          onTap: _profile,
          child: Row(children: [
            TalkAvatar(name: me.name, number: me.number, size: 34),
            const SizedBox(width: 10),
            Expanded(
                child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text(me.name, overflow: TextOverflow.ellipsis, style: const TextStyle(fontSize: 17)),
              Text('${me.number} · ${widget.phone.status}', style: const TextStyle(fontSize: 12, color: Colors.white70)),
            ])),
          ]),
        ),
        actions: [if (!widget.showAppBar) Padding(padding: const EdgeInsets.only(right: 8), child: status)],
        bottom: tabs,
      ),
      body: body,
      floatingActionButton: FloatingActionButton(
        backgroundColor: talkGreen2,
        foregroundColor: Colors.white,
        onPressed: _newChat,
        tooltip: 'New chat',
        child: const Icon(Icons.edit),
      ),
    );
  }

  Widget _chatsPane() {
    final support = _chats.where((c) => c.withNumber == me.supportNumber).toList();
    final mine = _chats.where((c) => c.withNumber != me.supportNumber && !c.support).toList();
    final inbox = _chats.where((c) => c.support).toList();
    return RefreshIndicator(
      onRefresh: _refresh,
      child: ListView(children: [
        if (!me.isStaff)
          ListTile(
            tileColor: const Color(0xFFF3FBF6),
            leading: const TalkAvatar(name: '', number: '', icon: Icons.support_agent),
            title: Text(me.supportName, style: const TextStyle(fontWeight: FontWeight.w600)),
            subtitle: Text(support.isNotEmpty ? support.first.last.text : 'Questions, buying more time — write or call',
                maxLines: 1, overflow: TextOverflow.ellipsis),
            trailing: support.isNotEmpty && support.first.unread > 0 ? Badge(label: Text('${support.first.unread}')) : null,
            onTap: () => _openChat(me.supportNumber, me.supportName),
          ),
        if (inbox.isNotEmpty) ...[
          const Padding(padding: EdgeInsets.fromLTRB(16, 12, 16, 4),
              child: Text('SUPPORT INBOX', style: TextStyle(fontSize: 12, fontWeight: FontWeight.w700, color: talkGreen))),
          for (final c in inbox) _chatTile(c, asSupport: true),
          const Divider(),
        ],
        for (final c in mine) _chatTile(c),
        if (mine.isEmpty && inbox.isEmpty)
          const Padding(padding: EdgeInsets.all(32),
              child: Text('No chats yet. Tap ✎ to write to someone.', textAlign: TextAlign.center)),
      ]),
    );
  }

  Widget _chatTile(Chat c, {bool asSupport = false}) {
    final l = c.last;
    final preview = l.kind == 'voice' ? '🎤 Voice note' : l.kind == 'image' ? '📷 Picture' : l.kind == 'file' ? '📎 File' : l.text;
    return ListTile(
      leading: TalkAvatar(name: c.name, number: c.withNumber),
      title: Text(c.name.isNotEmpty ? c.name : pretty(c.withNumber), style: const TextStyle(fontWeight: FontWeight.w600)),
      subtitle: Row(children: [
        if (l.mine) ...[
          Icon(l.read ? Icons.done_all : Icons.done, size: 16, color: l.read ? const Color(0xFF53BDEB) : Colors.black45),
          const SizedBox(width: 3),
        ],
        Expanded(child: Text(preview, maxLines: 1, overflow: TextOverflow.ellipsis)),
      ]),
      trailing: Column(mainAxisAlignment: MainAxisAlignment.center, crossAxisAlignment: CrossAxisAlignment.end, children: [
        Text(when(l.at), style: TextStyle(fontSize: 12, color: c.unread > 0 ? talkGreen2 : Colors.black45)),
        if (c.unread > 0) ...[const SizedBox(height: 4), Badge(backgroundColor: talkGreen2, label: Text('${c.unread}'))],
      ]),
      onTap: () => _openChat(c.withNumber, c.name, asSupport: asSupport),
    );
  }

  Widget _callsPane() => RefreshIndicator(
        onRefresh: _loadCalls,
        child: _calls.isEmpty
            ? ListView(children: const [Padding(padding: EdgeInsets.all(32), child: Text('No calls yet.', textAlign: TextAlign.center))])
            : ListView(children: [
                for (final c in _calls)
                  ListTile(
                    leading: TalkAvatar(name: c.name, number: c.withNumber),
                    title: Text(c.name.isNotEmpty ? c.name : pretty(c.withNumber)),
                    subtitle: Row(children: [
                      Icon(c.out ? Icons.call_made : Icons.call_received, size: 16,
                          color: c.missed ? Colors.red : (c.out ? const Color(0xFF53BDEB) : talkGreen2)),
                      const SizedBox(width: 4),
                      Text('${when(c.at)} · ${c.status == 'answered' ? mmss(c.seconds) : c.status}'),
                    ]),
                    trailing: IconButton(icon: const Icon(Icons.call, color: talkGreen), onPressed: () => _call(c.withNumber, c.name)),
                  ),
              ]),
      );

  Widget _keypad() => ListView(padding: const EdgeInsets.all(24), children: [
        TextField(
          controller: _dial,
          textAlign: TextAlign.center,
          keyboardType: TextInputType.phone,
          style: const TextStyle(fontSize: 30, letterSpacing: 2),
          decoration: const InputDecoration(border: InputBorder.none, hintText: 'Number'),
        ),
        const SizedBox(height: 12),
        GridView.count(
          crossAxisCount: 3,
          shrinkWrap: true,
          physics: const NeverScrollableScrollPhysics(),
          mainAxisSpacing: 12,
          crossAxisSpacing: 12,
          childAspectRatio: 1.4,
          children: [
            for (final k in '123456789*0#'.split(''))
              TextButton(
                style: TextButton.styleFrom(backgroundColor: const Color(0xFFF0F2F5), shape: const StadiumBorder()),
                onPressed: () => setState(() => _dial.text += k),
                child: Text(k, style: const TextStyle(fontSize: 26, color: Colors.black87)),
              ),
          ],
        ),
        const SizedBox(height: 16),
        Row(mainAxisAlignment: MainAxisAlignment.spaceEvenly, children: [
          IconButton.filledTonal(
              iconSize: 28,
              onPressed: () {
                final n = _dial.text.replaceAll(RegExp(r'[^\d+]'), '');
                if (n.isNotEmpty) _openChat(n, '');
              },
              icon: const Icon(Icons.chat_bubble_outline),
              tooltip: 'Write'),
          IconButton.filled(
              iconSize: 34,
              style: IconButton.styleFrom(backgroundColor: talkGreen2, padding: const EdgeInsets.all(18)),
              onPressed: me.canCall ? () => _call(_dial.text, '') : null,
              icon: const Icon(Icons.call),
              tooltip: 'Call'),
          IconButton.filledTonal(
              iconSize: 28,
              onPressed: () => setState(() =>
                  _dial.text = _dial.text.isEmpty ? '' : _dial.text.substring(0, _dial.text.length - 1)),
              icon: const Icon(Icons.backspace_outlined),
              tooltip: 'Delete'),
        ]),
        const SizedBox(height: 18),
        Text('${me.supportNumber} ${me.supportName} · ${me.echoNumber} sound test · 4 digits: someone here · '
            'site code + number: a partner site${me.canWorld ? ' · 7 digits or +…: a phone number' : ''}',
            textAlign: TextAlign.center, style: const TextStyle(fontSize: 12, color: Colors.black54)),
      ]);

  Widget _onlinePane() => RefreshIndicator(
        onRefresh: _refresh,
        child: ListView(children: [
          ListTile(
            leading: const Icon(Icons.campaign_outlined, color: talkGreen),
            title: const Text('Message everyone online'),
            onTap: _broadcast,
          ),
          const Divider(height: 1),
          for (final o in _online)
            ListTile(
              leading: TalkAvatar(name: '${o['name'] ?? ''}', number: '${o['number'] ?? o['ip']}'),
              title: Text('${(o['name'] ?? '') != '' ? o['name'] : o['who']}'),
              subtitle: Text('${o['number'] != '' ? 'Number ${o['number']} · ' : 'No Talk number yet · '}${o['ip']}'),
              trailing: '${o['number']}'.isEmpty
                  ? null
                  : Row(mainAxisSize: MainAxisSize.min, children: [
                      IconButton(icon: const Icon(Icons.chat_bubble_outline), onPressed: () => _openChat('${o['number']}', '${o['name']}')),
                      IconButton(icon: const Icon(Icons.call, color: talkGreen), onPressed: () => _call('${o['number']}', '${o['name']}')),
                    ]),
            ),
          if (_online.isEmpty) const Padding(padding: EdgeInsets.all(32), child: Text('Nobody online.', textAlign: TextAlign.center)),
        ]),
      );

  Future<void> _broadcast() async {
    final c = TextEditingController();
    final ok = await showDialog<bool>(
      context: context,
      builder: (d) => AlertDialog(
        title: const Text('Message everyone online'),
        content: TextField(controller: c, maxLines: 3, decoration: const InputDecoration(hintText: 'Double data tonight!')),
        actions: [
          TextButton(onPressed: () => Navigator.pop(d, false), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(d, true), child: const Text('Send')),
        ],
      ),
    );
    if (ok != true || c.text.trim().isEmpty) return;
    try {
      final n = await widget.api.broadcast(c.text.trim());
      if (mounted) talkToast(context, 'Sent to $n customer${n == 1 ? '' : 's'}.');
    } on TalkError catch (e) {
      if (mounted) talkToast(context, e.message);
    }
  }

  Future<void> _newChat() async {
    final q = TextEditingController();
    List<Person> people = [];
    var asked = false; // the first look happens once, not on every rebuild
    await showModalBottomSheet(
      context: context,
      isScrollControlled: true,
      showDragHandle: true,
      builder: (sheet) => StatefulBuilder(builder: (sheet, setS) {
        Future<void> search() async {
          try {
            final p = await widget.api.directory(q.text.trim());
            setS(() => people = p);
          } catch (_) {}
        }

        if (!asked) {
          asked = true;
          search();
        }
        return Padding(
          padding: EdgeInsets.only(left: 16, right: 16, bottom: MediaQuery.of(sheet).viewInsets.bottom + 16),
          child: Column(mainAxisSize: MainAxisSize.min, children: [
            TextField(
              controller: q,
              autofocus: true,
              decoration: const InputDecoration(hintText: 'Number or name', prefixIcon: Icon(Icons.search)),
              onChanged: (_) => search(),
              onSubmitted: (v) {
                final n = v.replaceAll(RegExp(r'[^\d+]'), '');
                if (n.isNotEmpty) {
                  Navigator.pop(sheet);
                  _openChat(n, '');
                }
              },
            ),
            ConstrainedBox(
              constraints: BoxConstraints(maxHeight: MediaQuery.of(sheet).size.height * .5),
              child: ListView(shrinkWrap: true, children: [
                for (final p in people)
                  ListTile(
                    leading: TalkAvatar(name: p.name, number: p.number),
                    title: Text(p.name),
                    subtitle: Text('${p.number}${p.kind == 'staff' ? ' · staff' : p.kind == 'phone' ? ' · desk phone' : ''}'),
                    trailing: IconButton(
                        icon: const Icon(Icons.call, color: talkGreen),
                        onPressed: () {
                          Navigator.pop(sheet);
                          _call(p.number, p.name);
                        }),
                    onTap: () {
                      Navigator.pop(sheet);
                      _openChat(p.number, p.name);
                    },
                  ),
              ]),
            ),
          ]),
        );
      }),
    );
  }

  Future<void> _profile() async {
    final name = TextEditingController(text: me.name);
    var found = me.discoverable;
    await showModalBottomSheet(
      context: context,
      isScrollControlled: true,
      showDragHandle: true,
      builder: (sheet) => StatefulBuilder(
        builder: (sheet, setS) => Padding(
          padding: EdgeInsets.fromLTRB(20, 0, 20, MediaQuery.of(sheet).viewInsets.bottom + 20),
          child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, children: [
            const Text('Your number', style: TextStyle(color: Colors.black54)),
            Text(me.number, style: const TextStyle(fontSize: 34, fontWeight: FontWeight.w700, color: talkGreen, letterSpacing: 2)),
            Text('From partner sites: ${me.site} ${me.number}', style: const TextStyle(color: Colors.black54)),
            const SizedBox(height: 12),
            TextField(controller: name, maxLength: 60, decoration: const InputDecoration(labelText: 'Your name')),
            SwitchListTile(
              contentPadding: EdgeInsets.zero,
              value: found,
              onChanged: (v) => setS(() => found = v),
              title: const Text('People can find me by name'),
            ),
            Row(children: [
              Expanded(
                child: FilledButton(
                  onPressed: () async {
                    try {
                      final m = await widget.api.updateMe(name: name.text.trim(), discoverable: found);
                      widget.onMeChanged?.call(m);
                      if (sheet.mounted) Navigator.pop(sheet);
                    } on TalkError catch (e) {
                      if (mounted) talkToast(context, e.message);
                    }
                  },
                  child: const Text('Save'),
                ),
              ),
              const SizedBox(width: 8),
              OutlinedButton(
                  onPressed: () {
                    Navigator.pop(sheet);
                    _call(me.echoNumber, 'Sound test');
                  },
                  child: const Text('Test sound')),
            ]),
            if (widget.onSignOut != null)
              TextButton(
                  onPressed: () {
                    Navigator.pop(sheet);
                    widget.onSignOut!();
                  },
                  child: const Text('Sign out', style: TextStyle(color: Colors.red))),
          ]),
        ),
      ),
    );
  }
}
