import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:intl/intl.dart';

import '../api.dart';
import '../brand.dart';
import '../widgets/charts.dart';
import 'box.dart' show Loader, bytes, money, rate, toast;
import 'client_sheet.dart';

// ───────────────────────────── Home: live traffic (polls every 4 s while visible)
class LiveCard extends StatefulWidget {
  final Api api;
  final bool canChange;
  const LiveCard({super.key, required this.api, required this.canChange});
  @override
  State<LiveCard> createState() => _LiveCardState();
}

class _LiveCardState extends State<LiveCard> {
  final down = <double>[], up = <double>[];
  List<Map> top = [];
  Timer? _t;
  bool failed = false;

  @override
  void initState() {
    super.initState();
    _tick();
    _t = Timer.periodic(const Duration(seconds: 4), (_) => _tick());
  }

  @override
  void dispose() {
    _t?.cancel();
    super.dispose();
  }

  Future<void> _tick() async {
    try {
      final d = await widget.api.get('live');
      final wans = (d['wans'] as List).cast<Map>();
      double rx = 0, tx = 0;
      for (final w in wans) {
        rx += ((w['rx'] ?? 0) as num).toDouble();
        tx += ((w['tx'] ?? 0) as num).toDouble();
      }
      if (!mounted) return;
      setState(() {
        failed = false;
        down.add(rx);
        up.add(tx);
        if (down.length > 40) down.removeAt(0);
        if (up.length > 40) up.removeAt(0);
        top = (d['top'] as List).cast<Map>();
      });
    } catch (_) {
      if (mounted) setState(() => failed = true);
    }
  }

  @override
  Widget build(BuildContext context) {
    final tt = Theme.of(context).textTheme;
    return Card(
      child: Padding(
        padding: const EdgeInsets.fromLTRB(14, 12, 14, 8),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Row(children: [
            Pulse(color: failed ? Colors.red : Colors.green, size: 8),
            const SizedBox(width: 6),
            Text('Live internet traffic', style: tt.titleSmall?.copyWith(fontWeight: FontWeight.w700)),
            const Spacer(),
            Text('↓ ${rate(down.isEmpty ? 0 : down.last)}', style: const TextStyle(fontWeight: FontWeight.w700, color: Brand.green)),
            const SizedBox(width: 10),
            Text('↑ ${rate(up.isEmpty ? 0 : up.last)}', style: const TextStyle(fontWeight: FontWeight.w700, color: Color(0xFF257DE0))),
          ]),
          const SizedBox(height: 8),
          Stack(children: [
            Sparkline(values: down, height: 76),
            Sparkline(values: up, height: 76, color: const Color(0xFF257DE0)),
          ]),
          if (top.isNotEmpty) ...[
            const SizedBox(height: 6),
            Text('Using the most now', style: tt.labelMedium),
            for (final c in top.take(4))
              InkWell(
                borderRadius: BorderRadius.circular(8),
                onTap: c['id'] == null ? null : () => showClientSheet(context, widget.api, '${c['id']}', canChange: widget.canChange),
                child: Padding(
                  padding: const EdgeInsets.symmetric(vertical: 5),
                  child: Row(children: [
                    const Icon(Icons.smartphone, size: 16),
                    const SizedBox(width: 6),
                    Expanded(child: Text('${c['label'] ?? c['ip']}', overflow: TextOverflow.ellipsis)),
                    Text('↓ ${rate(c['down'])}', style: tt.bodySmall),
                  ]),
                ),
              ),
          ],
        ]),
      ),
    );
  }
}

/// CPU / memory / disk as rings.
class HealthRings extends StatelessWidget {
  final Map sys;
  const HealthRings({super.key, required this.sys});
  @override
  Widget build(BuildContext context) => Card(
        child: Padding(
          padding: const EdgeInsets.symmetric(vertical: 14, horizontal: 8),
          child: Row(mainAxisAlignment: MainAxisAlignment.spaceEvenly, children: [
            Ring(percent: ((sys['cpu'] ?? 0) as num).toDouble(), label: 'CPU'),
            Ring(percent: ((sys['mem'] ?? 0) as num).toDouble(), label: 'Memory'),
            Ring(percent: ((sys['disk'] ?? 0) as num).toDouble(), label: 'Disk'),
          ]),
        ),
      );
}

