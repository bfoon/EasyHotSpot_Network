import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import '../brand.dart';
import '../main.dart';
import '../models.dart';
import '../store.dart';
import '../tunnel.dart';
import 'box.dart';
import 'pair.dart';
import 'settings.dart';

/// Every box this phone manages — an installer or ISP can have many.
class BoxesScreen extends StatelessWidget {
  const BoxesScreen({super.key});

  /// Before Android's own "Connection request" dialog: say why, once.
  Future<bool> _explainVpn(BuildContext context) async {
    final prefs = Prefs();
    if (await prefs.vpnExplained()) return true;
    if (!context.mounted) return false;
    final ok = await showDialog<bool>(
      context: context,
      builder: (c) => AlertDialog(
        icon: const Icon(Icons.vpn_lock_outlined, size: 36),
        title: const Text('A private tunnel to your box'),
        content: const Text('EasyHotSpot reaches your box through its own WireGuard tunnel, from the office or '
            'from anywhere.\n\nAndroid will ask you to allow a VPN connection. Only traffic for your box goes '
            'through it — WhatsApp, browsing and everything else stay as they are.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('Not now')),
          FilledButton(onPressed: () => Navigator.pop(c, true), child: const Text('Continue')),
        ],
      ),
    );
    if (ok == true) await prefs.setVpnExplained();
    return ok == true;
  }

  Future<void> _open(BuildContext context, BoxProfile b) async {
    final t = context.read<Tunnel>();
    final boxes = context.read<Boxes>();
    if (t.state == TunnelState.connecting) return;
    if (t.nativeTunnel && !await _explainVpn(context)) return;
    if (!context.mounted) return;
    showDialog(context: context, barrierDismissible: false, builder: (_) => _Connecting(box: b));
    final ok = await t.connect(b);
    if (!context.mounted) return;
    Navigator.of(context).pop();
    if (ok) {
      await boxes.touch();
      if (!context.mounted) return;
      await Navigator.of(context).push(MaterialPageRoute(builder: (_) => BoxScreen(box: b)));
      await t.disconnect();
    } else {
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(
        content: Text(t.message),
        duration: const Duration(seconds: 8),
        action: SnackBarAction(
          label: t.errorCode == 'VPN_NOT_AUTHORIZED' ? 'Allow' : 'Retry',
          onPressed: () => _open(context, b),
        ),
      ));
    }
  }

  Future<void> _add(BuildContext context) async {
    final boxes = context.read<Boxes>();
    final b = await Navigator.of(context).push<BoxProfile>(MaterialPageRoute(builder: (_) => const PairScreen()));
    if (b == null) return;
    final again = boxes.items.any((x) => x.id == b.id);
    await boxes.add(b);
    if (context.mounted) {
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(
        content: Text(again ? '${b.name} paired again — new keys saved' : '${b.name} added. Tap it to connect.'),
      ));
    }
  }

  Future<void> _forget(BuildContext context, BoxProfile b) async {
    final boxes = context.read<Boxes>();
    final ok = await showDialog<bool>(
        context: context,
        builder: (c) => AlertDialog(
              icon: const Icon(Icons.link_off),
              title: Text('Forget ${b.name}?'),
              content: const Text('Its keys are deleted from this phone. Revoke the phone on the box too: '
                  'System → Phone app & tunnel.'),
              actions: [
                TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('Cancel')),
                FilledButton(onPressed: () => Navigator.pop(c, true), child: const Text('Forget')),
              ],
            ));
    if (ok == true) await boxes.remove(b);
  }

  @override
  Widget build(BuildContext context) {
    final boxes = context.watch<Boxes>();
    return Scaffold(
      floatingActionButton: boxes.items.isEmpty
          ? null
          : FloatingActionButton.extended(
              icon: const Icon(Icons.qr_code_scanner),
              label: const Text('Add a box'),
              onPressed: () => _add(context),
            ),
      body: CustomScrollView(slivers: [
        SliverAppBar(
          pinned: true,
          expandedHeight: 150,
          foregroundColor: Colors.white,
          backgroundColor: Brand.green,
          actions: [
            IconButton(
              tooltip: 'Settings',
              icon: const Icon(Icons.settings_outlined),
              onPressed: () =>
                  Navigator.of(context).push(MaterialPageRoute(builder: (_) => const SettingsScreen())),
            ),
          ],
          title: const Row(mainAxisSize: MainAxisSize.min, children: [
            Logo(size: 30, tile: false),
            SizedBox(width: 8),
            Text('EasyHotSpot', style: TextStyle(fontWeight: FontWeight.w800)),
          ]),
          flexibleSpace: FlexibleSpaceBar(
            background: Container(
              decoration: const BoxDecoration(gradient: Brand.gradient),
              alignment: Alignment.bottomLeft,
              padding: const EdgeInsets.fromLTRB(20, 0, 20, 18),
              child: SafeArea(
                child: Text(
                  !boxes.loaded
                      ? ''
                      : boxes.items.isEmpty
                          ? 'Your hotspot, in your pocket'
                          : '${boxes.items.length} box${boxes.items.length == 1 ? '' : 'es'} · private tunnel',
                  style: TextStyle(color: Colors.white.withValues(alpha: .85), fontSize: 15),
                ),
              ),
            ),
          ),
        ),
        if (!boxes.loaded)
          const SliverFillRemaining(child: Center(child: CircularProgressIndicator()))
        else if (boxes.items.isEmpty)
          SliverFillRemaining(hasScrollBody: false, child: _Empty(onAdd: () => _add(context)))
        else
          SliverPadding(
            padding: const EdgeInsets.fromLTRB(12, 12, 12, 96),
            sliver: SliverList.list(children: [
              for (final b in boxes.items)
                Card(
                  clipBehavior: Clip.antiAlias,
                  child: InkWell(
                    onTap: () => _open(context, b),
                    child: Padding(
                      padding: const EdgeInsets.fromLTRB(14, 14, 4, 14),
                      child: Row(children: [
                        const Logo(size: 46),
                        const SizedBox(width: 14),
                        Expanded(
                          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                            Text(b.name, style: const TextStyle(fontSize: 17, fontWeight: FontWeight.w700)),
                            const SizedBox(height: 4),
                            Wrap(spacing: 6, runSpacing: 4, children: [
                              _Tag(b.canChange ? 'Full control' : 'View only',
                                  icon: b.canChange ? Icons.admin_panel_settings_outlined : Icons.visibility_outlined),
                              if (b.lastPath.isNotEmpty)
                                _Tag('Last via ${Endpoint(b.lastPath, '').label.toLowerCase()}', icon: Icons.route_outlined),
                            ]),
                          ]),
                        ),
                        PopupMenuButton<String>(
                          onSelected: (v) {
                            if (v == 'remove') _forget(context, b);
                          },
                          itemBuilder: (_) => const [
                            PopupMenuItem(
                                value: 'remove',
                                child: ListTile(leading: Icon(Icons.link_off), title: Text('Forget this box'))),
                          ],
                        ),
                      ]),
                    ),
                  ),
                ),
            ]),
          ),
      ]),
    );
  }
}

