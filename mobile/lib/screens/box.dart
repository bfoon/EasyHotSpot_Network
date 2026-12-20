import 'dart:async';

import 'package:ehs_talk/ehs_talk.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:intl/intl.dart';
import 'package:provider/provider.dart';
import 'package:share_plus/share_plus.dart';

import '../api.dart';
import '../brand.dart';
import '../models.dart';
import '../tunnel.dart';
import '../cctv/cctv_ui.dart';
import '../files/chat_alerts.dart';
import '../files/files_ui.dart';
import 'client_sheet.dart';
import 'manage.dart';
import 'print_host.dart';
import 'voucher_cards.dart';

/// One box: overview, clients, selling vouchers, alerts and the rest — all through the tunnel.
class BoxScreen extends StatefulWidget {
  final BoxProfile box;
  const BoxScreen({super.key, required this.box});
  @override
  State<BoxScreen> createState() => _BoxScreenState();
}

class _BoxScreenState extends State<BoxScreen> {
  late final Api api = Api(widget.box);
  int tab = 0;
  String currency = '';
  String role = '';
  List modules = const [];
  int openAlerts = 0;
  String since = DateTime.now().toUtc().toIso8601String();
  Timer? _poll;

  @override
  void initState() {
    super.initState();
    api.get('me').then((m) {
      if (mounted) {
        setState(() {
          currency = (m['currency'] ?? '') as String;
          role = (m['role'] ?? '') as String;
          modules = (m['modules'] ?? const []) as List;
        });
        if (modules.contains('talk')) _talk(); // the Calls tab: ring here whichever tab is open
        if (modules.contains('files') && !_chat) {
          _chat = true; // the file server chat: a sound for new messages whichever tab is open
          ChatAlerts.i.start(widget.box);
          ChatAlerts.i.pushBanner(_chatBanner);
        }
      }
    }).catchError((Object e) {
      if (e is ApiError && e.revoked && mounted) _revoked(e);
    });
    _poll = Timer.periodic(const Duration(seconds: 15), (_) => _events());
  }

  bool _chat = false;