// ───────────────────────────── Reports
class ReportsScreen extends StatefulWidget {
  final Api api;
  final String currency;
  const ReportsScreen({super.key, required this.api, required this.currency});
  @override
  State<ReportsScreen> createState() => _ReportsScreenState();
}

class _ReportsScreenState extends State<ReportsScreen> {
  int days = 30;

  @override
  Widget build(BuildContext context) => Scaffold(
        appBar: AppBar(title: const Text('Sales report')),
        body: Column(children: [
          Padding(
            padding: const EdgeInsets.fromLTRB(12, 8, 12, 0),
            child: SegmentedButton<int>(
              segments: const [
                ButtonSegment(value: 7, label: Text('7 days')),
                ButtonSegment(value: 30, label: Text('30 days')),
                ButtonSegment(value: 90, label: Text('90 days')),
              ],
              selected: {days},
              onSelectionChanged: (s) => setState(() => days = s.first),
            ),
          ),
          Expanded(
            child: Loader(
              key: ValueKey(days),
              load: () => widget.api.get('sales?days=$days'),
              builder: (c, d, _) {
                final rows = (d['days'] as List).cast<Map>();
                final amounts = [for (final r in rows) ((r['amount'] ?? 0) as num).toDouble()];
                final total = amounts.fold<double>(0, (a, b) => a + b);
                final count = rows.fold<int>(0, (a, r) => a + ((r['count'] ?? 0) as int));
                final best = rows.isEmpty ? null : rows.reduce((a, b) => (a['amount'] as num) >= (b['amount'] as num) ? a : b);
                final plans = (d['plans'] as List).cast<Map>();
                final planTop = plans.isEmpty ? 1.0 : plans.map((p) => (p['amount'] as num).toDouble()).reduce((a, b) => a > b ? a : b);
                return ListView(padding: const EdgeInsets.all(12), children: [
                  Row(children: [
                    Expanded(child: _Stat('Total', money(total, widget.currency))),
                    Expanded(child: _Stat('Vouchers', '$count')),
                    Expanded(child: _Stat('Per day', money(total / (rows.isEmpty ? 1 : rows.length), widget.currency))),
                  ]),
                  Card(
                    child: Padding(
                      padding: const EdgeInsets.all(14),
                      child: Bars(
                        values: amounts,
                        labels: [for (final r in rows) DateFormat(days > 7 ? 'd/M' : 'EEE').format(DateTime.parse('${r['date']}'))],
                        format: (v) => money(v, widget.currency),
                      ),
                    ),
                  ),
                  if (best != null && (best['amount'] as num) > 0)
                    Card(
                      child: ListTile(
                        leading: const Icon(Icons.emoji_events_outlined, color: Brand.amber),
                        title: Text('Best day: ${DateFormat('EEEE d MMMM').format(DateTime.parse('${best['date']}'))}'),
                        subtitle: Text('${money(best['amount'], widget.currency)} · ${best['count']} vouchers'),
                      ),
                    ),
                  if (plans.isNotEmpty)
                    Card(
                      child: Padding(
                        padding: const EdgeInsets.all(14),
                        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                          const Text('By plan', style: TextStyle(fontWeight: FontWeight.w700)),
                          const SizedBox(height: 8),
                          for (final p in plans)
                            Padding(
                              padding: const EdgeInsets.symmetric(vertical: 5),
                              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                                Row(children: [
                                  Expanded(child: Text('${p['plan']}')),
                                  Text('${money(p['amount'], widget.currency)} · ${p['count']}'),
                                ]),
                                const SizedBox(height: 4),
                                ClipRRect(
                                  borderRadius: BorderRadius.circular(6),
                                  child: LinearProgressIndicator(
                                      minHeight: 8, value: (p['amount'] as num).toDouble() / planTop, color: Brand.green),
                                ),
                              ]),
                            ),
                        ]),
                      ),
                    ),
                ]);
              },
            ),
          ),
        ]),
      );
}

class _Stat extends StatelessWidget {
  final String label, value;
  const _Stat(this.label, this.value);
  @override
  Widget build(BuildContext context) => Card(
        child: Padding(
          padding: const EdgeInsets.all(12),
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text(label.toUpperCase(), style: Theme.of(context).textTheme.labelSmall),
            const SizedBox(height: 4),
            FittedBox(child: Text(value, style: const TextStyle(fontSize: 18, fontWeight: FontWeight.w800))),
          ]),
        ),
      );
}

