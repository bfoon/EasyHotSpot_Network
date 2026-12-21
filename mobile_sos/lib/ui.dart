import 'dart:async';
import 'dart:io';
import 'dart:math' as math;

import 'package:ehs_sos_guard/ehs_sos_guard.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:geolocator/geolocator.dart';
import 'package:path_provider/path_provider.dart';
import 'package:record/record.dart';

import 'api.dart';

/// Dark, big and readable in a hurry — the same look as the box's web app (static/panic/app.css).
const sosRed = Color(0xFFE02424);
const sosRedDark = Color(0xFF9B1515);
const sosBg = Color(0xFF140B0B);
const sosCard = Color(0xFF211414);
const sosLine = Color(0xFF3A2424);
const sosInk = Color(0xFFFBEEEE);
const sosDim = Color(0xFFC9A9A9);
const sosGreen = Color(0xFF22C55E);
const sosAmber = Color(0xFFF5A524);

ThemeData sosTheme() => ThemeData(
      useMaterial3: true,
      brightness: Brightness.dark,
      colorSchemeSeed: sosRed,
      scaffoldBackgroundColor: sosBg,
      appBarTheme: const AppBarTheme(backgroundColor: sosBg, foregroundColor: sosInk, elevation: 0, scrolledUnderElevation: 0),
    );

Color levelColor(String level) => const {
      'emergency': Color(0xFFC81E1E),
      'warning': Color(0xFFB45309),
      'info': Color(0xFF1D4ED8),
      'drill': Color(0xFF4B5563),
    }[level] ??
    const Color(0xFFC81E1E);

void toast(BuildContext context, String msg) {
  final m = ScaffoldMessenger.maybeOf(context);
  if (m == null) return;
  m.hideCurrentSnackBar();
  m.showSnackBar(SnackBar(content: Text(msg), behavior: SnackBarBehavior.floating));
}

/// Where this phone is (for the people coming to help) — null when location is off or refused.
Future<Position?> locate() async {
  try {
    if (!await Geolocator.isLocationServiceEnabled()) return null;
    var p = await Geolocator.checkPermission();
    if (p == LocationPermission.denied) p = await Geolocator.requestPermission();
    if (p == LocationPermission.denied || p == LocationPermission.deniedForever) return null;
    return await Geolocator.getCurrentPosition(
        locationSettings: const LocationSettings(accuracy: LocationAccuracy.high, timeLimit: Duration(seconds: 20)));
  } catch (_) {
    try {
      return await Geolocator.getLastKnownPosition();
    } catch (_) {
      return null;
    }
  }
}

class Panel extends StatelessWidget {
  final String? title;
  final Widget child;
  const Panel({super.key, this.title, required this.child});

  @override
  Widget build(BuildContext context) => Container(
        margin: const EdgeInsets.only(top: 14),
        padding: const EdgeInsets.all(16),
        decoration: BoxDecoration(color: sosCard, borderRadius: BorderRadius.circular(18), border: Border.all(color: sosLine)),
        child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
          if (title != null)
            Padding(
              padding: const EdgeInsets.only(bottom: 10),
              child: Text(title!, style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 16)),
            ),
          child,
        ]),
      );
}

/// The big red button: hold it for [seconds] (the box's setting) — a ring fills, the phone ticks every second.
class HoldButton extends StatefulWidget {
  final int seconds;
  final VoidCallback onFire;
  final bool enabled;
  const HoldButton({super.key, required this.seconds, required this.onFire, this.enabled = true});

  @override
  State<HoldButton> createState() => _HoldButtonState();
}

class _HoldButtonState extends State<HoldButton> with SingleTickerProviderStateMixin {
  late final AnimationController _c;
  int _tick = 0;

