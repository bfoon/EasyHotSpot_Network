import 'dart:async';
import 'dart:io';

import 'package:audioplayers/audioplayers.dart';
import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';
import 'package:intl/intl.dart';
import 'package:path_provider/path_provider.dart';
import 'package:record/record.dart';

import '../api.dart';
import '../models.dart';
import 'common.dart';

/// One conversation: bubbles with read ticks, voice notes (hold the mic), pictures and files.
class ChatScreen extends StatefulWidget {
  final TalkApi api;
  final String number, name;
  final bool asSupport; // staff answering for the support line
  final VoidCallback? onCall;
  const ChatScreen({super.key, required this.api, required this.number, this.name = '', this.asSupport = false,
      this.onCall});

  @override
  State<ChatScreen> createState() => _ChatScreenState();
}

class _ChatScreenState extends State<ChatScreen> {
  final _text = TextEditingController();
  final _scroll = ScrollController();
  final _rec = AudioRecorder();
  List<Msg> _msgs = [];
  Timer? _poll;
  bool _recording = false;
  DateTime? _recStart;
  Timer? _recTick;

  @override
  void initState() {
    super.initState();
    _load();
    _poll = Timer.periodic(const Duration(seconds: 3), (_) => _load(quiet: true));
    _text.addListener(() => setState(() {}));
  }

  @override
  void dispose() {
    _poll?.cancel();
    _recTick?.cancel();
    _rec.dispose();
    _text.dispose();
    super.dispose();
  }

