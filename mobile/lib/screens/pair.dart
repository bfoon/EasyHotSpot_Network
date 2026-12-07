import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:image_picker/image_picker.dart';
import 'package:mobile_scanner/mobile_scanner.dart';
import 'package:permission_handler/permission_handler.dart' show openAppSettings;

import '../brand.dart';
import '../models.dart';

/// Add a box: point the camera at the pairing QR on the box (System → Phone app & tunnel → Pair a phone).
/// No camera, or it is broken?  Read the code from a screenshot, or paste it.
class PairScreen extends StatefulWidget {
  const PairScreen({super.key});
  @override
  State<PairScreen> createState() => _PairScreenState();
}

class _PairScreenState extends State<PairScreen> with WidgetsBindingObserver, SingleTickerProviderStateMixin {
  final _cam = MobileScannerController(
    formats: const [BarcodeFormat.qrCode],
    detectionSpeed: DetectionSpeed.noDuplicates,
    autoZoom: true,
  );
  late final AnimationController _sweep =
      AnimationController(vsync: this, duration: const Duration(milliseconds: 2200))..repeat(reverse: true);

  bool _handling = false; // a code is being shown for confirmation
  String _lastBad = '';
  String _hint = 'Point at the code on the box';

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _sweep.dispose();
    _cam.dispose();
    super.dispose();
  }

  // Back from the phone's settings after allowing the camera: start again.
  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed && _cam.value.error != null && !_handling) _restart();
  }

  Future<void> _restart() async {
    try {
      await _cam.stop();
    } catch (_) {}
    try {
      await _cam.start();
    } catch (_) {}
  }

  // ───────────────────────────── reading codes
  void _onDetect(BarcodeCapture capture) {
    for (final c in capture.barcodes) {
      final v = c.rawValue;
      if (v != null && v.isNotEmpty) {
        _take(v, fromCamera: true);
        return;
      }
    }
  }

  Future<void> _take(String text, {bool fromCamera = false}) async {
    if (_handling || !mounted) return;
    final t = text.trim();
    BoxProfile? box;
    String? problem;
    if (t.startsWith('[Interface]')) {
      problem = 'That is the code for the WireGuard app. In this app, scan the EasyHotSpot code next to it.';
    } else {
      try {
        box = BoxProfile.fromPairing(t);
      } on FormatException catch (e) {
        problem = e.message;
      } catch (_) {
        problem = 'That code could not be read. Make a new one on the box and try again.';
      }
    }
    if (box == null) {
      if (fromCamera && t == _lastBad) return; // don't repeat the same message for every frame
      _lastBad = t;
      HapticFeedback.heavyImpact();
      setState(() => _hint = problem ?? 'Not an EasyHotSpot code');
      return;
    }
    _handling = true;
    HapticFeedback.mediumImpact();
    try {
      await _cam.stop();
    } catch (_) {}
    if (!mounted) return;
    final ok = await showModalBottomSheet<bool>(
      context: context,
      isScrollControlled: true,
      showDragHandle: true,
      builder: (_) => _Confirm(box: box!),
    );
    if (!mounted) return;
    if (ok == true) {
      Navigator.of(context).pop(box);
      return;
    }
    _handling = false;
    _lastBad = '';
    setState(() => _hint = 'Point at the code on the box');
    _restart();
  }

  Future<void> _fromPhoto() async {
    try {
      final img = await ImagePicker().pickImage(source: ImageSource.gallery);
      if (img == null) return;
      final r = await _cam.analyzeImage(img.path, formats: const [BarcodeFormat.qrCode]);
      final v = r?.barcodes.map((b) => b.rawValue).whereType<String>().firstOrNull;
      if (!mounted) return;
      if (v == null) {
        setState(() => _hint = 'No QR code found in that picture. Crop it closer and try again.');
        return;
      }
      _take(v);
    } catch (e) {
      if (mounted) setState(() => _hint = 'Could not read that picture.');
    }
  }

  Future<void> _paste() async {
    final clip = (await Clipboard.getData(Clipboard.kTextPlain))?.text?.trim() ?? '';
    if (!mounted) return;
    if (clip.startsWith('ehslink:')) {
      _take(clip); // the code is already on the clipboard: no typing
      return;
    }
    final ctl = TextEditingController();
    final v = await showDialog<String>(
      context: context,
      builder: (c) => AlertDialog(
        title: const Text('Paste the pairing code'),
        content: TextField(
          controller: ctl,
          autofocus: true,
          maxLines: 4,
          minLines: 2,
          decoration: const InputDecoration(hintText: 'ehslink:…'),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(c), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(c, ctl.text), child: const Text('Use code')),
        ],
      ),
    );
    if (v != null && v.trim().isNotEmpty) _take(v);
  }

  // ───────────────────────────── screen
  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: Colors.black,
      extendBodyBehindAppBar: true,
      appBar: AppBar(
        backgroundColor: Colors.transparent,
        foregroundColor: Colors.white,
        systemOverlayStyle: SystemUiOverlayStyle.light,
        title: const Text('Add a box'),
        actions: [
          ValueListenableBuilder<MobileScannerState>(
            valueListenable: _cam,
            builder: (_, s, __) {
              if (!s.isRunning || s.torchState == TorchState.unavailable) return const SizedBox.shrink();
              final on = s.torchState == TorchState.on;
              return IconButton(
                tooltip: on ? 'Light off' : 'Light on',
                icon: Icon(on ? Icons.flashlight_on : Icons.flashlight_off, color: on ? Brand.amber : Colors.white),
                onPressed: () => _cam.toggleTorch(),
              );
            },
          ),
          ValueListenableBuilder<MobileScannerState>(
            valueListenable: _cam,
            builder: (_, s, __) => (s.availableCameras ?? 2) > 1 && s.isRunning
                ? IconButton(
                    tooltip: 'Other camera',
                    icon: const Icon(Icons.cameraswitch_outlined),
                    onPressed: () => _cam.switchCamera(),
                  )
                : const SizedBox.shrink(),
          ),
        ],
      ),
      body: LayoutBuilder(builder: (context, box) {
        final side = (box.maxWidth * .72).clamp(180.0, 320.0).toDouble();
        final window = Rect.fromCenter(
          center: Offset(box.maxWidth / 2, box.maxHeight * .42),
          width: side,
          height: side,
        );
        return Stack(children: [
          Positioned.fill(
            child: MobileScanner(
              controller: _cam,
              scanWindow: window,
              onDetect: _onDetect,
              placeholderBuilder: (_) => const _Starting(),
              errorBuilder: (_, e) => _CameraProblem(
                error: e,
                onRetry: _restart,
                onPhoto: _fromPhoto,
                onPaste: _paste,
              ),
            ),
          ),
          ValueListenableBuilder<MobileScannerState>(
            valueListenable: _cam,
            builder: (_, s, __) => s.error != null
                ? const SizedBox.shrink()
                : Positioned.fill(
                    child: IgnorePointer(
                      child: AnimatedBuilder(
                        animation: _sweep,
                        builder: (_, __) => CustomPaint(painter: _Viewfinder(window, _sweep.value)),
                      ),
                    ),
                  ),
          ),
          ValueListenableBuilder<MobileScannerState>(
            valueListenable: _cam,
            builder: (_, s, __) => s.error != null
                ? const SizedBox.shrink()
                : Positioned(
                    left: 24,
                    right: 24,
                    top: window.bottom + 22,
                    child: AnimatedSwitcher(
                      duration: const Duration(milliseconds: 250),
                      child: Text(
                        _hint,
                        key: ValueKey(_hint),
                        textAlign: TextAlign.center,
                        style: const TextStyle(color: Colors.white, fontSize: 16, fontWeight: FontWeight.w600, height: 1.3),
                      ),
                    ),
                  ),
          ),
          Positioned(
            left: 0,
            right: 0,
            bottom: 0,
            child: _BottomBar(onPhoto: _fromPhoto, onPaste: _paste),
          ),
        ]);
      }),
    );
  }
}