  @override
  void initState() {
    super.initState();
    _c = AnimationController(vsync: this, duration: Duration(seconds: widget.seconds));
    _c.addListener(() {
      final s = (_c.value * widget.seconds).floor();
      if (s != _tick && _c.status == AnimationStatus.forward) {
        _tick = s;
        HapticFeedback.selectionClick();
      }
    });
    _c.addStatusListener((s) {
      if (s == AnimationStatus.completed) {
        HapticFeedback.heavyImpact();
        _c.value = 0;
        widget.onFire();
      }
    });
  }

  @override
  void didUpdateWidget(HoldButton old) {
    super.didUpdateWidget(old);
    if (old.seconds != widget.seconds) _c.duration = Duration(seconds: widget.seconds);
  }

  @override
  void dispose() {
    _c.dispose();
    super.dispose();
  }

  void _down() {
    if (!widget.enabled) return;
    _tick = 0;
    HapticFeedback.mediumImpact();
    _c.forward(from: 0);
  }

  void _up() {
    if (_c.value > 0 && _c.value < 1) _c.animateBack(0, duration: const Duration(milliseconds: 250));
  }

  @override
  Widget build(BuildContext context) {
    const size = 236.0;
    return Semantics(
      button: true,
      label: 'SOS: hold for help',
      child: Listener(
        onPointerDown: (_) => _down(),
        onPointerUp: (_) => _up(),
        onPointerCancel: (_) => _up(),
        child: AnimatedBuilder(
          animation: _c,
          builder: (context, _) {
            final v = _c.value;
            final left = (widget.seconds * (1 - v)).ceil();
            return SizedBox(
              width: size,
              height: size,
              child: CustomPaint(
                painter: _Ring(v),
                child: Center(
                  child: Container(
                    width: size - 36,
                    height: size - 36,
                    decoration: BoxDecoration(
                      shape: BoxShape.circle,
                      gradient: RadialGradient(
                        center: const Alignment(-0.3, -0.4),
                        colors: widget.enabled
                            ? const [Color(0xFFFF6B5E), sosRed, sosRedDark]
                            : const [Color(0xFF6B4B4B), Color(0xFF4B3535), Color(0xFF2E2020)],
                        stops: const [0, 0.55, 1],
                      ),
                      boxShadow: [
                        BoxShadow(
                            color: sosRed.withValues(alpha: widget.enabled ? 0.35 + v * 0.45 : 0.1),
                            blurRadius: 30 + v * 30,
                            spreadRadius: 2 + v * 12),
                      ],
                    ),
                    child: Column(mainAxisSize: MainAxisSize.min, children: [
                      const Text('SOS',
                          style: TextStyle(fontSize: 56, fontWeight: FontWeight.w900, letterSpacing: 4, color: Colors.white)),
                      Text(v > 0 ? 'Keep holding… $left' : 'Hold for help',
                          style: const TextStyle(color: Colors.white, fontWeight: FontWeight.w600)),
                    ]),
                  ),
                ),
              ),
            );
          },
        ),
      ),
    );
  }
}

class _Ring extends CustomPainter {
  final double v;
  _Ring(this.v);

  @override
  void paint(Canvas canvas, Size size) {
    final c = size.center(Offset.zero);
    final r = size.width / 2 - 6;
    canvas.drawCircle(
        c,
        r,
        Paint()
          ..style = PaintingStyle.stroke
          ..strokeWidth = 8
          ..color = sosLine);
    if (v > 0) {
      canvas.drawArc(
          Rect.fromCircle(center: c, radius: r),
          -math.pi / 2,
          2 * math.pi * v,
          false,
          Paint()
            ..style = PaintingStyle.stroke
            ..strokeWidth = 8
            ..strokeCap = StrokeCap.round
            ..color = Colors.white);
    }
  }

  @override
  bool shouldRepaint(_Ring old) => old.v != v;
}

/// Hold to record, release to send (slide off the button to cancel). [onDone] sends it; its errors show here.
class RecordButton extends StatefulWidget {
  final int maxSeconds;
  final Future<void> Function(File file, int seconds) onDone;
  final String label;
  const RecordButton({super.key, required this.maxSeconds, required this.onDone, this.label = 'Hold to talk to everyone'});