  Future<void> _load({bool quiet = false}) async {
    try {
      final m = await widget.api.thread(widget.number, asSupport: widget.asSupport);
      if (!mounted) return;
      final grew = m.length != _msgs.length;
      setState(() => _msgs = m);
      if (grew) {
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (_scroll.hasClients) _scroll.jumpTo(_scroll.position.maxScrollExtent);
        });
      }
    } on TalkError catch (e) {
      if (!quiet && mounted) talkToast(context, e.message);
    }
  }

  Future<void> _send() async {
    final t = _text.text.trim();
    if (t.isEmpty) return;
    _text.clear();
    try {
      await widget.api.send(widget.number, t, asSupport: widget.asSupport);
      await _load();
    } on TalkError catch (e) {
      if (mounted) talkToast(context, e.message);
    }
  }

  Future<void> _attach() async {
    final r = await FilePicker.platform.pickFiles(withData: false);
    final path = r?.files.single.path;
    if (path == null) return;
    final f = File(path);
    final lower = path.toLowerCase();
    final kind = RegExp(r'\.(jpe?g|png|gif|webp|heic)$').hasMatch(lower) ? 'image' : 'file';
    try {
      if (mounted) talkToast(context, 'Sending…');
      await widget.api.sendFile(widget.number, f, kind: kind, asSupport: widget.asSupport);
      await _load();
    } on TalkError catch (e) {
      if (mounted) talkToast(context, e.message);
    }
  }

  Future<void> _recordStart() async {
    if (_recording) return;
    if (!await _rec.hasPermission()) {
      if (mounted) talkToast(context, 'Allow the microphone to record voice notes.');
      return;
    }
    final dir = await getTemporaryDirectory();
    final path = '${dir.path}/voice-${DateTime.now().millisecondsSinceEpoch}.m4a';
    await _rec.start(const RecordConfig(encoder: AudioEncoder.aacLc, bitRate: 32000, sampleRate: 16000, numChannels: 1),
        path: path);
    setState(() {
      _recording = true;
      _recStart = DateTime.now();
    });
    _recTick = Timer.periodic(const Duration(milliseconds: 250), (_) => mounted ? setState(() {}) : null);
  }

  Future<void> _recordStop({bool cancel = false}) async {
    if (!_recording) return;
    _recTick?.cancel();
    final path = await _rec.stop();
    final secs = DateTime.now().difference(_recStart ?? DateTime.now()).inSeconds;
    setState(() => _recording = false);
    if (cancel || path == null) return;
    if (secs < 1) {
      if (mounted) talkToast(context, 'Hold the button to record.');
      return;
    }
    try {
      await widget.api.sendFile(widget.number, File(path), kind: 'voice', seconds: secs, asSupport: widget.asSupport);
      await _load();
    } on TalkError catch (e) {
      if (mounted) talkToast(context, e.message);
    } finally {
      try {
        File(path).deleteSync();
      } catch (_) {}
    }
  }

  @override
  Widget build(BuildContext context) {
    final title = widget.name.isNotEmpty ? widget.name : pretty(widget.number);
    String? lastDay;
    final items = <Widget>[];
    for (final m in _msgs) {
      final day = DateFormat('EEE d MMM').format(m.at);
      if (day != lastDay) {
        items.add(Center(
            child: Container(
                margin: const EdgeInsets.symmetric(vertical: 6),
                padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 3),
                decoration: BoxDecoration(color: Colors.white, borderRadius: BorderRadius.circular(8)),
                child: Text(day, style: const TextStyle(fontSize: 12, color: Colors.black54)))));
        lastDay = day;
      }
      items.add(_Bubble(msg: m, api: widget.api));
    }
    return Scaffold(
      appBar: AppBar(
        backgroundColor: talkGreen,
        foregroundColor: Colors.white,
        titleSpacing: 0,
        title: Row(children: [
          TalkAvatar(name: title, number: widget.number, size: 36),
          const SizedBox(width: 10),
          Expanded(
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text(title, overflow: TextOverflow.ellipsis),
            Text(widget.asSupport ? 'Answering as support' : pretty(widget.number),
                style: const TextStyle(fontSize: 12, color: Colors.white70)),
          ])),
        ]),
        actions: [if (widget.onCall != null) IconButton(onPressed: widget.onCall, icon: const Icon(Icons.call))],
      ),
      body: Column(children: [
        Expanded(
          child: Container(
            color: talkChatBg,
            child: ListView(controller: _scroll, padding: const EdgeInsets.all(10), children: items),
          ),
        ),
        if (_recording)
          Container(
            color: Colors.white,
            padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 10),
            child: Row(children: [
              const Icon(Icons.fiber_manual_record, color: Colors.red, size: 14),
              const SizedBox(width: 8),
              Text(mmss(DateTime.now().difference(_recStart ?? DateTime.now()).inSeconds)),
              const SizedBox(width: 12),
              const Expanded(child: Text('Release to send', style: TextStyle(color: Colors.black54))),
              TextButton(onPressed: () => _recordStop(cancel: true), child: const Text('Cancel')),
            ]),
          ),
        SafeArea(
          top: false,
          child: Container(
            color: const Color(0xFFF0F2F5),
            padding: const EdgeInsets.all(6),
            child: Row(children: [
              IconButton(onPressed: _attach, icon: const Icon(Icons.attach_file), tooltip: 'Picture or file'),
              Expanded(
                child: TextField(
                  controller: _text,
                  minLines: 1,
                  maxLines: 5,
                  textCapitalization: TextCapitalization.sentences,
                  decoration: InputDecoration(
                    hintText: 'Message',
                    filled: true,
                    fillColor: Colors.white,
                    contentPadding: const EdgeInsets.symmetric(horizontal: 16, vertical: 10),
                    border: OutlineInputBorder(borderRadius: BorderRadius.circular(24), borderSide: BorderSide.none),
                  ),
                ),
              ),
              const SizedBox(width: 6),
              _text.text.trim().isNotEmpty
                  ? IconButton.filled(
                      style: IconButton.styleFrom(backgroundColor: talkGreen2), onPressed: _send,
                      icon: const Icon(Icons.send))
                  : GestureDetector(
                      onLongPressStart: (_) => _recordStart(),
                      onLongPressEnd: (_) => _recordStop(),
                      child: IconButton.filled(
                        style: IconButton.styleFrom(backgroundColor: _recording ? Colors.red : talkGreen2),
                        onPressed: () => talkToast(context, 'Hold to record a voice note.'),
                        icon: const Icon(Icons.mic),
                      ),
                    ),
            ]),
          ),
        ),
      ]),
    );
  }
}

class _Bubble extends StatelessWidget {
  final Msg msg;
  final TalkApi api;
  const _Bubble({required this.msg, required this.api});

