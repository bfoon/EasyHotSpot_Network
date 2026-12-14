import 'dart:async';

import 'package:flutter/material.dart';

import '../phone.dart';
import 'common.dart';

/// Full-screen call: ringing (answer / decline), calling, talking (timer, mute, speaker, keypad), ended.
class CallScreen extends StatefulWidget {
  final TalkPhone phone;
  final String number, name;

  /// After a call nobody answered: offer a voice note to [number].
  final void Function(String number, String name)? onUnanswered;
  const CallScreen({super.key, required this.phone, required this.number, this.name = '', this.onUnanswered});

  @override
  State<CallScreen> createState() => _CallScreenState();
}

class _CallScreenState extends State<CallScreen> {
  Timer? _tick;
  bool _keys = false;
  bool _closing = false;

  @override
  void initState() {
    super.initState();
    widget.phone.addListener(_changed);
    _tick = Timer.periodic(const Duration(milliseconds: 500), (_) => mounted ? setState(() {}) : null);
  }

  @override
  void dispose() {
    widget.phone.removeListener(_changed);
    _tick?.cancel();
    super.dispose();
  }

  void _changed() {
    if (!mounted) return;
    setState(() {});
    if (!widget.phone.busy && !_closing) {
      _closing = true;
      final talked = widget.phone.connectedAt != null;
      Future.delayed(const Duration(milliseconds: 1200), () {
        if (!mounted) return;
        Navigator.of(context).maybePop();
        if (!talked && !widget.phone.incoming) widget.onUnanswered?.call(widget.number, widget.name);
      });
    }
  }

  String get _state {
    final p = widget.phone;
    if (!p.busy) {
      return switch (p.lastEnd) {
        'Busy' => 'Busy',
        'Rejected' => 'Declined',
        'Unavailable' => 'Not reachable right now',
        'Not Found' || 'Address Incomplete' => 'No such number',
        'Canceled' => 'Missed',
        'No Answer' => 'No answer',
        _ => 'Call ended',
      };
    }
    if (p.connectedAt != null) return mmss(DateTime.now().difference(p.connectedAt!).inSeconds);
    if (p.incoming) return 'Incoming call';
    return p.callState == null ? 'Calling…' : 'Ringing…';
  }

  @override
  Widget build(BuildContext context) {
    final p = widget.phone;
    final name = widget.name.isNotEmpty ? widget.name : (p.remoteName.isNotEmpty ? p.remoteName : '');
    final number = widget.number.isNotEmpty ? widget.number : p.remoteNumber;
    final ringing = p.busy && p.incoming && p.connectedAt == null;
    return Scaffold(
      backgroundColor: talkDark,
      body: SafeArea(
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 24, vertical: 32),
          child: Column(children: [
            const SizedBox(height: 24),
            TalkAvatar(name: name, number: number, size: 112),
            const SizedBox(height: 16),
            Text(name.isNotEmpty ? name : pretty(number),
                style: const TextStyle(color: Colors.white, fontSize: 26, fontWeight: FontWeight.w600)),
            if (name.isNotEmpty) Text(pretty(number), style: const TextStyle(color: Color(0xFFBFE6D1))),
            const SizedBox(height: 8),
            Text(_state, style: const TextStyle(color: Color(0xFFD6F0E2), fontSize: 16)),
            const Spacer(),
            if (_keys)
              Wrap(
                alignment: WrapAlignment.center,
                spacing: 12,
                runSpacing: 12,
                children: [
                  for (final k in '123456789*0#'.split(''))
                    SizedBox(
                      width: 64,
                      height: 64,
                      child: TextButton(
                        style: TextButton.styleFrom(
                            backgroundColor: Colors.white12, shape: const CircleBorder(), foregroundColor: Colors.white),
                        onPressed: () => p.dtmf(k),
                        child: Text(k, style: const TextStyle(fontSize: 24)),
                      ),
                    ),
                ],
              ),
            const SizedBox(height: 24),
            Row(mainAxisAlignment: MainAxisAlignment.spaceEvenly, children: [
              if (!ringing) ...[
                _round(p.muted ? Icons.mic_off : Icons.mic, 'Mute', p.toggleMute, on: p.muted),
                _round(p.speaker ? Icons.volume_up : Icons.volume_down, 'Speaker', p.toggleSpeaker, on: p.speaker),
                _round(Icons.dialpad, 'Keypad', () => setState(() => _keys = !_keys), on: _keys),
              ],
              _round(Icons.call_end, ringing ? 'Decline' : 'Hang up', p.hangUp, color: const Color(0xFFD93A4A)),
              if (ringing) _round(Icons.call, 'Answer', p.answer, color: talkGreen2),
            ]),
          ]),
        ),
      ),
    );
  }

  Widget _round(IconData icon, String label, VoidCallback onTap, {Color? color, bool on = false}) => Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          SizedBox(
            width: 64,
            height: 64,
            child: IconButton.filled(
              style: IconButton.styleFrom(
                  backgroundColor: color ?? (on ? Colors.white : Colors.white24),
                  foregroundColor: color != null ? Colors.white : (on ? talkDark : Colors.white)),
              onPressed: onTap,
              icon: Icon(icon, size: 28),
              tooltip: label,
            ),
          ),
          const SizedBox(height: 6),
          Text(label, style: const TextStyle(color: Colors.white70, fontSize: 12)),
        ],
      );
}