  @override
  State<RecordButton> createState() => _RecordButtonState();
}

class _RecordButtonState extends State<RecordButton> {
  final _rec = AudioRecorder();
  bool _down = false, _on = false, _sending = false;
  DateTime? _start;
  Timer? _t;

  int get _secs {
    final s = _start;
    return s == null ? 0 : DateTime.now().difference(s).inSeconds;
  }

  Future<void> _begin() async {
    if (_on || _sending) return;
    if (!await _rec.hasPermission()) {
      if (mounted) toast(context, 'Allow the microphone to send voice notes.');
      return;
    }
    final dir = await getTemporaryDirectory();
    final path = '${dir.path}/sos-${DateTime.now().millisecondsSinceEpoch}.m4a';
    await _rec.start(const RecordConfig(encoder: AudioEncoder.aacLc, bitRate: 32000, sampleRate: 16000, numChannels: 1),
        path: path);
    if (!mounted) return;
    setState(() {
      _on = true;
      _start = DateTime.now();
    });
    HapticFeedback.mediumImpact();
    _t = Timer.periodic(const Duration(milliseconds: 250), (_) {
      if (!mounted) return;
      setState(() {});
      if (_secs >= widget.maxSeconds) _end();
    });
    if (!_down) await _end(cancel: true); // let go before the microphone was ready
  }

  Future<void> _end({bool cancel = false}) async {
    if (!_on) return;
    _t?.cancel();
    final secs = _secs;
    final path = await _rec.stop();
    if (!mounted) return;
    setState(() => _on = false);
    if (cancel || path == null) return;
    if (secs < 1) {
      toast(context, 'Hold the button while you speak.');
      return;
    }
    setState(() => _sending = true);
    try {
      await widget.onDone(File(path), secs);
    } catch (e) {
      if (mounted) toast(context, e.toString());
    } finally {
      if (mounted) setState(() => _sending = false);
      try {
        File(path).deleteSync();
      } catch (_) {
        // already gone
      }
    }
  }

  @override
  void dispose() {
    _t?.cancel();
    _rec.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final text = _sending
        ? 'Sending…'
        : _on
            ? '● ${mmss(_secs)} — release to send'
            : widget.label;
    return Listener(
      onPointerDown: (_) {
        _down = true;
        _begin();
      },
      onPointerUp: (_) {
        _down = false;
        _end();
      },
      onPointerCancel: (_) {
        _down = false;
        _end(cancel: true);
      },
      child: AnimatedContainer(
        duration: const Duration(milliseconds: 150),
        padding: const EdgeInsets.symmetric(vertical: 16, horizontal: 18),
        decoration: BoxDecoration(
          color: _on ? sosRed : sosCard,
          borderRadius: BorderRadius.circular(16),
          border: Border.all(color: _on ? sosRed : sosLine, width: 1.5),
        ),
        child: Row(mainAxisAlignment: MainAxisAlignment.center, children: [
          Icon(_on ? Icons.mic : Icons.mic_none, color: Colors.white),
          const SizedBox(width: 10),
          Flexible(child: Text(text, style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 15))),
        ]),
      ),
    );
  }
}

String _numIcon(String name) {
  final n = name.toLowerCase();
  if (RegExp(r'police|polis|gendarm').hasMatch(n)) return '🚓';
  if (RegExp(r'ambul|medic|hospital|doctor|clinic|nurse').hasMatch(n)) return '🚑';
  if (RegExp(r'fire|pompier').hasMatch(n)) return '🚒';
  return '☎';
}

/// The numbers to call: a tap opens the dialler — a phone call needs no Wi-Fi.
class NumberChips extends StatelessWidget {
  final List<Contact> numbers;
  const NumberChips({super.key, required this.numbers});