/// Dims everything except the square, draws the corners and a scanning line.
class _Viewfinder extends CustomPainter {
  final Rect w;
  final double t;
  _Viewfinder(this.w, this.t);

  @override
  void paint(Canvas canvas, Size size) {
    final hole = RRect.fromRectAndRadius(w, const Radius.circular(22));
    final shade = Path()
      ..addRect(Offset.zero & size)
      ..addRRect(hole)
      ..fillType = PathFillType.evenOdd;
    canvas.drawPath(shade, Paint()..color = Colors.black.withValues(alpha: .55));

    final corner = Paint()
      ..color = Colors.white
      ..style = PaintingStyle.stroke
      ..strokeWidth = 5
      ..strokeCap = StrokeCap.round;
    const len = 34.0, r = 22.0;
    for (final c in [
      [w.left, w.top, 1.0, 1.0],
      [w.right, w.top, -1.0, 1.0],
      [w.left, w.bottom, 1.0, -1.0],
      [w.right, w.bottom, -1.0, -1.0],
    ]) {
      final x = c[0], y = c[1], dx = c[2], dy = c[3];
      final p = Path()
        ..moveTo(x, y + dy * len)
        ..lineTo(x, y + dy * r)
        ..quadraticBezierTo(x, y, x + dx * r, y)
        ..lineTo(x + dx * len, y);
      canvas.drawPath(p, corner);
    }

    final y = w.top + 18 + (w.height - 36) * t;
    final line = Rect.fromLTWH(w.left + 18, y - 1.5, w.width - 36, 3);
    canvas.drawRRect(
      RRect.fromRectAndRadius(line, const Radius.circular(2)),
      Paint()
        ..shader = LinearGradient(colors: [
          Brand.amber.withValues(alpha: 0),
          Brand.amber,
          Brand.amber.withValues(alpha: 0),
        ]).createShader(line),
    );
    // a soft glow trailing the line
    final glow = Rect.fromLTWH(w.left + 18, y - 26, w.width - 36, 26);
    canvas.drawRect(
      glow,
      Paint()
        ..shader = LinearGradient(
          begin: Alignment.bottomCenter,
          end: Alignment.topCenter,
          colors: [Brand.amber.withValues(alpha: .18), Brand.amber.withValues(alpha: 0)],
        ).createShader(glow),
    );
  }