// ───────────────────────────── Plans & prices
class PlansScreen extends StatelessWidget {
  final Api api;
  final String currency;
  final bool canChange;
  const PlansScreen({super.key, required this.api, required this.currency, required this.canChange});

  String _what(Map p) {
    final t = p['type'];
    final m = (p['minutes'] ?? 0) as int;
    final dur = m >= 1440 && m % 1440 == 0 ? '${m ~/ 1440} day${m == 1440 ? '' : 's'}' : (m >= 60 && m % 60 == 0 ? '${m ~/ 60} h' : '$m min');
    final data = (p['data_mb'] ?? 0) as int;
    if (t == 'data') return '${data >= 1024 ? '${(data / 1024).toStringAsFixed(data % 1024 == 0 ? 0 : 1)} GB' : '$data MB'} · ${p['validity_days']} days';
    return '$dur ${t == 'uptime' ? 'online' : 'from first login'}${data > 0 ? ' · $data MB cap' : ''}';
  }

  Future<void> _price(BuildContext c, Map p, VoidCallback reload) async {
    final ctl = TextEditingController(text: (p['price'] as num).toStringAsFixed(2));
    final v = await showDialog<String>(
      context: c,
      builder: (d) => AlertDialog(
        title: Text('Price of ${p['name']}'),
        content: TextField(
          controller: ctl,
          autofocus: true,
          keyboardType: const TextInputType.numberWithOptions(decimal: true),
          decoration: InputDecoration(suffixText: currency),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(d), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(d, ctl.text.trim()), child: const Text('Save')),
        ],
      ),
    );
    if (v == null || v.isEmpty) return;
    try {
      await api.post('plans/${p['id']}', {'price': v.replaceAll(',', '.')});
      if (c.mounted) toast(c, 'New price saved — the portal shows it now');
      reload();
    } catch (e) {
      if (c.mounted) toast(c, '$e');
    }
  }

  @override
  Widget build(BuildContext context) => Scaffold(
        appBar: AppBar(title: const Text('Plans & prices')),
        body: Loader(
          load: () => api.get('plans/all'),
          builder: (c, d, reload) => ListView(padding: const EdgeInsets.all(10), children: [
            for (final p in (d['plans'] as List).cast<Map>())
              Card(
                child: ListTile(
                  contentPadding: const EdgeInsets.fromLTRB(16, 6, 8, 6),
                  title: Text('${p['name']}',
                      style: TextStyle(fontWeight: FontWeight.w700, color: p['active'] == true ? null : Theme.of(c).disabledColor)),
                  subtitle: Text('${_what(p)} · ${p['sold']} sold'),
                  trailing: Row(mainAxisSize: MainAxisSize.min, children: [
                    TextButton(
                      onPressed: canChange ? () => _price(c, p, reload) : null,
                      child: Text(money(p['price'], currency), style: const TextStyle(fontWeight: FontWeight.w800)),
                    ),
                    Switch(
                      value: p['active'] == true,
                      onChanged: canChange
                          ? (v) async {
                              try {
                                await api.post('plans/${p['id']}', {'active': v});
                                reload();
                              } catch (e) {
                                if (c.mounted) toast(c, '$e');
                              }
                            }
                          : null,
                    ),
                  ]),
                ),
              ),
            Padding(
              padding: const EdgeInsets.all(12),
              child: Text('Switched-off plans disappear from the portal and from Sell. New plans are made on the box (Hotspot → Plans).',
                  style: Theme.of(c).textTheme.bodySmall),
            ),
          ]),
        ),
      );
}

// ───────────────────────────── Devices: blocked and free access (VIP)
class DevicesScreen extends StatefulWidget {
  final Api api;
  final bool canChange;
  const DevicesScreen({super.key, required this.api, required this.canChange});
  @override
  State<DevicesScreen> createState() => _DevicesScreenState();
}

class _DevicesScreenState extends State<DevicesScreen> {
  int gen = 0;
  void _reload() => setState(() => gen++);