  /// A new chat message while you are elsewhere in the app: a banner that opens Files & chat.
  void _chatBanner(Map m) {
    if (!mounted) return;
    final who = '${m['sender'] ?? ''}', title = '${m['title'] ?? 'Chat'}';
    ScaffoldMessenger.of(context)
      ..hideCurrentSnackBar()
      ..showSnackBar(SnackBar(
        content: Text('💬 $title${who.isNotEmpty && who != title ? ' · $who' : ''}: ${m['text'] ?? ''}',
            maxLines: 2, overflow: TextOverflow.ellipsis),
        action: SnackBarAction(
          label: 'Open',
          onPressed: () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => FilesHome(box: widget.box))),
        ),
      ));
  }

  @override
  void dispose() {
    _poll?.cancel();
    if (_chat) {
      ChatAlerts.i.popBanner(_chatBanner);
      ChatAlerts.i.stop();
    }
    talkPhone.disconnect();
    talkApi?.close();
    api.close();
    super.dispose();
  }

  // ------------------------------------------------------------------ Calls (box module "talk")
  final TalkPhone talkPhone = TalkPhone();
  TalkApi? talkApi;
  TalkMe? talkMe;
  String? talkError;

  /// Staff sign in to EHS Talk with this phone's tunnel token: their own number, calls through the tunnel.
  Future<void> _talk() async {
    if (talkApi != null) return;
    final a = TalkApi('http://${widget.box.gateway}', signInHeaders: {'Authorization': 'Link ${widget.box.token}'});
    try {
      final m = await a.signIn({'how': 'staff'});
      if (!mounted) return;
      setState(() {
        talkApi = a;
        talkMe = m;
      });
      talkPhone.onIncoming = (_) {
        if (mounted) TalkHome.openCall(context, a, talkPhone);
      };
      if (m.canCall) {
        await talkPhone.connect(wsUrl: a.wsUrl, host: a.host, user: m.sipUser!, password: m.sipPassword!, name: m.name);
      }
    } on TalkError catch (e) {
      if (mounted) setState(() => talkError = e.message);
    }
  }

  bool _toldRevoked = false;
  void _revoked(ApiError e) {
    if (_toldRevoked) return;
    _toldRevoked = true;
    _poll?.cancel();
    showDialog(
      context: context,
      builder: (c) => AlertDialog(
        icon: const Icon(Icons.link_off),
        title: const Text('This phone was removed'),
        content: Text('${e.message}\n\nOn the box: System → Phone app & tunnel → Pair a phone, then add it again.'),
        actions: [FilledButton(onPressed: () => Navigator.pop(c), child: const Text('OK'))],
      ),
    );
  }

  Future<void> _events() async {
    try {
      final r = await api.get('events?since=${Uri.encodeComponent(since)}');
      since = r['now'] as String;
      for (final e in (r['events'] as List)) {
        if (!mounted) return;
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(
          content: Text('${e['title']}${(e['body'] ?? '') != '' ? ' — ${e['body']}' : ''}'),
          backgroundColor: e['level'] == 'critical' ? Colors.red.shade700 : null,
        ));
      }
      final o = await api.get('overview');
      if (mounted) setState(() => openAlerts = (o['alerts'] ?? 0) as int);
    } on ApiError catch (e) {
      if (e.revoked && mounted) _revoked(e);
    } catch (_) {}
  }

  @override
  Widget build(BuildContext context) {
    final t = context.watch<Tunnel>();
    if (role == 'files') {
      _poll?.cancel(); // no hotspot events for a files-only person
      return FilesHome(box: widget.box, standalone: true);
    }
    if (role == 'cctv') {
      _poll?.cancel(); // guards: the cameras and their alarms only
      return CctvHome(box: widget.box, standalone: true);
    }
    final calls = modules.contains('talk');
    final pages = [
      _Overview(api: api, currency: currency, canChange: widget.box.canChange),
      _Clients(api: api, canChange: widget.box.canChange),
      _Sell(api: api, currency: currency, canChange: widget.box.canChange),
      _Alerts(api: api, canChange: widget.box.canChange),
      _More(api: api, canChange: widget.box.canChange, currency: currency, box: widget.box, files: modules.contains('files'),
          cctv: modules.contains('cctv')),
      if (calls)
        talkApi != null && talkMe != null
            ? ListenableBuilder(
                listenable: talkPhone,
                builder: (_, __) => TalkHome(api: talkApi!, phone: talkPhone, me: talkMe!, showAppBar: false,
                    onMeChanged: (m) => setState(() => talkMe = m)))
            : Center(
                child: Padding(
                  padding: const EdgeInsets.all(24),
                  child: talkError == null
                      ? const CircularProgressIndicator()
                      : Column(mainAxisSize: MainAxisSize.min, children: [
                          Text(talkError!, textAlign: TextAlign.center),
                          const SizedBox(height: 12),
                          FilledButton(onPressed: () {
                            setState(() => talkError = null);
                            _talk();
                          }, child: const Text('Try again')),
                        ]),
                )),
    ];
    return Scaffold(
      appBar: AppBar(
        titleSpacing: 0,
        title: Row(children: [
          const Logo(size: 28),
          const SizedBox(width: 10),
          Flexible(child: Text(widget.box.name, overflow: TextOverflow.ellipsis)),
        ]),
        actions: [
          Padding(
            padding: const EdgeInsets.only(right: 10),
            child: Tooltip(
              message: t.state == TunnelState.on ? 'Private tunnel up' : t.message,
              child: ActionChip(
                onPressed: () => showModalBottomSheet(
                  context: context,
                  showDragHandle: true,
                  builder: (_) => TunnelSheet(box: widget.box),
                ),
                visualDensity: VisualDensity.compact,
                avatar: Pulse(
                  size: 8,
                  color: switch (t.state) {
                    TunnelState.on => Colors.green,
                    TunnelState.connecting => Brand.amber,
                    _ => Colors.red,
                  },
                ),
                label: Text(
                  t.state == TunnelState.on ? (t.path?.label ?? 'Connected') : (t.state == TunnelState.connecting ? 'Reconnecting…' : 'Offline'),
                  style: const TextStyle(fontSize: 12),
                ),
              ),
            ),
          ),
        ],
      ),
      body: pages[tab.clamp(0, pages.length - 1)],
      bottomNavigationBar: NavigationBar(
        selectedIndex: tab.clamp(0, pages.length - 1),
        onDestinationSelected: (i) => setState(() => tab = i),
        destinations: [
          const NavigationDestination(icon: Icon(Icons.dashboard_outlined), label: 'Home'),
          const NavigationDestination(icon: Icon(Icons.people_outline), label: 'Clients'),
          const NavigationDestination(icon: Icon(Icons.confirmation_number_outlined), label: 'Sell'),
          NavigationDestination(
              icon: Badge(isLabelVisible: openAlerts > 0, label: Text('$openAlerts'), child: const Icon(Icons.notifications_none)),
              label: 'Alerts'),
          const NavigationDestination(icon: Icon(Icons.more_horiz), label: 'More'),
          if (calls)
            NavigationDestination(
                icon: Badge(isLabelVisible: talkPhone.busy, label: const Text('•'), child: const Icon(Icons.call_outlined)),
                label: 'Calls'),
        ],
      ),
    );
  }
}

String money(dynamic v, String cur) => '${NumberFormat('#,##0.00').format((v ?? 0) as num)} $cur';
String rate(dynamic b) {
  final n = ((b ?? 0) as num).toDouble();
  if (n > 1e6) return '${(n / 1e6).toStringAsFixed(1)} Mb/s';
  if (n > 1e3) return '${(n / 1e3).toStringAsFixed(0)} kb/s';
  return '${n.toStringAsFixed(0)} b/s';
}

void toast(BuildContext context, String text) {
  if (!context.mounted) return;
  ScaffoldMessenger.of(context)
    ..hideCurrentSnackBar()
    ..showSnackBar(SnackBar(content: Text(text)));
}

/// Loads a page, shows errors with a retry, and supports pull-to-refresh.
class Loader extends StatefulWidget {
  final Future<Map<String, dynamic>> Function() load;
  final Widget Function(BuildContext, Map<String, dynamic>, VoidCallback reload) builder;
  const Loader({super.key, required this.load, required this.builder});
  @override
  State<Loader> createState() => _LoaderState();
}

