import 'dart:io';

import 'package:ehs_sos_guard/ehs_sos_guard.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';

import 'api.dart';
import 'ui.dart';

/// An alert, full screen, in its level's colour: what, where, from whom, how many are coming — and the answers.
/// It follows the feed while it is open (the counts grow, "help is there", "over").
class AlarmPage extends StatefulWidget {
  final String alertId;
  final SosApi api;
  final ValueListenable<Feed?> feed;
  final List<Contact> numbers;
  const AlarmPage({super.key, required this.alertId, required this.api, required this.feed, required this.numbers});

  @override
  State<AlarmPage> createState() => _AlarmPageState();
}

class _AlarmPageState extends State<AlarmPage> {
  double? _dist, _bear;
  bool _busy = false;

  @override
  void initState() {
    super.initState();
    _direction();
  }

  /// How far, which way: when the alert has a spot (a responder, or "everyone sees the spot") and so does this phone.
  Future<void> _direction() async {
    final a = widget.feed.value?.byId(widget.alertId);
    final lat = a?.lat, lon = a?.lon;
    if (lat == null || lon == null) return;
    final p = await locate();
    if (p == null || !mounted) return;
    setState(() {
      _dist = distance(p.latitude, p.longitude, lat, lon);
      _bear = bearing(p.latitude, p.longitude, lat, lon);
    });
  }

  Future<void> _answer(String act, String done) async {
    setState(() => _busy = true);
    await SosGuard.siren(false);
    try {
      await widget.api.act(widget.alertId, act);
      await SosGuard.cancel(widget.alertId);
      if (mounted) toast(context, done);
    } on SosError catch (e) {
      if (mounted) toast(context, e.message);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Widget _button(String label, Color color, VoidCallback? onTap, {bool on = false}) => Padding(
        padding: const EdgeInsets.only(top: 10),
        child: SizedBox(
          width: double.infinity,
          child: FilledButton(
            style: FilledButton.styleFrom(
              backgroundColor: on ? Colors.white : color,
              foregroundColor: on ? color : Colors.white,
              padding: const EdgeInsets.symmetric(vertical: 16),
              textStyle: const TextStyle(fontSize: 17, fontWeight: FontWeight.w800),
              shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(16)),
            ),
            onPressed: _busy ? null : onTap,
            child: Text(label),
          ),
        ),
      );

  @override
  Widget build(BuildContext context) => ValueListenableBuilder<Feed?>(
        valueListenable: widget.feed,
        builder: (context, f, _) {
          final a = f?.byId(widget.alertId);
          if (a == null) {
            return Scaffold(
              appBar: AppBar(),
              body: const Center(child: Text('This alert is over.', style: TextStyle(fontSize: 18))),
            );
          }
          final done = !a.open;
          final bg = done ? sosCard : levelColor(a.level);
          final top = done
              ? (a.status == 'false' ? 'FALSE ALARM' : 'OVER')
              : a.status == 'handled'
                  ? 'HELP IS THERE'
                  : a.levelLabel;
          final dist = _dist, bear = _bear;
          final lat = a.lat, lon = a.lon;
          return Scaffold(
            backgroundColor: bg,
            body: SafeArea(
              child: ListView(padding: const EdgeInsets.fromLTRB(20, 16, 20, 28), children: [
                Row(children: [
                  Container(
                    padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
                    decoration: BoxDecoration(color: Colors.black.withValues(alpha: .25), borderRadius: BorderRadius.circular(999)),
                    child: Text(top, style: const TextStyle(fontWeight: FontWeight.w900, letterSpacing: 1.2, color: Colors.white)),
                  ),
                  const Spacer(),
                  IconButton(
                    tooltip: 'Close',
                    icon: const Icon(Icons.close, color: Colors.white),
                    onPressed: () => Navigator.of(context).maybePop(),
                  ),
                ]),
                const SizedBox(height: 18),
                Center(child: Text(done ? '✅' : a.icon, style: const TextStyle(fontSize: 84))),
                const SizedBox(height: 8),
                Text(a.title,
                    textAlign: TextAlign.center,
                    style: const TextStyle(fontSize: 30, fontWeight: FontWeight.w900, color: Colors.white, height: 1.15)),
                if (a.where.isNotEmpty)
                  Padding(
                    padding: const EdgeInsets.only(top: 8),
                    child: Text(a.where,
                        textAlign: TextAlign.center,
                        style: const TextStyle(fontSize: 19, fontWeight: FontWeight.w700, color: Colors.white)),
                  ),
                if (dist != null && bear != null)
                  Padding(
                    padding: const EdgeInsets.only(top: 12),
                    child: Row(mainAxisAlignment: MainAxisAlignment.center, children: [
                      const Icon(Icons.near_me, color: Colors.white),
                      const SizedBox(width: 6),
                      Text('${metres(dist)} ${compass(bear)} of you',
                          style: const TextStyle(fontSize: 18, fontWeight: FontWeight.w800, color: Colors.white)),
                    ]),
                  ),
                if (a.text.isNotEmpty)
                  Padding(
                    padding: const EdgeInsets.only(top: 12),
                    child: Text(a.text, textAlign: TextAlign.center, style: const TextStyle(fontSize: 16, color: Colors.white)),
                  ),
                Padding(
                  padding: const EdgeInsets.only(top: 10),
                  child: Text(
                    [if (a.from.isNotEmpty) 'From ${a.from}', ago(a.at, f?.now), if (a.phone.isNotEmpty) '☎ ${a.phone}']
                        .where((s) => s.isNotEmpty)
                        .join(' · '),
                    textAlign: TextAlign.center,
                    style: TextStyle(color: Colors.white.withValues(alpha: .85)),
                  ),
                ),
                const SizedBox(height: 14),
                Wrap(alignment: WrapAlignment.center, spacing: 8, runSpacing: 8, children: [
                  _count('🏃', a.counts.coming, 'coming'),
                  _count('✅', a.counts.safe, 'safe'),
                  _count('🆘', a.counts.need, 'need help'),
                  _count('👁', a.counts.seen, 'saw it'),
                ]),
                const SizedBox(height: 8),
                if (!done && !a.mine && a.asksSafe) ...[
                  _button(a.answer == 'safe' ? '✅ You are safe ✓' : "✅ I'm safe", const Color(0xFF15803D),
                      () => _answer('safe', 'The others see that you are safe.'),
                      on: a.answer == 'safe'),
                  _button(a.answer == 'need' ? '🆘 You asked for help ✓' : '🆘 I need help', const Color(0xFFB45309),
                      () => _answer('need', 'The staff and the others see that you need help.'),
                      on: a.answer == 'need'),
                ] else if (!done && !a.mine && a.kind != 'clear')
                  _button(a.answer == 'coming' ? '🏃 You are coming ✓' : "🏃 I'm coming to help", const Color(0xFF15803D),
                      () => _answer('coming', 'Thank you — the others see you are coming.'),
                      on: a.answer == 'coming'),
                if (lat != null && lon != null)
                  _button('🗺  Open in maps', Colors.black.withValues(alpha: .3), () async {
                    if (!await SosGuard.showOnMap(lat, lon) && context.mounted) toast(context, 'No map app on this phone.');
                  }),
                _button('🔇  Stop the sound', Colors.black.withValues(alpha: .3), () => SosGuard.siren(false)),
                if (widget.numbers.isNotEmpty) ...[
                  const SizedBox(height: 18),
                  NumberChips(numbers: widget.numbers),
                ],
              ]),
            ),
          );
        },
      );

  Widget _count(String icon, int n, String label) => Container(
        padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 7),
        decoration: BoxDecoration(color: Colors.black.withValues(alpha: .22), borderRadius: BorderRadius.circular(999)),
        child: Text('$icon $n $label', style: const TextStyle(color: Colors.white, fontWeight: FontWeight.w700)),
      );
}