  @override
  bool shouldRepaint(_Viewfinder o) => o.t != t || o.w != w;
}

class _BottomBar extends StatelessWidget {
  final VoidCallback onPhoto, onPaste;
  const _BottomBar({required this.onPhoto, required this.onPaste});

  @override
  Widget build(BuildContext context) => Container(
        decoration: const BoxDecoration(
          gradient: LinearGradient(
            begin: Alignment.topCenter,
            end: Alignment.bottomCenter,
            colors: [Colors.transparent, Colors.black87],
          ),
        ),
        padding: const EdgeInsets.fromLTRB(20, 36, 20, 16),
        child: SafeArea(
          top: false,
          child: Column(mainAxisSize: MainAxisSize.min, children: [
            Text('On the box: System → Phone app & tunnel → Pair a phone',
                textAlign: TextAlign.center, style: TextStyle(color: Colors.white.withValues(alpha: .75), fontSize: 13)),
            const SizedBox(height: 14),
            Row(children: [
              Expanded(
                child: OutlinedButton.icon(
                  style: OutlinedButton.styleFrom(
                      foregroundColor: Colors.white,
                      side: const BorderSide(color: Colors.white54),
                      padding: const EdgeInsets.symmetric(vertical: 14)),
                  icon: const Icon(Icons.photo_library_outlined),
                  label: const Text('From a photo'),
                  onPressed: onPhoto,
                ),
              ),
              const SizedBox(width: 12),
              Expanded(
                child: OutlinedButton.icon(
                  style: OutlinedButton.styleFrom(
                      foregroundColor: Colors.white,
                      side: const BorderSide(color: Colors.white54),
                      padding: const EdgeInsets.symmetric(vertical: 14)),
                  icon: const Icon(Icons.content_paste),
                  label: const Text('Paste code'),
                  onPressed: onPaste,
                ),
              ),
            ]),
          ]),
        ),
      );
}

class _Starting extends StatelessWidget {
  const _Starting();
  @override
  Widget build(BuildContext context) => const ColoredBox(
        color: Colors.black,
        child: Center(
          child: Column(mainAxisSize: MainAxisSize.min, children: [
            SizedBox.square(dimension: 28, child: CircularProgressIndicator(color: Colors.white, strokeWidth: 2.5)),
            SizedBox(height: 14),
            Text('Starting the camera…', style: TextStyle(color: Colors.white70)),
          ]),
        ),
      );
}

/// What to do when the camera can't start — never just a black screen.
class _CameraProblem extends StatelessWidget {
  final MobileScannerException error;
  final VoidCallback onRetry, onPhoto, onPaste;
  const _CameraProblem({required this.error, required this.onRetry, required this.onPhoto, required this.onPaste});