class _LoaderState extends State<Loader> {
  late Future<Map<String, dynamic>> f = widget.load();
  void reload() => setState(() => f = widget.load());

  @override
  Widget build(BuildContext context) => FutureBuilder<Map<String, dynamic>>(
        future: f,
        builder: (c, s) {
          if (s.connectionState != ConnectionState.done) return const Center(child: CircularProgressIndicator());
          if (s.hasError) {
            return Center(
              child: Padding(
                padding: const EdgeInsets.all(32),
                child: Column(mainAxisSize: MainAxisSize.min, children: [
                  Icon(Icons.cloud_off_outlined, size: 48, color: Theme.of(c).colorScheme.outline),
                  const SizedBox(height: 12),
                  Text('${s.error}', textAlign: TextAlign.center),
                  const SizedBox(height: 8),
                  FilledButton.tonal(onPressed: reload, child: const Text('Try again')),
                ]),
              ),
            );
          }
          return RefreshIndicator(
              onRefresh: () async => reload(), child: widget.builder(c, s.data!, reload));
        },
      );
}

class _Kpi extends StatelessWidget {
  final String label, value;
  final String? sub;
  final Color? color;
  const _Kpi(this.label, this.value, {this.sub, this.color});
  @override
  Widget build(BuildContext context) => Card(
        child: Padding(
          padding: const EdgeInsets.all(14),
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text(label.toUpperCase(), style: Theme.of(context).textTheme.labelSmall),
            const SizedBox(height: 4),
            Text(value, style: TextStyle(fontSize: 20, fontWeight: FontWeight.w700, color: color)),
            if (sub != null) Text(sub!, style: Theme.of(context).textTheme.bodySmall),
          ]),
        ),
      );
}

// ───────────────────────────── Home
class _Overview extends StatelessWidget {
  final Api api;
  final String currency;
  final bool canChange;
  const _Overview({required this.api, required this.currency, required this.canChange});

  @override
  Widget build(BuildContext context) => Loader(
        load: () async {
          final o = await api.get('overview');
          final s = await api.get('sales?days=7');
          return {...o, 'days': s['days']};
        },
        builder: (c, o, _) {
          final sys = o['system'] as Map;
          final days = (o['days'] as List).cast<Map>();
          final peak = days.fold<double>(1, (m, d) => ((d['amount'] as num).toDouble() > m ? (d['amount'] as num).toDouble() : m));
          return ListView(padding: const EdgeInsets.all(12), children: [
            GridView.count(
              crossAxisCount: 2,
              shrinkWrap: true,
              physics: const NeverScrollableScrollPhysics(),
              childAspectRatio: 1.7,
              children: [
                _Kpi('Online now', '${o['clients']}'),
                _Kpi('Sales today', money(o['sales']['today'], currency), sub: '${o['sales']['today_count']} sale(s)'),
                _Kpi('This month', money(o['sales']['month'], currency)),
                _Kpi('Alerts', '${o['alerts']}', sub: '${o['critical']} critical',
                    color: (o['critical'] as int) > 0 ? Colors.red : null),
              ],
            ),
            LiveCard(api: api, canChange: canChange),
            Card(
              child: Padding(
                padding: const EdgeInsets.all(14),
                child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  const Text('Last 7 days', style: TextStyle(fontWeight: FontWeight.w600)),
                  const SizedBox(height: 10),
                  SizedBox(
                    height: 90,
                    child: Row(crossAxisAlignment: CrossAxisAlignment.end, children: [
                      for (final d in days)
                        Expanded(
                          child: Tooltip(
                            message: '${d['date']}: ${money(d['amount'], currency)}',
                            child: Container(
                              margin: const EdgeInsets.symmetric(horizontal: 2),
                              height: 4 + 86 * (d['amount'] as num).toDouble() / peak,
                              decoration: const BoxDecoration(
                                  color: Color(0xFF257DE0), borderRadius: BorderRadius.vertical(top: Radius.circular(4))),
                            ),
                          ),
                        ),
                    ]),
                  ),
                ]),
              ),
            ),
            Card(
              child: Column(children: [
                for (final w in (o['wans'] as List))
                  ListTile(
                    leading: Icon(Icons.public, color: w['up'] == true ? Colors.green : Colors.red),
                    title: Text('${w['name']}'),
                    subtitle: Text('${w['rtt'] ?? '–'} ms · ${w['loss'] ?? 0}% loss'),
                    trailing: Text(w['up'] == true ? 'up' : 'DOWN'),
                  ),
              ]),
            ),
            Card(
              child: Column(children: [
                HealthRings(sys: sys),
                ListTile(
                  leading: const Icon(Icons.timer_outlined),
                  title: Text('Up ${(sys['uptime'] as int) ~/ 86400} d ${((sys['uptime'] as int) % 86400) ~/ 3600} h'
                      ' · load ${sys['load']}'),
                  subtitle: Text('${o['vouchers_unused']} unused vouchers'),
                ),
                if (o['shield'] != null)
                  ListTile(
                      leading: const Icon(Icons.shield_outlined),
                      title: Text('${o['shield']['open']} open incident(s) · ${o['shield']['blocked']} blocked')),
                if (o['printing'] != null)
                  ListTile(
                      leading: const Icon(Icons.print_outlined),
                      title: Text('${o['printing']['waiting']} print job(s) waiting'),
                      subtitle: Text('${o['printing']['attention']} printer(s) need attention')),
              ]),
            ),
          ]);
        },
      );
}

