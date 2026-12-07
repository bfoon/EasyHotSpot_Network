import 'dart:math' as math;
import 'dart:ui' as ui;

import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:qr_flutter/qr_flutter.dart';
import 'package:share_plus/share_plus.dart';

import '../brand.dart';
import 'box.dart' show money, toast;

/// Vouchers just sold, as cards a customer can scan: the QR logs them straight in on the portal.
class VoucherCardsScreen extends StatefulWidget {
  final List<String> codes;
  final String plan, box, portalHost, currency;
  final double price;
  final bool qr;
  const VoucherCardsScreen({
    super.key,
    required this.codes,
    required this.plan,
    required this.price,
    required this.box,
    required this.portalHost,
    required this.currency,
    this.qr = true,
  });

  @override
  State<VoucherCardsScreen> createState() => _VoucherCardsScreenState();
}

class _VoucherCardsScreenState extends State<VoucherCardsScreen> {
  static const perImage = 6;
  late final List<GlobalKey> _keys =
      List.generate((widget.codes.length / perImage).ceil(), (_) => GlobalKey());
  bool busy = false;

  String _url(String code) => 'http://${widget.portalHost}/portal/?code=$code';

  Future<void> _shareImages() async {
    setState(() => busy = true);
    try {
      final files = <XFile>[];
      for (var i = 0; i < _keys.length; i++) {
        final ro = _keys[i].currentContext?.findRenderObject();
        if (ro is! RenderRepaintBoundary) continue;
        final img = await ro.toImage(pixelRatio: 3);
        final data = await img.toByteData(format: ui.ImageByteFormat.png);
        if (data == null) continue;
        files.add(XFile.fromData(data.buffer.asUint8List(), mimeType: 'image/png', name: 'wifi-voucher-${i + 1}.png'));
      }
      if (files.isEmpty) throw Exception('nothing to share');
      await Share.shareXFiles(files, text: _text());
    } catch (e) {
      if (mounted) toast(context, 'Could not make the picture: $e');
    }
    if (mounted) setState(() => busy = false);
  }

  String _text() {
    final c = widget.codes;
    final head = '${widget.box} Wi-Fi · ${widget.plan}';
    return c.length == 1
        ? '$head\nYour code: ${c.first}\nConnect to the Wi-Fi, then open ${_url(c.first)}'
        : '$head\nYour codes:\n${c.join('\n')}';
  }

  @override
  Widget build(BuildContext context) {
    final chunks = <List<String>>[
      for (var i = 0; i < widget.codes.length; i += perImage)
        widget.codes.sublist(i, math.min(i + perImage, widget.codes.length)),
    ];
    return Scaffold(
      appBar: AppBar(title: Text('${widget.codes.length} voucher${widget.codes.length == 1 ? '' : 's'}')),
      body: ListView(padding: const EdgeInsets.all(14), children: [
        for (var i = 0; i < chunks.length; i++)
          Padding(
            padding: const EdgeInsets.only(bottom: 14),
            child: RepaintBoundary(
              key: _keys[i],
              child: Container(
                color: const Color(0xFFF4F1EA),
                padding: const EdgeInsets.all(10),
                child: Wrap(spacing: 10, runSpacing: 10, alignment: WrapAlignment.center, children: [
                  for (final code in chunks[i]) _Card(code: code, s: widget, url: _url(code)),
                ]),
              ),
            ),
          ),
        const SizedBox(height: 80),
      ]),
      bottomNavigationBar: SafeArea(
        child: Padding(
          padding: const EdgeInsets.fromLTRB(14, 6, 14, 10),
          child: Row(children: [
            Expanded(
              child: OutlinedButton.icon(
                icon: const Icon(Icons.copy),
                label: const Text('Copy'),
                onPressed: () {
                  Clipboard.setData(ClipboardData(text: _text()));
                  toast(context, 'Copied');
                },
              ),
            ),
            const SizedBox(width: 10),
            Expanded(
              flex: 2,
              child: FilledButton.icon(
                icon: busy
                    ? const SizedBox.square(dimension: 18, child: CircularProgressIndicator(strokeWidth: 2, color: Colors.white))
                    : const Icon(Icons.share),
                label: const Text('Share as picture'),
                onPressed: busy ? null : _shareImages,
              ),
            ),
          ]),
        ),
      ),
    );
  }
}

class _Card extends StatelessWidget {
  final String code, url;
  final VoucherCardsScreen s;
  const _Card({required this.code, required this.s, required this.url});

  @override
  Widget build(BuildContext context) => Container(
        width: 300,
        decoration: BoxDecoration(
          color: Colors.white,
          borderRadius: BorderRadius.circular(18),
          boxShadow: const [BoxShadow(color: Color(0x22000000), blurRadius: 10, offset: Offset(0, 3))],
        ),
        clipBehavior: Clip.antiAlias,
        child: Column(mainAxisSize: MainAxisSize.min, children: [
          Container(
            decoration: const BoxDecoration(gradient: Brand.gradient),
            padding: const EdgeInsets.fromLTRB(14, 12, 14, 12),
            child: Row(children: [
              const Logo(size: 30, tile: false),
              const SizedBox(width: 8),
              Expanded(
                child: Text(s.box,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(color: Colors.white, fontWeight: FontWeight.w800, fontSize: 16)),
              ),
              Text(money(s.price, s.currency), style: const TextStyle(color: Brand.amber, fontWeight: FontWeight.w800)),
            ]),
          ),
          Padding(
            padding: const EdgeInsets.all(14),
            child: Row(children: [
              if (s.qr)
                QrImageView(
                  data: url,
                  size: 104,
                  padding: EdgeInsets.zero,
                  backgroundColor: Colors.white,
                  eyeStyle: const QrEyeStyle(eyeShape: QrEyeShape.square, color: Brand.greenDark),
                  dataModuleStyle: const QrDataModuleStyle(dataModuleShape: QrDataModuleShape.square, color: Colors.black),
                ),
              if (s.qr) const SizedBox(width: 14),
              Expanded(
                child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  Text(s.plan.toUpperCase(),
                      style: const TextStyle(fontSize: 11, letterSpacing: 1, color: Colors.black54, fontWeight: FontWeight.w700)),
                  const SizedBox(height: 4),
                  FittedBox(
                    fit: BoxFit.scaleDown,
                    alignment: Alignment.centerLeft,
                    child: Text(code,
                        style: const TextStyle(
                            fontSize: 28, fontWeight: FontWeight.w900, letterSpacing: 2, color: Colors.black87,
                            fontFamily: 'monospace')),
                  ),
                  const SizedBox(height: 6),
                  Text(s.qr ? 'Join the Wi-Fi, then scan or type the code' : 'Join the Wi-Fi and type the code',
                      style: const TextStyle(fontSize: 11.5, color: Colors.black54, height: 1.3)),
                ]),
              ),
            ]),
          ),
        ]),
      );
}