class _Tag extends StatelessWidget {
  final String text;
  final IconData icon;
  const _Tag(this.text, {required this.icon});
  @override
  Widget build(BuildContext context) {
    final cs = Theme.of(context).colorScheme;
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
      decoration: BoxDecoration(color: cs.secondaryContainer, borderRadius: BorderRadius.circular(20)),
      child: Row(mainAxisSize: MainAxisSize.min, children: [
        Icon(icon, size: 13, color: cs.onSecondaryContainer),
        const SizedBox(width: 4),
        Text(text, style: TextStyle(fontSize: 12, color: cs.onSecondaryContainer)),
      ]),
    );
  }
}

/// Shows each path as it is tried — office network, internet, relay.
class _Connecting extends StatelessWidget {
  final BoxProfile box;
  const _Connecting({required this.box});
  @override
  Widget build(BuildContext context) {
    final t = context.watch<Tunnel>();
    return PopScope(
      canPop: false,
      child: AlertDialog(
        icon: const Pulse(color: Brand.amber, size: 14),
        title: Text('Connecting to ${box.name}'),
        content: Column(mainAxisSize: MainAxisSize.min, children: [
          Text(t.message.isEmpty ? 'Opening the private tunnel…' : t.message, textAlign: TextAlign.center),
          const SizedBox(height: 16),
          const LinearProgressIndicator(),
        ]),
      ),
    );
  }
}

class _Empty extends StatelessWidget {
  final VoidCallback onAdd;
  const _Empty({required this.onAdd});
  @override
  Widget build(BuildContext context) {
    final tt = Theme.of(context).textTheme;
    return Padding(
      padding: const EdgeInsets.all(28),
      child: Column(mainAxisAlignment: MainAxisAlignment.center, children: [
        const Logo(size: 96),
        const SizedBox(height: 20),
        Text('Add your first box', style: tt.headlineSmall?.copyWith(fontWeight: FontWeight.w700)),
        const SizedBox(height: 18),
        const _Step(n: 1, text: 'On the box, open System → Phone app & tunnel'),
        const _Step(n: 2, text: 'Tap “Pair a phone” — a QR code appears'),
        const _Step(n: 3, text: 'Tap the button below and point the camera at it'),
        const SizedBox(height: 24),
        FilledButton.icon(
          style: FilledButton.styleFrom(padding: const EdgeInsets.symmetric(horizontal: 28, vertical: 16)),
          icon: const Icon(Icons.qr_code_scanner),
          label: const Text('Scan the pairing code'),
          onPressed: onAdd,
        ),
      ]),
    );
  }
}

class _Step extends StatelessWidget {
  final int n;
  final String text;
  const _Step({required this.n, required this.text});
  @override
  Widget build(BuildContext context) => Padding(
        padding: const EdgeInsets.symmetric(vertical: 5),
        child: Row(children: [
          CircleAvatar(
            radius: 13,
            backgroundColor: Brand.amber,
            child: Text('$n', style: const TextStyle(color: Colors.black, fontWeight: FontWeight.w700, fontSize: 13)),
          ),
          const SizedBox(width: 12),
          Expanded(child: Text(text)),
        ]),
      );
}