// ───────────────────────────── Clients
class _Clients extends StatelessWidget {
  final Api api;
  final bool canChange;
  const _Clients({required this.api, required this.canChange});

  @override
  Widget build(BuildContext context) => Loader(
        load: () => api.get('clients'),
        builder: (c, d, reload) {
          final list = (d['clients'] as List).cast<Map>();
          if (list.isEmpty) return ListView(children: const [SizedBox(height: 120), Center(child: Text('Nobody online.'))]);
          return ListView(children: [
            for (final x in list)
              ListTile(
                onTap: () async {
                  await showClientSheet(c, api, '${x['id']}', canChange: canChange);
                  reload();
                },
                leading: const CircleAvatar(child: Icon(Icons.smartphone, size: 20)),
                title: Text('${x['label'] ?? x['ip']}'),
                subtitle: Text('${x['ip']} · ↓${rate(x['down'])} ↑${rate(x['up'])}'),
                trailing: canChange
                    ? IconButton(
                        icon: const Icon(Icons.logout),
                        tooltip: 'Disconnect',
                        onPressed: () async {
                          try {
                            await api.post('clients/${x['id']}/kick');
                            toast(c, 'Disconnected');
                            reload();
                          } catch (e) {
                            toast(c, '$e');
                          }
                        })
                    : null,
              ),
          ]);
        },
      );
}

// ───────────────────────────── Sell
class _Sell extends StatefulWidget {
  final Api api;
  final String currency;
  final bool canChange;
  const _Sell({required this.api, required this.currency, required this.canChange});
  @override
  State<_Sell> createState() => _SellState();
}

class _SellState extends State<_Sell> {
  List<Map> plans = [];
  String? plan;
  int qty = 1;
  List<String> codes = [];
  Map<String, dynamic> made = {};
  Map<String, dynamic>? found;
  bool busy = false;
  final _check = TextEditingController();
  String checked = '';

  @override
  void initState() {
    super.initState();
    _loadPlans();
  }

  String plansError = '';
  Future<void> _loadPlans() async {
    try {
      final d = await widget.api.get('plans');
      if (!mounted) return;
      setState(() {
        plansError = '';
        plans = (d['plans'] as List).cast<Map>();
        plan = plans.isNotEmpty ? plans.first['id'] as String : null;
      });
    } catch (e) {
      if (mounted) setState(() => plansError = '$e');
    }
  }

  Future<void> _lookup() async {
    final v = await widget.api.get('vouchers/${Uri.encodeComponent(_check.text.trim())}');
    if (!mounted) return;
    final left = v['seconds_left'];
    setState(() {
      found = v;
      checked = '${v['code']} · ${v['plan']} · ${v['status']}'
          '${left != null ? ' · ${(left as num) ~/ 60} min left' : ''}';
    });
  }

  Future<void> _voucherDo(String action, [Map<String, dynamic>? body]) async {
    final code = '${found?['code'] ?? ''}';
    if (code.isEmpty) return;
    if (action == 'disable') {
      final ok = await showDialog<bool>(
        context: context,
        builder: (d) => AlertDialog(
          title: Text('Disable $code?'),
          content: const Text('Whoever uses it is logged out now and the code stops working.'),
          actions: [
            TextButton(onPressed: () => Navigator.pop(d, false), child: const Text('Cancel')),
            FilledButton(onPressed: () => Navigator.pop(d, true), child: const Text('Disable')),
          ],
        ),
      );
      if (ok != true) return;
    }
    try {
      final r = await widget.api.post('vouchers/${Uri.encodeComponent(code)}/$action', body);
      if (!mounted) return;
      toast(context, '${r['message'] ?? 'Done'}');
      await _lookup();
    } catch (e) {
      if (mounted) toast(context, '$e');
    }
  }

  Future<void> _make() async {
    final p = plans.where((x) => x['id'] == plan).firstOrNull;
    final ok = await showDialog<bool>(
      context: context,
      builder: (c) => AlertDialog(
        title: Text('Sell $qty × ${p?['name'] ?? 'voucher'}?'),
        content: Text('Total ${money(((p?['price'] ?? 0) as num) * qty, widget.currency)} is recorded as a sale.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(c, true), child: const Text('Sell')),
        ],
      ),
    );
    if (ok != true || !mounted) return;
    setState(() => busy = true);
    try {
      final r = await widget.api.post('vouchers', {'plan': plan, 'quantity': qty});
      HapticFeedback.mediumImpact();
      if (mounted) {
        setState(() {
          made = r;
          codes = List<String>.from(r['codes'] as List);
        });
      }
    } catch (e) {
      if (mounted) toast(context, '$e');
    }
    if (mounted) setState(() => busy = false);
  }

