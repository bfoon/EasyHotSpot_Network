import 'dart:math' as math;

import 'package:flutter/material.dart';

/// EasyHotSpot look: the green tile with three Wi-Fi arcs and the amber dot (same as the box's favicon).
class Brand {
  static const green = Color(0xFF0B7A4B);
  static const greenLight = Color(0xFF11925B);
  static const greenDark = Color(0xFF064D2F);
  static const amber = Color(0xFFF2A900);
  static const version = String.fromEnvironment('EHS_VERSION', defaultValue: 'dev');
  static const build = String.fromEnvironment('EHS_BUILD', defaultValue: '0');

  static const gradient = LinearGradient(
    begin: Alignment.topLeft,
    end: Alignment.bottomRight,
    colors: [greenLight, greenDark],
  );

  static ThemeData theme(Brightness b) {
    final scheme = ColorScheme.fromSeed(seedColor: green, brightness: b, secondary: amber).copyWith(
      primary: b == Brightness.light ? green : const Color(0xFF6FD3A2),
    );
    return ThemeData(
      useMaterial3: true,
      colorScheme: scheme,
      cardTheme: CardThemeData(
        elevation: 0,
        color: scheme.surfaceContainerLow,
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(16)),
        margin: const EdgeInsets.symmetric(vertical: 5, horizontal: 2),
      ),
      appBarTheme: const AppBarTheme(centerTitle: false, scrolledUnderElevation: 1),
      snackBarTheme: const SnackBarThemeData(behavior: SnackBarBehavior.floating),
      inputDecorationTheme: InputDecorationTheme(
        border: OutlineInputBorder(borderRadius: BorderRadius.circular(12)),
      ),
    );
  }
}

/// The logo.  [tile] = the green rounded square; without it only the arcs and dot (for green backgrounds).
class Logo extends StatelessWidget {
  final double size;
  final bool tile;
  const Logo({super.key, this.size = 40, this.tile = true});

  @override
  Widget build(BuildContext context) => Semantics(
        label: 'EasyHotSpot',
        image: true,
        child: SizedBox.square(dimension: size, child: CustomPaint(painter: _LogoPainter(tile))),
      );
}

class _LogoPainter extends CustomPainter {
  final bool tile;
  _LogoPainter(this.tile);

  @override
  void paint(Canvas canvas, Size size) {
    final k = size.width / 64; // drawn on the favicon's 64 × 64 grid
    canvas.scale(k);
    if (tile) {
      final r = RRect.fromRectAndRadius(const Rect.fromLTWH(0, 0, 64, 64), const Radius.circular(14));
      canvas.drawRRect(r, Paint()..shader = Brand.gradient.createShader(const Rect.fromLTWH(0, 0, 64, 64)));
    }
    final arc = Paint()
      ..color = Colors.white
      ..style = PaintingStyle.stroke
      ..strokeWidth = 4.5
      ..strokeCap = StrokeCap.round;
    // each arc joins two points on one line, like the SVG "a r r 0 0 1 dx 0"
    void through(double x1, double x2, double y, double r) {
      final half = (x2 - x1) / 2;
      final h = math.sqrt(r * r - half * half);
      final c = Offset(x1 + half, y + h);
      final start = math.atan2(-h, -half);
      final end = math.atan2(-h, half);
      canvas.drawArc(Rect.fromCircle(center: c, radius: r), start, end - start, false, arc);
    }

    through(18, 46, 26, 20);
    through(23, 41, 32, 13);
    through(28, 36, 38, 6);
    canvas.drawCircle(const Offset(32, 45), 3.5, Paint()..color = Brand.amber);
  }

  @override
  bool shouldRepaint(_LogoPainter old) => old.tile != tile;
}

/// Logo + name, for headers and the lock screen.
class BrandMark extends StatelessWidget {
  final double size;
  final Color? color;
  final String? subtitle;
  const BrandMark({super.key, this.size = 36, this.color, this.subtitle});

  @override
  Widget build(BuildContext context) {
    final c = color ?? Theme.of(context).colorScheme.onSurface;
    return Row(mainAxisSize: MainAxisSize.min, children: [
      Logo(size: size),
      SizedBox(width: size * .3),
      Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, children: [
        Text.rich(
          TextSpan(children: [
            TextSpan(text: 'Easy', style: TextStyle(fontWeight: FontWeight.w400, color: c)),
            TextSpan(text: 'HotSpot', style: TextStyle(fontWeight: FontWeight.w800, color: c)),
          ]),
          style: TextStyle(fontSize: size * .55, letterSpacing: -.3, height: 1.1),
        ),
        if (subtitle != null)
          Text(subtitle!, style: TextStyle(fontSize: size * .3, color: c.withValues(alpha: .75), height: 1.2)),
      ]),
    ]);
  }
}

/// A small pulsing dot: green = tunnel up, amber = working, red = down.
class Pulse extends StatefulWidget {
  final Color color;
  final double size;
  const Pulse({super.key, required this.color, this.size = 10});
  @override
  State<Pulse> createState() => _PulseState();
}

class _PulseState extends State<Pulse> with SingleTickerProviderStateMixin {
  late final AnimationController _a = AnimationController(vsync: this, duration: const Duration(milliseconds: 1600))..repeat();

  @override
  void dispose() {
    _a.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => SizedBox.square(
        dimension: widget.size * 2.2,
        child: AnimatedBuilder(
          animation: _a,
          builder: (_, __) => Stack(alignment: Alignment.center, children: [
            Container(
              width: widget.size * (1 + 1.2 * _a.value),
              height: widget.size * (1 + 1.2 * _a.value),
              decoration: BoxDecoration(shape: BoxShape.circle, color: widget.color.withValues(alpha: .35 * (1 - _a.value))),
            ),
            Container(
                width: widget.size,
                height: widget.size,
                decoration: BoxDecoration(shape: BoxShape.circle, color: widget.color)),
          ]),
        ),
      );
}