  Future<void> _add() async {
    final mac = TextEditingController(), note = TextEditingController();
    var action = 'block';
    final ok = await showDialog<bool>(
      context: context,
      builder: (d) => StatefulBuilder(
        builder: (d, set) => AlertDialog(
          title: const Text('Add a device'),
          content: Column(mainAxisSize: MainAxisSize.min, children: [
            SegmentedButton<String>(
              segments: const [
                ButtonSegment(value: 'block', label: Text('Block'), icon: Icon(Icons.block)),
                ButtonSegment(value: 'bypass', label: Text('Free access'), icon: Icon(Icons.star_outline)),
              ],
              selected: {action},
              onSelectionChanged: (s) => set(() => action = s.first),
            ),
            const SizedBox(height: 12),
            TextField(controller: mac, decoration: const InputDecoration(labelText: 'MAC address', hintText: 'aa:bb:cc:dd:ee:ff')),
            const SizedBox(height: 8),
            TextField(controller: note, decoration: const InputDecoration(labelText: 'Note (optional)')),
          ]),
          actions: [
            TextButton(onPressed: () => Navigator.pop(d, false), child: const Text('Cancel')),
            FilledButton(onPressed: () => Navigator.pop(d, true), child: const Text('Save')),
          ],
        ),
      ),
    );
    if (ok != true) return;
    await _send({'mac': mac.text.trim(), 'action': action, 'comment': note.text.trim()});
  }

  Future<void> _send(Map<String, dynamic> body) async {
    try {
      final r = await widget.api.post('devices', body);
      if (mounted) toast(context, r['needs_apply'] == true ? 'Saved — press Apply (More) to switch it on' : 'Saved');
      _reload();
    } catch (e) {
      if (mounted) toast(context, '$e');
    }
  }

  @override
  Widget build(BuildContext context) => Scaffold(
        appBar: AppBar(title: const Text('Devices')),
        floatingActionButton: widget.canChange
            ? FloatingActionButton.extended(onPressed: _add, icon: const Icon(Icons.add), label: const Text('Add'))
            : null,
        body: Loader(
          key: ValueKey(gen),
          load: () => widget.api.get('devices'),
          builder: (c, d, reload) {
            final rules = (d['rules'] as List).cast<Map>();
            if (rules.isEmpty) {
              return ListView(children: const [
                Padding(
                  padding: EdgeInsets.fromLTRB(32, 120, 32, 32),
                  child: Text('No blocked or free-access devices.\nTap someone under Clients to block them or give free access.',
                      textAlign: TextAlign.center),
                ),
              ]);
            }
            return ListView(padding: const EdgeInsets.fromLTRB(10, 10, 10, 90), children: [
              for (final r in rules)
                Card(
                  child: ListTile(
                    leading: CircleAvatar(
                      backgroundColor: r['action'] == 'block' ? Colors.red.shade50 : const Color(0xFFFFF4D6),
                      child: Icon(r['action'] == 'block' ? Icons.block : Icons.star,
                          color: r['action'] == 'block' ? Colors.red : Brand.amber),
                    ),
                    title: Text('${r['mac']}', style: const TextStyle(fontFamily: 'monospace')),
                    subtitle: Text([
                      r['action'] == 'block' ? 'Blocked' : 'Free access',
                      r['vendor'],
                      r['comment'],
                    ].where((x) => x != null && '$x'.isNotEmpty).join(' · ')),
                    trailing: widget.canChange
                        ? IconButton(
                            tooltip: 'Remove',
                            icon: const Icon(Icons.delete_outline),
                            onPressed: () => _send({'mac': r['mac'], 'action': 'remove'}),
                          )
                        : null,
                  ),
                ),
            ]);
          },
        ),
      );
}

// ───────────────────────────── Login page: announcement + free trial
class PortalScreen extends StatefulWidget {
  final Api api;
  final bool canChange;
  const PortalScreen({super.key, required this.api, required this.canChange});
  @override
  State<PortalScreen> createState() => _PortalScreenState();
}