  @override
  Widget build(BuildContext context) => ListView(padding: const EdgeInsets.all(12), children: [
        if (widget.canChange)
          Card(
            child: Padding(
              padding: const EdgeInsets.all(14),
              child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
                const Text('Sell vouchers', style: TextStyle(fontWeight: FontWeight.w600)),
                const SizedBox(height: 8),
                if (plansError.isNotEmpty)
                  Row(children: [
                    Expanded(child: Text(plansError, style: TextStyle(color: Theme.of(context).colorScheme.error))),
                    TextButton(onPressed: _loadPlans, child: const Text('Retry')),
                  ]),
                DropdownButtonFormField<String>(
                  value: plan,
                  items: [
                    for (final p in plans)
                      DropdownMenuItem(value: p['id'] as String, child: Text('${p['name']} — ${money(p['price'], widget.currency)}')),
                  ],
                  onChanged: (v) => setState(() => plan = v),
                ),
                Row(children: [
                  IconButton(onPressed: qty > 1 ? () => setState(() => qty--) : null, icon: const Icon(Icons.remove)),
                  Text('$qty', style: const TextStyle(fontSize: 18)),
                  IconButton(onPressed: qty < 200 ? () => setState(() => qty++) : null, icon: const Icon(Icons.add)),
                  const Spacer(),
                  FilledButton(
                      onPressed: busy || plan == null ? null : _make,
                      child: busy
                          ? const SizedBox.square(dimension: 18, child: CircularProgressIndicator(strokeWidth: 2))
                          : const Text('Make & record sale')),
                ]),
                if (codes.isNotEmpty) ...[
                  const Divider(),
                  SelectableText(codes.join('\n'),
                      style: const TextStyle(fontFamily: 'monospace', fontSize: 18, fontWeight: FontWeight.w700)),
                  Wrap(spacing: 8, children: [
                    FilledButton.tonalIcon(
                      icon: const Icon(Icons.qr_code_2),
                      label: const Text('Voucher cards'),
                      onPressed: () => Navigator.of(context).push(MaterialPageRoute(
                        builder: (_) => VoucherCardsScreen(
                          codes: codes,
                          plan: '${made['plan'] ?? ''}',
                          price: ((made['price'] ?? 0) as num).toDouble(),
                          box: '${made['box'] ?? 'Wi-Fi'}',
                          portalHost: '${made['portal_host'] ?? 'login.hotspot'}',
                          currency: '${made['currency'] ?? widget.currency}',
                          qr: made['qr'] != false,
                        ),
                      )),
                    ),
                    TextButton.icon(
                      icon: const Icon(Icons.share),
                      label: const Text('Send as text'),
                      onPressed: () => Share.share(codes.length == 1
                          ? 'Your Wi-Fi code: ${codes.first}'
                          : 'Your Wi-Fi codes:\n${codes.join('\n')}'),
                    ),
                  ]),
                ],
              ]),
            ),
          ),
        Card(
          child: Padding(
            padding: const EdgeInsets.all(14),
            child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
              const Text('Check a voucher', style: TextStyle(fontWeight: FontWeight.w600)),
              Row(children: [
                Expanded(child: TextField(controller: _check, decoration: const InputDecoration(hintText: 'Code'))),
                TextButton(
                  onPressed: () async {
                    if (_check.text.trim().isEmpty) return;
                    try {
                      await _lookup();
                    } catch (e) {
                      if (mounted) {
                        setState(() {
                          found = null;
                          checked = '$e';
                        });
                      }
                    }
                  },
                  child: const Text('Check'),
                ),
              ]),
              if (checked.isNotEmpty) Padding(padding: const EdgeInsets.only(top: 8), child: Text(checked)),
              if (found != null && widget.canChange)
                Wrap(spacing: 8, children: [
                  if (found!['status'] == 'disabled')
                    ActionChip(avatar: const Icon(Icons.check_circle_outline, size: 18), label: const Text('Enable'),
                        onPressed: () => _voucherDo('enable'))
                  else
                    ActionChip(avatar: const Icon(Icons.block, size: 18), label: const Text('Disable'),
                        onPressed: () => _voucherDo('disable')),
                  for (final m in const [(60, '+1 hour'), (1440, '+1 day')])
                    ActionChip(avatar: const Icon(Icons.more_time, size: 18), label: Text(m.$2),
                        onPressed: () => _voucherDo('addtime', {'minutes': m.$1})),
                ]),
            ]),
          ),
        ),
      ]);
}

// ───────────────────────────── Alerts
class _Alerts extends StatelessWidget {
  final Api api;
  final bool canChange;
  const _Alerts({required this.api, required this.canChange});

  @override
  Widget build(BuildContext context) => Loader(
        load: () => api.get('alerts'),
        builder: (c, d, reload) => ListView(children: [
          if (canChange)
            Align(
              alignment: Alignment.centerRight,
              child: TextButton(
                  onPressed: () async {
                    try {
                      await api.post('alerts/all/ack');
                      reload();
                    } catch (e) {
                      toast(c, '$e');
                    }
                  },
                  child: const Text('Mark all read')),
            ),
          if ((d['alerts'] as List).isEmpty)
            const Padding(
              padding: EdgeInsets.only(top: 120),
              child: Column(children: [
                Icon(Icons.verified_outlined, size: 56, color: Colors.green),
                SizedBox(height: 10),
                Text('All clear — no alerts.'),
              ]),
            ),
          for (final a in (d['alerts'] as List).cast<Map>())
            ListTile(
              leading: Icon(
                a['level'] == 'critical' ? Icons.error : a['level'] == 'warning' ? Icons.warning_amber : Icons.info_outline,
                color: a['level'] == 'critical' ? Colors.red : a['level'] == 'warning' ? Colors.orange : null,
              ),
              title: Text('${a['title']}', style: TextStyle(fontWeight: a['ack'] == true ? FontWeight.normal : FontWeight.w600)),
              subtitle: Text('${a['source']} · ${DateFormat('d MMM HH:mm').format(DateTime.parse(a['at'] as String).toLocal())}'),
            ),
        ]),
      );
}