/// After pressing SOS: what is happening, where, a voice note — while the others are being alerted.
class SentSheet extends StatefulWidget {
  final SosApi api;
  final String alertId;
  final ValueListenable<Feed?> feed;
  final SosInfo info;
  const SentSheet({super.key, required this.api, required this.alertId, required this.feed, required this.info});

  @override
  State<SentSheet> createState() => _SentSheetState();
}

class _SentSheetState extends State<SentSheet> {
  static const kinds = [
    ['medical', '🚑 Medical'],
    ['fire', '🔥 Fire'],
    ['danger', '⚠️ Danger'],
    ['flood', '🌊 Flood'],
    ['lost', '🧒 Lost person'],
    ['other', '❗ Other'],
  ];
  final _place = TextEditingController();
  String? _kind;
  String _geo = 'Looking for your location…';

  @override
  void initState() {
    super.initState();
    _spot();
  }

  @override
  void dispose() {
    _place.dispose();
    super.dispose();
  }

  Future<void> _spot() async {
    final p = await locate();
    if (!mounted) return;
    if (p == null) {
      setState(() => _geo = 'No location on this phone — tap a landmark or type where you are.');
      return;
    }
    try {
      await widget.api.act(widget.alertId, 'update', {'lat': p.latitude, 'lon': p.longitude, 'accuracy': p.accuracy});
      if (mounted) setState(() => _geo = 'Your location was sent (± ${p.accuracy.round()} m).');
    } on SosError catch (e) {
      if (mounted) setState(() => _geo = e.message);
    }
  }

  Future<void> _update(Map<String, Object?> more, String done) async {
    try {
      await widget.api.act(widget.alertId, 'update', more);
      if (mounted) toast(context, done);
    } on SosError catch (e) {
      if (mounted) toast(context, e.message);
    }
  }