class _PortalScreenState extends State<PortalScreen> {
  Map<String, dynamic>? d;
  final _ann = TextEditingController();
  bool saving = false;
  String error = '';

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    try {
      final r = await widget.api.get('portal');
      if (!mounted) return;
      setState(() {
        d = r;
        _ann.text = '${r['announcement'] ?? ''}';
      });
    } catch (e) {
      if (mounted) setState(() => error = '$e');
    }
  }

  Future<void> _save(Map<String, dynamic> body) async {
    setState(() => saving = true);
    try {
      await widget.api.post('portal', body);
      HapticFeedback.lightImpact();
      if (mounted) toast(context, 'Saved — customers see it now');
      await _load();
    } catch (e) {
      if (mounted) toast(context, '$e');
    }
    if (mounted) setState(() => saving = false);
  }

  @override
  Widget build(BuildContext context) {
    final p = d;
    return Scaffold(
      appBar: AppBar(title: const Text('Login page')),
      body: p == null
          ? Center(child: error.isEmpty ? const CircularProgressIndicator() : Text(error))
          : ListView(padding: const EdgeInsets.all(12), children: [
              // a small preview of the customer's screen
              Card(
                clipBehavior: Clip.antiAlias,
                child: Column(children: [
                  Container(
                    width: double.infinity,
                    decoration: const BoxDecoration(gradient: Brand.gradient),
                    padding: const EdgeInsets.all(16),
                    child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                      Text('${p['portal_host']}', style: const TextStyle(color: Colors.white70, fontSize: 12)),
                      const SizedBox(height: 4),
                      Text('${p['title'] ?? 'Welcome'}',
                          style: const TextStyle(color: Colors.white, fontSize: 18, fontWeight: FontWeight.w800)),
                    ]),
                  ),
                  if (_ann.text.trim().isNotEmpty)
                    Container(
                      width: double.infinity,
                      color: const Color(0xFFFFF4D6),
                      padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 10),
                      child: Row(children: [
                        const Icon(Icons.campaign_outlined, color: Color(0xFF8A6100)),
                        const SizedBox(width: 8),
                        Expanded(child: Text(_ann.text.trim(), style: const TextStyle(color: Color(0xFF5C4100)))),
                      ]),
                    ),
                  const Padding(
                    padding: EdgeInsets.all(14),
                    child: Text('Customers see this when they join your Wi-Fi.', style: TextStyle(fontSize: 12)),
                  ),
                ]),
              ),
              if (p['has_theme'] == true)
                Card(
                  child: Padding(
                    padding: const EdgeInsets.all(14),
                    child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
                      const Text('Announcement', style: TextStyle(fontWeight: FontWeight.w700)),
                      const SizedBox(height: 8),
                      TextField(
                        controller: _ann,
                        maxLength: 200,
                        maxLines: 3,
                        minLines: 1,
                        enabled: widget.canChange,
                        onChanged: (_) => setState(() {}),
                        decoration: const InputDecoration(hintText: 'e.g. Weekend promo: 2 hours for the price of 1!'),
                      ),
                      Wrap(spacing: 8, children: [
                        for (final idea in const ['Weekend promo: 2 hours for the price of 1!', 'New: 1-day pass now available',
                            'Maintenance tonight 23:00–23:30'])
                          ActionChip(label: Text(idea, style: const TextStyle(fontSize: 12)),
                              onPressed: widget.canChange ? () => setState(() => _ann.text = idea) : null),
                      ]),
                      const SizedBox(height: 8),
                      Row(children: [
                        TextButton(
                          onPressed: !widget.canChange || saving ? null : () => _save({'announcement': ''}),
                          child: const Text('Remove'),
                        ),
                        const Spacer(),
                        FilledButton(
                          onPressed: !widget.canChange || saving ? null : () => _save({'announcement': _ann.text.trim()}),
                          child: const Text('Publish'),
                        ),
                      ]),
                    ]),
                  ),
                ),
              Card(
                child: Column(children: [
                  SwitchListTile(
                    secondary: const Icon(Icons.card_giftcard),
                    title: const Text('Free trial'),
                    subtitle: Text('New devices may try the internet for ${p['trial_minutes']} minutes a day'),
                    value: p['trial_enabled'] == true,
                    onChanged: !widget.canChange || saving ? null : (v) => _save({'trial_enabled': v}),
                  ),
                  if (p['trial_enabled'] == true)
                    Padding(
                      padding: const EdgeInsets.fromLTRB(16, 0, 16, 10),
                      child: Wrap(spacing: 8, children: [
                        for (final m in const [5, 10, 15, 30])
                          ChoiceChip(
                            label: Text('$m min'),
                            selected: p['trial_minutes'] == m,
                            onSelected: !widget.canChange || saving ? null : (_) => _save({'trial_minutes': m}),
                          ),
                      ]),
                    ),
                  SwitchListTile(
                    secondary: const Icon(Icons.autorenew),
                    title: const Text('Log returning devices in by themselves'),
                    subtitle: const Text('A phone with time left reconnects without typing the code again'),
                    value: p['mac_auto_login'] == true,
                    onChanged: !widget.canChange || saving ? null : (v) => _save({'mac_auto_login': v}),
                  ),
                ]),
              ),
            ]),
    );
  }
}