  @override
  Widget build(BuildContext context) {
    final denied = error.errorCode == MobileScannerErrorCode.permissionDenied;
    final unsupported = error.errorCode == MobileScannerErrorCode.unsupported;
    final detail = error.errorDetails?.message;
    return Container(
      decoration: const BoxDecoration(gradient: Brand.gradient),
      padding: const EdgeInsets.fromLTRB(28, 100, 28, 160),
      child: Center(
        child: Column(mainAxisSize: MainAxisSize.min, children: [
          Icon(denied ? Icons.no_photography_outlined : Icons.videocam_off_outlined, size: 64, color: Colors.white),
          const SizedBox(height: 16),
          Text(
            denied
                ? 'Camera is off for EasyHotSpot'
                : unsupported
                    ? 'This phone has no camera the app can use'
                    : 'The camera did not start',
            textAlign: TextAlign.center,
            style: const TextStyle(color: Colors.white, fontSize: 20, fontWeight: FontWeight.w700),
          ),
          const SizedBox(height: 8),
          Text(
            denied
                ? 'Allow the camera in the phone\'s settings to scan the code — or read it from a screenshot, or paste it.'
                : 'You can still add the box from a screenshot of the code, or by pasting it.'
                    '${detail != null && detail.isNotEmpty ? '\n\n($detail)' : ''}',
            textAlign: TextAlign.center,
            style: TextStyle(color: Colors.white.withValues(alpha: .85)),
          ),
          const SizedBox(height: 20),
          if (denied)
            FilledButton.icon(
              style: FilledButton.styleFrom(backgroundColor: Colors.white, foregroundColor: Brand.greenDark),
              icon: const Icon(Icons.settings),
              label: const Text('Open settings'),
              onPressed: () => openAppSettings(),
            ),
          if (!unsupported)
            TextButton(
              style: TextButton.styleFrom(foregroundColor: Colors.white),
              onPressed: onRetry,
              child: const Text('Try the camera again'),
            ),
        ]),
      ),
    );
  }
}

/// "You are about to add …" — shows what the code gives this phone before anything is saved.
class _Confirm extends StatelessWidget {
  final BoxProfile box;
  const _Confirm({required this.box});

  @override
  Widget build(BuildContext context) {
    final cs = Theme.of(context).colorScheme;
    return SafeArea(
      child: Padding(
        padding: const EdgeInsets.fromLTRB(24, 0, 24, 20),
        child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.stretch, children: [
          Row(children: [
            const Logo(size: 52),
            const SizedBox(width: 14),
            Expanded(
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Text(box.name, style: Theme.of(context).textTheme.titleLarge?.copyWith(fontWeight: FontWeight.w700)),
                Text(box.id, style: Theme.of(context).textTheme.bodySmall),
              ]),
            ),
          ]),
          const SizedBox(height: 18),
          _Line(
            icon: box.canChange ? Icons.admin_panel_settings_outlined : Icons.visibility_outlined,
            title: box.canChange ? 'Full control' : 'View only',
            sub: box.canChange ? 'Sell vouchers, disconnect clients, apply, reboot' : 'See sales, clients and alerts',
          ),
          _Line(
            icon: Icons.route_outlined,
            title: 'Reachable by ${box.endpoints.map((e) => e.label.toLowerCase()).join(', ')}',
            sub: 'The app picks the path that works, wherever you are',
          ),
          _Line(
            icon: Icons.lock_outline,
            title: 'Private WireGuard tunnel',
            sub: 'This phone gets its own key (${box.address}); it stays on this phone',
          ),
          const SizedBox(height: 18),
          FilledButton.icon(
            style: FilledButton.styleFrom(padding: const EdgeInsets.symmetric(vertical: 14)),
            icon: const Icon(Icons.add_link),
            label: Text('Add ${box.name}'),
            onPressed: () => Navigator.pop(context, true),
          ),
          const SizedBox(height: 6),
          TextButton(
            onPressed: () => Navigator.pop(context, false),
            child: Text('Scan again', style: TextStyle(color: cs.onSurfaceVariant)),
          ),
        ]),
      ),
    );
  }
}

class _Line extends StatelessWidget {
  final IconData icon;
  final String title, sub;
  const _Line({required this.icon, required this.title, required this.sub});
  @override
  Widget build(BuildContext context) => ListTile(
        contentPadding: EdgeInsets.zero,
        leading: CircleAvatar(
          backgroundColor: Theme.of(context).colorScheme.primaryContainer,
          child: Icon(icon, color: Theme.of(context).colorScheme.onPrimaryContainer),
        ),
        title: Text(title),
        subtitle: Text(sub),
      );
}