  Future<void> _cancel() async {
    final sure = await showDialog<bool>(
      context: context,
      builder: (c) => AlertDialog(
        title: const Text('Was it a mistake?'),
        content: const Text('Everyone is told it was a false alarm.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('No, I need help')),
          FilledButton(onPressed: () => Navigator.pop(c, true), child: const Text('Yes, cancel it')),
        ],
      ),
    );
    if (sure != true) return;
    try {
      await widget.api.act(widget.alertId, 'cancel');
      if (mounted) Navigator.of(context).pop();
    } on SosError catch (e) {
      if (mounted) toast(context, e.message);
    }
  }

  Widget _h(String t) =>
      Padding(padding: const EdgeInsets.only(top: 18, bottom: 8), child: Text(t, style: const TextStyle(fontWeight: FontWeight.w800, fontSize: 16)));

  @override
  Widget build(BuildContext context) => Padding(
        padding: EdgeInsets.only(bottom: MediaQuery.of(context).viewInsets.bottom),
        child: SafeArea(
          child: SingleChildScrollView(
            padding: const EdgeInsets.fromLTRB(20, 8, 20, 20),
            child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
              const Center(child: _Pulse()),
              const SizedBox(height: 10),
              const Text('Help is being called',
                  textAlign: TextAlign.center, style: TextStyle(fontSize: 24, fontWeight: FontWeight.w900)),
              ValueListenableBuilder<Feed?>(
                valueListenable: widget.feed,
                builder: (context, f, _) {
                  final a = f?.byId(widget.alertId);
                  final c = a?.counts;
                  final txt = c == null
                      ? 'Alerting every phone…'
                      : '${c.seen} saw it · ${c.coming} coming to help${a?.status == 'handled' ? ' · help is there' : ''}';
                  return Padding(
                    padding: const EdgeInsets.only(top: 6),
                    child: Text(txt, textAlign: TextAlign.center, style: const TextStyle(color: sosDim, fontSize: 15)),
                  );
                },
              ),
              _h('What is happening?'),
              Wrap(spacing: 8, runSpacing: 8, children: [
                for (final k in kinds)
                  ChoiceChip(
                    label: Text(k[1]),
                    selected: _kind == k[0],
                    onSelected: (_) {
                      setState(() => _kind = k[0]);
                      _update({'kind': k[0]}, 'Sent: ${k[1]}');
                    },
                  ),
              ]),
              _h('Where are you?'),
              Text(_geo, style: const TextStyle(color: sosDim)),
              if (widget.info.places.isNotEmpty)
                Padding(
                  padding: const EdgeInsets.only(top: 8),
                  child: Wrap(spacing: 8, runSpacing: 8, children: [
                    for (final p in widget.info.places)
                      ActionChip(label: Text(p), onPressed: () => _update({'place': p}, 'Sent: $p')),
                  ]),
                ),
              const SizedBox(height: 8),
              Row(children: [
                Expanded(
                  child: TextField(
                    controller: _place,
                    maxLength: 120,
                    decoration: const InputDecoration(hintText: 'e.g. behind the market, blue gate', counterText: ''),
                  ),
                ),
                const SizedBox(width: 8),
                FilledButton(
                  onPressed: () {
                    final t = _place.text.trim();
                    if (t.isNotEmpty) _update({'place': t}, 'Sent: $t');
                  },
                  child: const Text('Send'),
                ),
              ]),
              const SizedBox(height: 16),
              RecordButton(
                maxSeconds: widget.info.voiceSeconds,
                label: 'Hold to say what happened',
                onDone: (File file, int secs) async {
                  await widget.api.sendVoice(file, secs, alert: widget.alertId);
                  if (mounted) toast(context, 'Your voice note went to every phone.');
                },
              ),
              const SizedBox(height: 16),
              Row(children: [
                Expanded(child: OutlinedButton(onPressed: () => Navigator.of(context).pop(), child: const Text('Back'))),
                const SizedBox(width: 10),
                Expanded(child: TextButton(onPressed: _cancel, child: const Text('It was a mistake'))),
              ]),
            ]),
          ),
        ),
      );
}

class _Pulse extends StatefulWidget {
  const _Pulse();
  @override
  State<_Pulse> createState() => _PulseState();
}

class _PulseState extends State<_Pulse> with SingleTickerProviderStateMixin {
  late final AnimationController _c = AnimationController(vsync: this, duration: const Duration(milliseconds: 1400))..repeat();

  @override
  void dispose() {
    _c.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => AnimatedBuilder(
        animation: _c,
        builder: (context, _) => Container(
          width: 64,
          height: 64,
          decoration: BoxDecoration(
            shape: BoxShape.circle,
            color: sosRed,
            boxShadow: [BoxShadow(color: sosRed.withValues(alpha: 1 - _c.value), blurRadius: 0, spreadRadius: 22 * _c.value)],
          ),
          child: const Icon(Icons.campaign, color: Colors.white, size: 32),
        ),
      );
}
