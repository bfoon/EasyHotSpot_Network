import 'package:flutter/material.dart';
import 'package:mobile_scanner/mobile_scanner.dart';

import '../models.dart';

/// Scan the pairing QR from the box (or paste its text).
class PairScreen extends StatefulWidget {
  const PairScreen({super.key});
  @override
  State<PairScreen> createState() => _PairScreenState();
}

class _PairScreenState extends State<PairScreen> {
  bool _done = false;
  final _paste = TextEditingController();

  void _use(String text) {
    if (_done) return;
    try {
      final b = BoxProfile.fromPairing(text);
      _done = true;
      Navigator.of(context).pop(b);
    } on FormatException catch (e) {
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(e.message)));
    } catch (_) {
      ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('That code could not be read.')));
    }
  }

  @override
  Widget build(BuildContext context) => Scaffold(
        appBar: AppBar(title: const Text('Add a box')),
        body: Column(children: [
          Expanded(
            child: MobileScanner(onDetect: (capture) {
              for (final c in capture.barcodes) {
                final v = c.rawValue;
                if (v != null && v.startsWith('ehslink:')) {
                  _use(v);
                  return;
                }
              }
            }),
          ),
          Padding(
            padding: const EdgeInsets.all(12),
            child: Row(children: [
              Expanded(
                child: TextField(
                    controller: _paste,
                    decoration: const InputDecoration(labelText: 'Or paste the code', border: OutlineInputBorder())),
              ),
              const SizedBox(width: 8),
              FilledButton(onPressed: () => _use(_paste.text), child: const Text('Add')),
            ]),
          ),
        ]),
      );
}