// ───────────────────────────── More: Shield, printing, modules, system
class _More extends StatelessWidget {
  final Api api;
  final bool canChange;
  final String currency;
  final BoxProfile box;
  final bool files;
  final bool cctv;
  const _More({required this.api, required this.canChange, required this.currency, required this.box, this.files = false,
      this.cctv = false});

  Widget _manage(BuildContext c) {
    void go(Widget w) => Navigator.of(c).push(MaterialPageRoute(builder: (_) => w));
    final items = [
      if (cctv) (Icons.videocam_outlined, 'Cameras', 'Live, alarms, arm, play back', () => go(CctvHome(box: box))),
      if (files) (Icons.folder_shared_outlined, 'Files & chat', 'Your server, backup, chat', () => go(FilesHome(box: box))),
      (Icons.bar_chart_rounded, 'Sales report', 'Days, best day, plans', () => go(ReportsScreen(api: api, currency: currency))),
      (Icons.sell_outlined, 'Plans & prices', 'Change a price, pause a plan',
          () => go(PlansScreen(api: api, currency: currency, canChange: canChange))),
      (Icons.devices_other, 'Devices', 'Blocked and free access', () => go(DevicesScreen(api: api, canChange: canChange))),
      (Icons.web_outlined, 'Login page', 'Announcement, free trial', () => go(PortalScreen(api: api, canChange: canChange))),
      if (canChange) (Icons.network_check, 'Network tools', 'Ping, route, DNS from the box', () => go(ToolsScreen(api: api))),
      (Icons.hub_outlined, 'MikroTik routers', 'Health, users, restart', () => go(MikrotikScreen(api: api, canChange: canChange))),
      (Icons.print_outlined, 'Print near you', 'Host a printer, GPS, prices', () => go(PrintMarketScreen(api: api, canChange: canChange, currency: currency))),
    ];
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(8),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          const Padding(
            padding: EdgeInsets.fromLTRB(8, 6, 8, 8),
            child: Text('Manage your hotspot', style: TextStyle(fontWeight: FontWeight.w700)),
          ),
          GridView.count(
            crossAxisCount: 2,
            shrinkWrap: true,
            physics: const NeverScrollableScrollPhysics(),
            childAspectRatio: 2.1,
            mainAxisSpacing: 6,
            crossAxisSpacing: 6,
            children: [
              for (final it in items)
                Material(
                  color: Theme.of(c).colorScheme.surfaceContainerHigh,
                  borderRadius: BorderRadius.circular(14),
                  child: InkWell(
                    borderRadius: BorderRadius.circular(14),
                    onTap: it.$4,
                    child: Padding(
                      padding: const EdgeInsets.all(10),
                      child: Row(children: [
                        Icon(it.$1, color: Brand.green),
                        const SizedBox(width: 8),
                        Expanded(
                          child: Column(mainAxisAlignment: MainAxisAlignment.center, crossAxisAlignment: CrossAxisAlignment.start, children: [
                            Text(it.$2, style: const TextStyle(fontWeight: FontWeight.w700), maxLines: 1, overflow: TextOverflow.ellipsis),
                            Text(it.$3, style: Theme.of(c).textTheme.bodySmall, maxLines: 2, overflow: TextOverflow.ellipsis),
                          ]),
                        ),
                      ]),
                    ),
                  ),
                ),
            ],
          ),
        ]),
      ),
    );
  }

  Future<void> _act(BuildContext c, String path, Map<String, dynamic> body, String done, VoidCallback reload) async {
    try {
      final r = await api.post(path, body);
      toast(c, r['needs_apply'] == true ? '$done — press Apply' : done);
      reload();
    } catch (e) {
      toast(c, '$e');
    }
  }

  Future<bool> _sure(BuildContext c, String q) async =>
      (await showDialog<bool>(
          context: c,
          builder: (d) => AlertDialog(content: Text(q), actions: [
                TextButton(onPressed: () => Navigator.pop(d, false), child: const Text('Cancel')),
                FilledButton(onPressed: () => Navigator.pop(d, true), child: const Text('Yes')),
              ]))) ==
      true;

  @override
  Widget build(BuildContext context) => Loader(
        load: () async {
          final r = await Future.wait([api.get('shield'), api.get('printing'), api.get('modules')]);
          return {'shield': r[0], 'printing': r[1], 'modules': r[2]['modules']};
        },
        builder: (c, d, reload) {
          final sh = d['shield'] as Map;
          final pr = d['printing'] as Map;
          return ListView(padding: const EdgeInsets.all(8), children: [
            _manage(c),
            if (sh['enabled'] == true)
              Card(
                child: ExpansionTile(
                  leading: const Icon(Icons.shield_outlined),
                  title: Text('Shield · ${(sh['incidents'] as List).length} incidents · ${(sh['blocked'] as List).length} blocked'),
                  children: [
                    for (final i in (sh['incidents'] as List).cast<Map>().take(10))
                      ListTile(
                        title: Text('${i['title']}'),
                        subtitle: Text('${i['attacker'] ?? ''} · ${i['status']} · severity ${i['severity']}'),
                        trailing: canChange && i['attacker'] != null
                            ? TextButton(
                                onPressed: () => _act(c, 'shield/block', {'ip': i['attacker'], 'minutes': 60}, 'Blocked', reload),
                                child: const Text('Block'))
                            : null,
                      ),
                    for (final b in (sh['blocked'] as List).cast<Map>().take(20))
                      ListTile(
                        dense: true,
                        title: Text('${b['ip']}'),
                        subtitle: Text('${b['reason']}'),
                        trailing: canChange
                            ? TextButton(onPressed: () => _act(c, 'shield/unblock', {'ip': b['ip']}, 'Unblocked', reload), child: const Text('Unblock'))
                            : null,
                      ),
                  ],
                ),
              ),
            if (pr['enabled'] == true)
              Card(
                child: ExpansionTile(
                  leading: const Icon(Icons.print_outlined),
                  title: Text('Printing · ${(pr['waiting'] as List).length} waiting'),
                  children: [
                    for (final p in (pr['printers'] as List).cast<Map>())
                      ListTile(
                        title: Text('${p['name']}'),
                        subtitle: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                          Text('${p['state']} ${p['message'] ?? ''}'),
                          for (final m in (p['markers'] as List).cast<Map>())
                            Padding(
                              padding: const EdgeInsets.only(top: 3),
                              child: LinearProgressIndicator(value: ((m['level'] ?? 0) as num).clamp(0, 100) / 100),
                            ),
                        ]),
                      ),
                    for (final j in (pr['waiting'] as List).cast<Map>())
                      ListTile(
                        title: Text('${j['title']}'),
                        subtitle: Text('${j['user']} · ${j['pages']} p · ${j['printer']}'),
                        trailing: canChange
                            ? Row(mainAxisSize: MainAxisSize.min, children: [
                                IconButton(
                                    icon: const Icon(Icons.play_arrow),
                                    onPressed: () => _act(c, 'printing/jobs/${j['id']}/release', {}, 'Printing', reload)),
                                IconButton(
                                    icon: const Icon(Icons.close),
                                    onPressed: () => _act(c, 'printing/jobs/${j['id']}/cancel', {}, 'Cancelled', reload)),
                              ])
                            : null,
                      ),
                  ],
                ),
              ),
            Card(
              child: ExpansionTile(
                leading: const Icon(Icons.toggle_on_outlined),
                title: const Text('Modules'),
                children: [
                  for (final m in (d['modules'] as List).cast<Map>())
                    SwitchListTile(
                      title: Text('${m['label']}'),
                      subtitle: Text('${m['desc']}', maxLines: 2, overflow: TextOverflow.ellipsis),
                      value: m['on'] == true,
                      onChanged: canChange && m['key'] != 'link'
                          ? (v) => _act(c, 'modules/${m['key']}', {'enabled': v}, 'Saved', reload)
                          : null,
                    ),
                ],
              ),
            ),
            if (canChange)
              Card(
                child: Padding(
                  padding: const EdgeInsets.all(12),
                  child: Row(children: [
                    Expanded(
                        child: FilledButton.icon(
                            icon: const Icon(Icons.bolt),
                            label: const Text('Apply'),
                            onPressed: () async {
                              if (await _sure(c, 'Apply the configuration now?')) {
                                _act(c, 'system/apply', {'confirm': true}, 'Applied', reload);
                              }
                            })),
                    const SizedBox(width: 10),
                    Expanded(
                        child: OutlinedButton.icon(
                            icon: const Icon(Icons.restart_alt),
                            label: const Text('Reboot'),
                            onPressed: () async {
                              if (await _sure(c, 'Reboot the box? Customers lose internet for about a minute.')) {
                                _act(c, 'system/reboot', {'confirm': true}, 'Rebooting…', reload);
                              }
                            })),
                  ]),
                ),
              ),
          ]);
        },
      );
}


