import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import '../main.dart';
import '../models.dart';
import '../tunnel.dart';
import 'box.dart';
import 'pair.dart';

/// Every box this phone manages — an installer or ISP can have many.
class BoxesScreen extends StatelessWidget {
  const BoxesScreen({super.key});

  Future<void> _open(BuildContext context, BoxProfile b) async {
    final t = context.read<Tunnel>();
    final boxes = context.read<Boxes>();
    showDialog(context: context, barrierDismissible: false, builder: (_) => const _Connecting());
    final ok = await t.connect(b);
    if (!context.mounted) return;
    Navigator.of(context).pop();
    if (ok) {
      await boxes.touch();
      await Navigator.of(context).push(MaterialPageRoute(builder: (_) => BoxScreen(box: b)));
      await t.disconnect();
    } else {
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(t.message)));
    }
  }

  @override
  Widget build(BuildContext context) {
    final boxes = context.watch<Boxes>();
    return Scaffold(
      appBar: AppBar(title: const Text('EasyHotSpot')),
      floatingActionButton: FloatingActionButton.extended(
        icon: const Icon(Icons.qr_code_scanner),
        label: const Text('Add a box'),
        onPressed: () async {
          final b = await Navigator.of(context).push<BoxProfile>(MaterialPageRoute(builder: (_) => const PairScreen()));
          if (b != null) await boxes.add(b);
        },
      ),
      body: !boxes.loaded
          ? const Center(child: CircularProgressIndicator())
          : boxes.items.isEmpty
              ? const _Empty()
              : ListView(padding: const EdgeInsets.all(12), children: [
                  for (final b in boxes.items)
                    Card(
                      child: ListTile(
                        leading: const CircleAvatar(child: Icon(Icons.router)),
                        title: Text(b.name),
                        subtitle: Text('${b.gateway} · ${b.canChange ? 'full control' : 'view only'}'
                            '${b.lastPath.isNotEmpty ? ' · last via ${b.lastPath}' : ''}'),
                        trailing: PopupMenuButton<String>(
                          onSelected: (v) async {
                            if (v == 'remove') {
                              final ok = await showDialog<bool>(
                                  context: context,
                                  builder: (c) => AlertDialog(
                                        title: Text('Forget ${b.name}?'),
                                        content: const Text('Its keys are deleted from this phone. Revoke it on the box too.'),
                                        actions: [
                                          TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('Cancel')),
                                          FilledButton(onPressed: () => Navigator.pop(c, true), child: const Text('Forget')),
                                        ],
                                      ));
                              if (ok == true) await boxes.remove(b);
                            }
                          },
                          itemBuilder: (_) => const [PopupMenuItem(value: 'remove', child: Text('Forget this box'))],
                        ),
                        onTap: () => _open(context, b),
                      ),
                    ),
                ]),
    );
  }
}

class _Connecting extends StatelessWidget {
  const _Connecting();
  @override
  Widget build(BuildContext context) {
    final t = context.watch<Tunnel>();
    return AlertDialog(
      content: Row(children: [
        const CircularProgressIndicator(),
        const SizedBox(width: 18),
        Expanded(child: Text(t.message.isEmpty ? 'Connecting…' : t.message)),
      ]),
    );
  }
}

class _Empty extends StatelessWidget {
  const _Empty();
  @override
  Widget build(BuildContext context) => Center(
        child: Padding(
          padding: const EdgeInsets.all(32),
          child: Column(mainAxisSize: MainAxisSize.min, children: [
            Icon(Icons.wifi_tethering, size: 72, color: Theme.of(context).colorScheme.primary),
            const SizedBox(height: 16),
            const Text('No box yet', style: TextStyle(fontSize: 20, fontWeight: FontWeight.w600)),
            const SizedBox(height: 8),
            const Text('On the box: System → Phone app & tunnel → Pair a phone. Then tap “Add a box” and scan the code.',
                textAlign: TextAlign.center),
          ]),
        ),
      );
}