// ───────────────────────────── Network tools (run on the box)
class ToolsScreen extends StatefulWidget {
  final Api api;
  const ToolsScreen({super.key, required this.api});
  @override
  State<ToolsScreen> createState() => _ToolsScreenState();
}

class _ToolsScreenState extends State<ToolsScreen> {
  String kind = 'ping';
  final target = TextEditingController(text: '8.8.8.8');
  String output = '';
  int? rc;
  bool busy = false;

  Future<void> _run() async {
    if (target.text.trim().isEmpty) return;
    FocusScope.of(context).unfocus();
    setState(() {
      busy = true;
      output = '';
      rc = null;
    });
    try {
      final r = await widget.api.post('diag', {'kind': kind, 'target': target.text.trim()});
      if (mounted) {
        setState(() {
          output = '${r['output'] ?? ''}'.trim();
          rc = r['rc'] as int?;
        });
      }
    } catch (e) {
      if (mounted) setState(() => output = '$e');
    }
    if (mounted) setState(() => busy = false);
  }

  @override
  Widget build(BuildContext context) => Scaffold(
        appBar: AppBar(title: const Text('Network tools')),
        body: ListView(padding: const EdgeInsets.all(12), children: [
          const Text('Run from the box itself: is the internet up, is a site reachable, does DNS answer?'),
          const SizedBox(height: 12),
          SegmentedButton<String>(
            segments: const [
              ButtonSegment(value: 'ping', label: Text('Ping')),
              ButtonSegment(value: 'traceroute', label: Text('Route')),
              ButtonSegment(value: 'dns', label: Text('DNS')),
            ],
            selected: {kind},
            onSelectionChanged: (s) => setState(() => kind = s.first),
          ),
          const SizedBox(height: 12),
          TextField(
            controller: target,
            textInputAction: TextInputAction.go,
            onSubmitted: (_) => _run(),
            decoration: InputDecoration(
              labelText: kind == 'dns' ? 'Name to look up' : 'Address or name',
              suffixIcon: IconButton(icon: const Icon(Icons.play_arrow), onPressed: busy ? null : _run),
            ),
          ),
          Wrap(spacing: 8, children: [
            for (final t in const ['8.8.8.8', '1.1.1.1', 'google.com', 'whatsapp.net'])
              ActionChip(label: Text(t), onPressed: () => setState(() => target.text = t)),
          ]),
          const SizedBox(height: 12),
          Container(
            constraints: const BoxConstraints(minHeight: 180),
            padding: const EdgeInsets.all(12),
            decoration: BoxDecoration(color: const Color(0xFF0D1B14), borderRadius: BorderRadius.circular(12)),
            child: busy
                ? const Row(children: [
                    SizedBox.square(dimension: 16, child: CircularProgressIndicator(strokeWidth: 2, color: Color(0xFF6FD3A2))),
                    SizedBox(width: 10),
                    Text('running on the box…', style: TextStyle(color: Color(0xFF6FD3A2), fontFamily: 'monospace')),
                  ])
                : SelectableText(
                    output.isEmpty ? '\$ $kind ${target.text}' : output,
                    style: TextStyle(
                        color: rc != null && rc != 0 ? const Color(0xFFFF8A80) : const Color(0xFF9EF0C4),
                        fontFamily: 'monospace',
                        fontSize: 12.5,
                        height: 1.35),
                  ),
          ),
        ]),
      );
}

// ───────────────────────────── MikroTik routers this box controls
class MikrotikScreen extends StatefulWidget {
  final Api api;
  final bool canChange;
  const MikrotikScreen({super.key, required this.api, required this.canChange});
  @override
  State<MikrotikScreen> createState() => _MikrotikScreenState();
}

class _MikrotikScreenState extends State<MikrotikScreen> {
  int gen = 0;
  String busy = '';

  Future<void> _do(Map r, String action) async {
    if (action == 'reboot') {
      final ok = await showDialog<bool>(
        context: context,
        builder: (d) => AlertDialog(
          title: Text('Restart ${r['name']}?'),
          content: const Text('Customers on this router drop off for about a minute.'),
          actions: [
            TextButton(onPressed: () => Navigator.pop(d, false), child: const Text('Cancel')),
            FilledButton(onPressed: () => Navigator.pop(d, true), child: const Text('Restart')),
          ],
        ),
      );
      if (ok != true) return;
    }
    setState(() => busy = '${r['id']}$action');
    try {
      final res = await widget.api.post('mikrotik/${r['id']}/$action');
      HapticFeedback.lightImpact();
      if (mounted) toast(context, '${res['message'] ?? 'Done'}');
    } catch (e) {
      if (mounted) toast(context, '$e');
    }
    if (mounted) {
      setState(() {
        busy = '';
        gen++;
      });
    }
  }