String bytes(int n) {
  if (n >= 1 << 30) return '${(n / (1 << 30)).toStringAsFixed(2)} GB';
  if (n >= 1 << 20) return '${(n / (1 << 20)).toStringAsFixed(1)} MB';
  if (n >= 1 << 10) return '${(n / (1 << 10)).toStringAsFixed(0)} kB';
  return '$n B';
}

String ago(Duration d) {
  if (d.inSeconds < 60) return '${d.inSeconds} s ago';
  if (d.inMinutes < 60) return '${d.inMinutes} min ago';
  return '${d.inHours} h ${d.inMinutes % 60} min ago';
}

/// Live health of the private tunnel: which path, how fresh the WireGuard handshake is, traffic.
class TunnelSheet extends StatefulWidget {
  final BoxProfile box;
  const TunnelSheet({super.key, required this.box});
  @override
  State<TunnelSheet> createState() => _TunnelSheetState();
}

class _TunnelSheetState extends State<TunnelSheet> {
  Timer? _tick;

  @override
  void initState() {
    super.initState();
    final t = context.read<Tunnel>();
    t.refreshStats();
    _tick = Timer.periodic(const Duration(seconds: 3), (_) => t.refreshStats());
  }

  @override
  void dispose() {
    _tick?.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final t = context.watch<Tunnel>();
    final st = t.stats;
    final hs = st?.sinceHandshake;
    final fresh = hs != null && hs < const Duration(minutes: 3);
    final up = t.state == TunnelState.on;
    final color = up ? (st == null || fresh ? Colors.green : Brand.amber) : (t.state == TunnelState.connecting ? Brand.amber : Colors.red);
    final ep = t.path;
    return SafeArea(
      child: Padding(
        padding: const EdgeInsets.fromLTRB(20, 0, 20, 16),
        child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.stretch, children: [
          Row(children: [
            Pulse(color: color, size: 14),
            const SizedBox(width: 10),
            Expanded(
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Text(up ? 'Private tunnel up' : (t.state == TunnelState.connecting ? 'Finding a path…' : 'Tunnel down'),
                    style: Theme.of(context).textTheme.titleLarge?.copyWith(fontWeight: FontWeight.w700)),
                Text(up ? 'WireGuard · end-to-end encrypted' : t.message, style: Theme.of(context).textTheme.bodySmall),
              ]),
            ),
          ]),
          const SizedBox(height: 12),
          _PathLadder(box: widget.box, current: ep?.kind, connecting: t.state == TunnelState.connecting),
          const Divider(height: 24),
          _Row(Icons.route_outlined, 'Path', ep == null ? '—' : '${ep.label} · ${ep.address}'),
          _Row(Icons.timer_outlined, 'Connected', t.since == null ? '—' : ago(DateTime.now().difference(t.since!)).replaceAll(' ago', '')),
          if (t.nativeTunnel) ...[
            _Row(Icons.handshake_outlined, 'Last handshake', hs == null ? 'waiting…' : ago(hs),
                color: hs == null ? null : (fresh ? Colors.green : Brand.amber)),
            _Row(Icons.swap_vert, 'Traffic', st == null ? '—' : '↓ ${bytes(st.rx)}   ↑ ${bytes(st.tx)}'),
          ],
          _Row(Icons.autorenew, 'Path changes', '${t.reconnects}'),
          _Row(Icons.badge_outlined, 'This phone', widget.box.address),
          const SizedBox(height: 14),
          OutlinedButton.icon(
            icon: const Icon(Icons.alt_route),
            label: const Text('Look for a better path'),
            onPressed: t.state == TunnelState.connecting ? null : () => t.connect(widget.box),
          ),
        ]),
      ),
    );
  }
}