  @override
  Widget build(BuildContext context) => Wrap(spacing: 8, runSpacing: 8, children: [
        for (final c in numbers)
          Material(
            color: sosBg,
            shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(999), side: const BorderSide(color: sosLine)),
            child: InkWell(
              customBorder: const StadiumBorder(),
              onTap: () => SosGuard.dial(c.number),
              child: Padding(
                padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
                child: Row(mainAxisSize: MainAxisSize.min, children: [
                  Text(_numIcon(c.name)),
                  const SizedBox(width: 6),
                  Text(c.number, style: const TextStyle(color: Color(0xFFFF6B5E), fontWeight: FontWeight.w800, fontSize: 17)),
                  const SizedBox(width: 6),
                  Text(c.name, style: const TextStyle(color: sosDim)),
                ]),
              ),
            ),
          ),
      ]);
}

/// The open alerts (and the last few that ended): a tap opens one.
class AlertList extends StatelessWidget {
  final List<Alert> alerts;
  final DateTime? now;
  final void Function(Alert a) onOpen;
  const AlertList({super.key, required this.alerts, required this.now, required this.onOpen});

  @override
  Widget build(BuildContext context) {
    final open = alerts.where((a) => a.open).toList();
    final done = alerts.where((a) => !a.open).take(3).toList();
    final rows = [...open, ...done];
    if (rows.isEmpty) return const SizedBox.shrink();
    return Column(children: [
      for (final a in rows)
        Padding(
          padding: const EdgeInsets.only(top: 10),
          child: Material(
            color: a.open ? levelColor(a.level) : sosCard,
            borderRadius: BorderRadius.circular(16),
            child: InkWell(
              borderRadius: BorderRadius.circular(16),
              onTap: () => onOpen(a),
              child: Padding(
                padding: const EdgeInsets.all(14),
                child: Row(children: [
                  Text(a.open ? a.icon : '✅', style: const TextStyle(fontSize: 28)),
                  const SizedBox(width: 12),
                  Expanded(
                    child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                      Text((a.mine ? 'Your alert: ' : '') + a.title,
                          style: const TextStyle(fontWeight: FontWeight.w800, fontSize: 16, color: Colors.white)),
                      Text(
                        [
                          a.where,
                          ago(a.at, now),
                          if (a.status == 'handled') 'help is there',
                          if (!a.open) (a.status == 'false' ? 'false alarm' : 'over'),
                          if (a.counts.coming > 0) '${a.counts.coming} coming',
                        ].where((s) => s.isNotEmpty).join(' · '),
                        style: TextStyle(color: Colors.white.withValues(alpha: .85), fontSize: 13),
                      ),
                    ]),
                  ),
                  const Icon(Icons.chevron_right, color: Colors.white70),
                ]),
              ),
            ),
          ),
        ),
    ]);
  }
}

/// The voice notes of the last 24 hours, with a play button each.
class VoiceList extends StatelessWidget {
  final List<VoiceMsg> notes;
  final DateTime? now;
  final String? playing;
  final void Function(VoiceMsg v) onPlay;
  const VoiceList({super.key, required this.notes, required this.now, required this.playing, required this.onPlay});

  @override
  Widget build(BuildContext context) {
    if (notes.isEmpty) return const Text('None in the last 24 hours.', style: TextStyle(color: sosDim));
    return Column(children: [
      for (final v in notes)
        ListTile(
          contentPadding: EdgeInsets.zero,
          leading: IconButton.filled(
            style: IconButton.styleFrom(backgroundColor: playing == v.id ? sosRed : sosLine),
            icon: Icon(playing == v.id ? Icons.stop : Icons.play_arrow),
            onPressed: () => onPlay(v),
          ),
          title: Text(v.mine ? 'You' : (v.from.isEmpty ? 'A neighbour' : v.from)),
          subtitle: Text([mmss(v.seconds), ago(v.at, now), if (v.alert.isNotEmpty) 'about an alert'].join(' · '),
              style: const TextStyle(color: sosDim)),
        ),
    ]);
  }
}