  String _ago(String? iso) {
    if (iso == null) return 'never';
    final d = DateTime.now().difference(DateTime.parse(iso));
    if (d.inSeconds < 90) return '${d.inSeconds} s ago';
    if (d.inMinutes < 90) return '${d.inMinutes} min ago';
    return '${d.inHours} h ago';
  }

  @override
  Widget build(BuildContext context) => Scaffold(
        appBar: AppBar(title: const Text('MikroTik routers')),
        body: Loader(
          key: ValueKey(gen),
          load: () => widget.api.get('mikrotik'),
          builder: (c, d, reload) {
            final routers = (d['routers'] as List).cast<Map>();
            if (d['enabled'] != true || routers.isEmpty) {
              return ListView(children: [
                Padding(
                  padding: const EdgeInsets.fromLTRB(28, 80, 28, 20),
                  child: Column(children: [
                    const Icon(Icons.hub_outlined, size: 56, color: Brand.green),
                    const SizedBox(height: 12),
                    Text(d['enabled'] == true ? 'No MikroTik added yet' : 'MikroTik controller is off',
                        style: Theme.of(c).textTheme.titleMedium?.copyWith(fontWeight: FontWeight.w700)),
                    const SizedBox(height: 8),
                    const Text(
                        'On the box: System → Modules → MikroTik controller, then MikroTik routers → Add. '
                        'Their hotspots then log customers in with your vouchers, and every session is recorded on the box.',
                        textAlign: TextAlign.center),
                  ]),
                ),
              ]);
            }
            return ListView(padding: const EdgeInsets.all(10), children: [
              for (final r in routers)
                Card(
                  child: Padding(
                    padding: const EdgeInsets.all(14),
                    child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                      Row(children: [
                        Pulse(color: r['online'] == true ? Colors.green : Colors.red, size: 9),
                        const SizedBox(width: 6),
                        Expanded(
                          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                            Text('${r['name']}', style: const TextStyle(fontWeight: FontWeight.w800, fontSize: 17)),
                            Text('${r['identity'] ?? ''} · ${r['board'] ?? ''} · RouterOS ${r['version'] ?? '?'}',
                                style: Theme.of(c).textTheme.bodySmall, overflow: TextOverflow.ellipsis),
                          ]),
                        ),
                        if (r['mode'] == 'hotspot')
                          Chip(
                            visualDensity: VisualDensity.compact,
                            label: Text(r['connected'] == true ? 'Hotspot connected' : 'Not connected'),
                            backgroundColor: r['connected'] == true ? const Color(0xFFDCFCE7) : const Color(0xFFFEF3C7),
                          ),
                      ]),
                      if ('${r['error'] ?? ''}'.isNotEmpty)
                        Padding(
                          padding: const EdgeInsets.only(top: 6),
                          child: Text('${r['error']}', style: TextStyle(color: Theme.of(c).colorScheme.error, fontSize: 12.5)),
                        ),
                      const SizedBox(height: 12),
                      Row(mainAxisAlignment: MainAxisAlignment.spaceAround, children: [
                        Ring(percent: ((r['cpu'] ?? 0) as num).toDouble(), label: 'CPU', size: 58),
                        Ring(percent: ((r['mem'] ?? 0) as num).toDouble(), label: 'Memory', size: 58),
                        Column(children: [
                          Text('${r['users']}', style: const TextStyle(fontSize: 26, fontWeight: FontWeight.w800)),
                          const Text('online'),
                          Text('${r['recorded']} recorded', style: Theme.of(c).textTheme.bodySmall),
                        ]),
                      ]),
                      const SizedBox(height: 10),
                      Text(
                          'Up ${r['uptime'] ?? '—'} · checked ${_ago(r['last_seen'])} · '
                          'last login check ${_ago(r['last_radius'])}'
                          '${r['temperature'] != null ? ' · ${(r['temperature'] as num).round()} °C' : ''}',
                          style: Theme.of(c).textTheme.bodySmall),
                      const SizedBox(height: 10),
                      Container(
                        padding: const EdgeInsets.fromLTRB(12, 6, 6, 6),
                        decoration: BoxDecoration(
                          color: r['shield_on'] == true ? const Color(0xFFE0ECFF) : const Color(0xFFF3F4F6),
                          borderRadius: BorderRadius.circular(12),
                        ),
                        child: Row(children: [
                          Icon(r['shield_on'] == true ? Icons.shield : Icons.shield_outlined,
                              color: r['shield_on'] == true ? const Color(0xFF0C4DA2) : Colors.grey),
                          const SizedBox(width: 10),
                          Expanded(
                            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                              Text(r['shield_on'] == true ? 'Shield on' : 'Shield off',
                                  style: const TextStyle(fontWeight: FontWeight.w700)),
                              Text(
                                  r['shield_on'] == true
                                      ? '${r['dropped'] ?? 0} attack packets dropped · ${r['attacks_24h'] ?? 0} attacks in 24 h'
                                      : 'Firewall, DDoS limits and intrusion blocking on the router',
                                  style: Theme.of(c).textTheme.bodySmall),
                              if (r['flows_on'] == true)
                                Text('Internet use 24 h: ${bytes(((r['traffic_24h'] ?? 0) as num).toInt())}',
                                    style: Theme.of(c).textTheme.bodySmall),
                            ]),
                          ),
                          if (widget.canChange && r['shield_on'] == true)
                            IconButton(
                              tooltip: 'Sync blocklist',
                              icon: busy == '${r['id']}sync'
                                  ? const SizedBox.square(dimension: 16, child: CircularProgressIndicator(strokeWidth: 2))
                                  : const Icon(Icons.sync),
                              onPressed: busy.isEmpty ? () => _do(r, 'sync') : null,
                            ),
                          if (widget.canChange)
                            Switch(
                              value: r['shield_on'] == true,
                              onChanged: busy.isEmpty ? (v) => _do(r, v ? 'shield_on' : 'shield_off') : null,
                            ),
                        ]),
                      ),
                      const SizedBox(height: 8),
                      Builder(builder: (_) {
                        final v = (r['vouchers'] ?? {}) as Map;
                        final mode = v['validate'] ?? 'box';
                        final label = mode == 'router'
                            ? 'Router checks codes · box records'
                            : mode == 'router_only'
                                ? 'Router checks codes on its own'
                                : (v['backup'] == true ? 'Box checks codes · backup on router' : 'Box checks codes');
                        return Row(children: [
                          const Icon(Icons.confirmation_number_outlined, size: 18),
                          const SizedBox(width: 8),
                          Expanded(
                              child: Text('$label${(v['copies'] ?? 0) > 0 ? ' · ${v['copies']} copies' : ''}',
                                  style: Theme.of(c).textTheme.bodySmall)),
                          if (widget.canChange && (mode != 'box' || v['backup'] == true))
                            IconButton(
                              tooltip: 'Send codes to the router',
                              icon: busy == '${r['id']}sync_vouchers'
                                  ? const SizedBox.square(dimension: 16, child: CircularProgressIndicator(strokeWidth: 2))
                                  : const Icon(Icons.cloud_upload_outlined),
                              onPressed: busy.isEmpty ? () => _do(r, 'sync_vouchers') : null,
                            ),
                        ]);
                      }),
                      const SizedBox(height: 4),
                      Row(children: [
                        OutlinedButton.icon(
                          icon: busy == '${r['id']}test'
                              ? const SizedBox.square(dimension: 16, child: CircularProgressIndicator(strokeWidth: 2))
                              : const Icon(Icons.wifi_tethering, size: 18),
                          label: const Text('Check now'),
                          onPressed: busy.isEmpty ? () => _do(r, 'test') : null,
                        ),
                        const SizedBox(width: 8),
                        if (widget.canChange)
                          TextButton.icon(
                            icon: const Icon(Icons.restart_alt, size: 18),
                            label: const Text('Restart'),
                            onPressed: busy.isEmpty ? () => _do(r, 'reboot') : null,
                          ),
                      ]),
                    ]),
                  ),
                ),
              Padding(
                padding: const EdgeInsets.all(10),
                child: Text('Customers on these routers appear under Clients like any other — add time, change speed or '
                    'log them out from there; the box tells the router.', style: Theme.of(c).textTheme.bodySmall),
              ),
            ]);
          },
        ),
      );
}