/// Office → internet → relay, with the one in use lit up.
class _PathLadder extends StatelessWidget {
  final BoxProfile box;
  final String? current;
  final bool connecting;
  const _PathLadder({required this.box, required this.current, required this.connecting});

  static const _icons = {'lan': Icons.business_outlined, 'public': Icons.public, 'relay': Icons.cell_tower};

  @override
  Widget build(BuildContext context) {
    final cs = Theme.of(context).colorScheme;
    final kinds = [for (final k in ['lan', 'public', 'relay']) if (box.endpoints.any((e) => e.kind == k)) k];
    return Row(children: [
      for (var i = 0; i < kinds.length; i++) ...[
        if (i > 0) Expanded(child: Container(height: 2, color: cs.outlineVariant)),
        Column(mainAxisSize: MainAxisSize.min, children: [
          AnimatedContainer(
            duration: const Duration(milliseconds: 300),
            padding: const EdgeInsets.all(10),
            decoration: BoxDecoration(
              shape: BoxShape.circle,
              color: kinds[i] == current ? Brand.green : cs.surfaceContainerHighest,
              boxShadow: kinds[i] == current
                  ? [BoxShadow(color: Brand.green.withValues(alpha: .4), blurRadius: 12, spreadRadius: 1)]
                  : null,
            ),
            child: Icon(_icons[kinds[i]], color: kinds[i] == current ? Colors.white : cs.onSurfaceVariant, size: 22),
          ),
          const SizedBox(height: 4),
          Text(Endpoint(kinds[i], '').label, style: Theme.of(context).textTheme.labelSmall),
        ]),
      ],
    ]);
  }
}

class _Row extends StatelessWidget {
  final IconData icon;
  final String label, value;
  final Color? color;
  const _Row(this.icon, this.label, this.value, {this.color});
  @override
  Widget build(BuildContext context) => Padding(
        padding: const EdgeInsets.symmetric(vertical: 5),
        child: Row(children: [
          Icon(icon, size: 18, color: Theme.of(context).colorScheme.outline),
          const SizedBox(width: 10),
          Text(label),
          const SizedBox(width: 12),
          Expanded(
            child: Text(value,
                textAlign: TextAlign.end,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(fontWeight: FontWeight.w600, color: color)),
          ),
        ]),
      );
}