  @override
  Widget build(BuildContext context) {
    final m = msg;
    final children = <Widget>[];
    if (m.kind == 'voice' && m.file.isNotEmpty) children.add(VoiceNote(url: api.fileUrl(m.file), seconds: m.seconds));
    if (m.kind == 'image' && m.file.isNotEmpty) {
      children.add(ClipRRect(
          borderRadius: BorderRadius.circular(8),
          child: Image.network(api.fileUrl(m.file), width: 240, fit: BoxFit.cover,
              errorBuilder: (_, __, ___) => const Icon(Icons.broken_image))));
    }
    if (m.kind == 'file' && m.file.isNotEmpty) {
      children.add(Row(mainAxisSize: MainAxisSize.min, children: [
        const Icon(Icons.insert_drive_file_outlined, size: 18),
        const SizedBox(width: 4),
        Text('File (${(m.size / 1024).ceil()} KB)', style: const TextStyle(fontWeight: FontWeight.w600)),
      ]));
    }
    if (m.text.isNotEmpty) children.add(Text(m.text));
    children.add(Row(mainAxisSize: MainAxisSize.min, children: [
      if (!m.mine && m.fromName.isNotEmpty && m.from.length == 3)
        Text('${m.fromName} · ', style: const TextStyle(fontSize: 11, color: Colors.black45)),
      Text(DateFormat.Hm().format(m.at), style: const TextStyle(fontSize: 11, color: Colors.black45)),
      if (m.mine) ...[
        const SizedBox(width: 3),
        Icon(m.read ? Icons.done_all : (m.sent ? Icons.done : Icons.schedule), size: 15,
            color: m.read ? const Color(0xFF53BDEB) : Colors.black45),
      ],
    ]));
    return Align(
      alignment: m.mine ? Alignment.centerRight : Alignment.centerLeft,
      child: Container(
        constraints: BoxConstraints(maxWidth: MediaQuery.of(context).size.width * .8),
        margin: const EdgeInsets.symmetric(vertical: 2),
        padding: const EdgeInsets.fromLTRB(10, 7, 10, 5),
        decoration: BoxDecoration(
            color: m.mine ? talkMe : Colors.white,
            borderRadius: BorderRadius.circular(10),
            boxShadow: const [BoxShadow(color: Color(0x22000000), blurRadius: .5, offset: Offset(0, 1))]),
        child: Column(crossAxisAlignment: CrossAxisAlignment.end, mainAxisSize: MainAxisSize.min, children: children),
      ),
    );
  }
}

/// A voice note: play / pause, progress, length.
class VoiceNote extends StatefulWidget {
  final String url;
  final int seconds;
  const VoiceNote({super.key, required this.url, required this.seconds});
  @override
  State<VoiceNote> createState() => _VoiceNoteState();
}

class _VoiceNoteState extends State<VoiceNote> {
  final _p = AudioPlayer();
  Duration _pos = Duration.zero, _len = Duration.zero;
  bool _playing = false;
  final _subs = <StreamSubscription>[];

  @override
  void initState() {
    super.initState();
    _subs.add(_p.onPositionChanged.listen((d) => setState(() => _pos = d)));
    _subs.add(_p.onDurationChanged.listen((d) => setState(() => _len = d)));
    _subs.add(_p.onPlayerComplete.listen((_) => setState(() {
          _playing = false;
          _pos = Duration.zero;
        })));
  }

  @override
  void dispose() {
    for (final s in _subs) {
      s.cancel();
    }
    _p.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final total = _len.inMilliseconds > 0 ? _len : Duration(seconds: widget.seconds);
    final frac = total.inMilliseconds > 0 ? _pos.inMilliseconds / total.inMilliseconds : 0.0;
    return SizedBox(
      width: 220,
      child: Row(children: [
        IconButton.filled(
          style: IconButton.styleFrom(backgroundColor: talkGreen2),
          icon: Icon(_playing ? Icons.pause : Icons.play_arrow),
          onPressed: () async {
            if (_playing) {
              await _p.pause();
            } else {
              await _p.play(UrlSource(widget.url));
            }
            setState(() => _playing = !_playing);
          },
        ),
        Expanded(child: LinearProgressIndicator(value: frac.clamp(0.0, 1.0), color: talkGreen2)),
        const SizedBox(width: 8),
        Text(mmss(_playing ? _pos.inSeconds : total.inSeconds), style: const TextStyle(fontSize: 12)),
      ]),
    );
  }
}
