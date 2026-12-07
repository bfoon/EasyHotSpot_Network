import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../api.dart';
import '../brand.dart';
import 'box.dart' show bytes, rate, toast;

/// Everything about one connected customer, and what you can do to them.
/// The list behind it reloads when the sheet closes.
Future<void> showClientSheet(BuildContext context, Api api, String id, {required bool canChange}) =>
    showModalBottomSheet<bool>(
      context: context,
      isScrollControlled: true,
      showDragHandle: true,
      builder: (_) => _ClientSheet(api: api, id: id, canChange: canChange),
    );

class _ClientSheet extends StatefulWidget {
  final Api api;
  final String id;
  final bool canChange;
  const _ClientSheet({required this.api, required this.id, required this.canChange});
  @override
  State<_ClientSheet> createState() => _ClientSheetState();
}

class _ClientSheetState extends State<_ClientSheet> {
  Map<String, dynamic>? c;
  String error = '';
  bool busy = false;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    try {
      final d = await widget.api.get('clients/${widget.id}');
      if (mounted) setState(() => c = d);
    } catch (e) {
      if (mounted) setState(() => error = '$e');
    }
  }

  Future<void> _do(String action, [Map<String, dynamic>? body, bool close = false]) async {
    setState(() => busy = true);
    try {
      final r = await widget.api.post('clients/${widget.id}/$action', body);
      HapticFeedback.mediumImpact();
      if (!mounted) return;
      toast(context, (r['message'] ?? 'Done').toString());
      if (close) {
        Navigator.pop(context, true);
        return;
      }
      await _load();
    } catch (e) {
      if (mounted) toast(context, '$e');
    }
    if (mounted) setState(() => busy = false);
  }

  Future<bool> _sure(String title, String body, String yes) async =>
      await showDialog<bool>(
        context: context,
        builder: (d) => AlertDialog(title: Text(title), content: Text(body), actions: [
          TextButton(onPressed: () => Navigator.pop(d, false), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(d, true), child: Text(yes)),
        ]),
      ) ==
      true;

  Future<void> _customTime() async {
    final ctl = TextEditingController(text: '120');
    final m = await showDialog<int>(
      context: context,
      builder: (d) => AlertDialog(
        title: const Text('Add minutes'),
        content: TextField(
          controller: ctl,
          autofocus: true,
          keyboardType: TextInputType.number,
          decoration: const InputDecoration(suffixText: 'minutes'),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(d), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(d, int.tryParse(ctl.text.trim())), child: const Text('Add')),
        ],
      ),
    );
    if (m != null && m > 0) _do('addtime', {'minutes': m});
  }

  @override
  Widget build(BuildContext context) {
    final cs = Theme.of(context).colorScheme;
    return SafeArea(
      child: AnimatedSize(
        duration: const Duration(milliseconds: 250),
        child: SingleChildScrollView(
          padding: EdgeInsets.fromLTRB(20, 0, 20, 16 + MediaQuery.of(context).viewInsets.bottom),
          child: c == null
              ? Padding(
                  padding: const EdgeInsets.all(40),
                  child: Center(child: error.isEmpty ? const CircularProgressIndicator() : Text(error)),
                )
              : _body(cs),
        ),
      ),
    );
  }

  Widget _body(ColorScheme cs) {
    final d = c!;
    final online = d['status'] == 'active';
    final speed = d['speed'] as Map;
    final vip = d['rule'] == 'bypass';
    final left = d['left'] as int?;
    return Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.stretch, children: [
      Row(children: [
        CircleAvatar(
          radius: 24,
          backgroundColor: online ? Brand.green : cs.surfaceContainerHighest,
          child: Icon(Icons.smartphone, color: online ? Colors.white : cs.onSurfaceVariant),
        ),
        const SizedBox(width: 14),
        Expanded(
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text('${d['label'] ?? d['ip']}', style: Theme.of(context).textTheme.titleLarge?.copyWith(fontWeight: FontWeight.w700)),
            Text([d['vendor'], d['hostname']].where((x) => x != null && '$x'.isNotEmpty).join(' · '),
                style: Theme.of(context).textTheme.bodySmall),
          ]),
        ),
        if (vip) const Chip(label: Text('VIP'), avatar: Icon(Icons.star, size: 16, color: Brand.amber)),
        if (!online) const Chip(label: Text('Offline')),
      ]),
      const SizedBox(height: 14),
      // time left, as a big friendly number
      Container(
        padding: const EdgeInsets.all(14),
        decoration: BoxDecoration(color: cs.primaryContainer, borderRadius: BorderRadius.circular(16)),
        child: Row(children: [
          Icon(Icons.hourglass_bottom, color: cs.onPrimaryContainer),
          const SizedBox(width: 10),
          Expanded(
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text('${d['left_text']} left', style: TextStyle(fontSize: 20, fontWeight: FontWeight.w800, color: cs.onPrimaryContainer)),
              Text('${d['plan']}${d['voucher'] != '' ? ' · code ${d['voucher']}' : ''}${d['member'] != '' ? ' · ${d['member']}' : ''}',
                  style: TextStyle(color: cs.onPrimaryContainer)),
            ]),
          ),
          if (left != null && left < 600) const Icon(Icons.warning_amber, color: Colors.orange),
        ]),
      ),
      const SizedBox(height: 10),
      Wrap(spacing: 8, runSpacing: 8, children: [
        _Fact(Icons.lan_outlined, '${d['ip']}'),
        _Fact(Icons.qr_code_2, '${d['mac']}'),
        _Fact(Icons.south, '${bytes((d['bytes_down'] ?? 0) as int)} down'),
        _Fact(Icons.north, '${bytes((d['bytes_up'] ?? 0) as int)} up'),
        _Fact(Icons.speed, '↓${rate(d['down'])} ↑${rate(d['up'])} now'),
        if ((speed['down_kbps'] ?? 0) != 0)
          _Fact(Icons.tune, 'limited to ${(speed['down_kbps'] as int) / 1024} Mbit/s${speed['throttled'] == true ? ' (data cap)' : ''}'),
      ]),
      if (widget.canChange && online) ...[
        const SizedBox(height: 16),
        Text('Give more time', style: Theme.of(context).textTheme.labelLarge),
        const SizedBox(height: 6),
        Wrap(spacing: 8, children: [
          for (final m in const [(30, '+30 min'), (60, '+1 hour'), (1440, '+1 day')])
            ActionChip(
              avatar: const Icon(Icons.more_time, size: 18),
              label: Text(m.$2),
              onPressed: busy || d['voucher'] == '' ? null : () => _do('addtime', {'minutes': m.$1}),
            ),
          ActionChip(label: const Text('Other…'), onPressed: busy || d['voucher'] == '' ? null : _customTime),
        ]),
        const SizedBox(height: 12),
        Text('Speed', style: Theme.of(context).textTheme.labelLarge),
        const SizedBox(height: 6),
        Wrap(spacing: 8, children: [
          for (final s in const [(0, 'Plan speed'), (1024, '1 Mbit/s'), (2048, '2'), (5120, '5'), (10240, '10')])
            ChoiceChip(
              label: Text(s.$2),
              selected: (speed['down_kbps'] ?? 0) == s.$1,
              onSelected: busy ? null : (_) => _do('speed', {'down_kbps': s.$1, 'up_kbps': s.$1 == 0 ? 0 : s.$1 ~/ 2}),
            ),
        ]),
        const SizedBox(height: 16),
        Row(children: [
          Expanded(
            child: OutlinedButton.icon(
              icon: const Icon(Icons.logout),
              label: const Text('Disconnect'),
              onPressed: busy ? null : () => _do('kick', null, true),
            ),
          ),
          const SizedBox(width: 8),
          Expanded(
            child: OutlinedButton.icon(
              icon: Icon(vip ? Icons.star : Icons.star_outline, color: Brand.amber),
              label: const Text('Free access'),
              onPressed: busy || vip
                  ? null
                  : () async {
                      if (await _sure('Free access for this device?',
                          'It can use the internet without a voucher, always (until you remove it under Devices).', 'Give free access')) {
                        _do('vip');
                      }
                    },
            ),
          ),
        ]),
        const SizedBox(height: 8),
        FilledButton.icon(
          style: FilledButton.styleFrom(backgroundColor: cs.error, foregroundColor: cs.onError),
          icon: const Icon(Icons.block),
          label: const Text('Block this device'),
          onPressed: busy
              ? null
              : () async {
                  if (await _sure('Block this device?',
                      'It is disconnected now and can\'t use the Wi-Fi again, even with a new code. Undo it under Devices.', 'Block')) {
                    _do('block', null, true);
                  }
                },
        ),
      ],
    ]);
  }
}

class _Fact extends StatelessWidget {
  final IconData icon;
  final String text;
  const _Fact(this.icon, this.text);
  @override
  Widget build(BuildContext context) {
    final cs = Theme.of(context).colorScheme;
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
      decoration: BoxDecoration(color: cs.surfaceContainerHigh, borderRadius: BorderRadius.circular(10)),
      child: Row(mainAxisSize: MainAxisSize.min, children: [
        Icon(icon, size: 15, color: cs.onSurfaceVariant),
        const SizedBox(width: 5),
        Text(text, style: const TextStyle(fontSize: 12.5)),
      ]),
    );
  }
}
