import 'dart:math' as math;

import 'package:flutter/material.dart';

import '../brand.dart';

/// A small live line chart (oldest → newest, left → right) with a soft fill.
class Sparkline extends StatelessWidget {
  final List<double> values;
  final Color color;
  final double height;
  final int capacity; // points the width stands for, so a new chart fills in from the right
  const Sparkline({super.key, required this.values, this.color = Brand.green, this.height = 70, this.capacity = 40});

  @override
  Widget build(BuildContext context) => SizedBox(
        height: height,
        width: double.infinity,
        child: CustomPaint(painter: _SparkPainter(values, color, capacity)),
      );
}

class _SparkPainter extends CustomPainter {
  final List<double> v;
  final Color color;
  final int capacity;
  _SparkPainter(this.v, this.color, this.capacity);

  @override
  void paint(Canvas canvas, Size size) {
    if (v.length < 2) return;
    final top = v.reduce(math.max);
    final max = top <= 0 ? 1.0 : top * 1.15;
    final step = size.width / (capacity - 1);
    final x0 = size.width - (v.length - 1) * step;
    final line = Path();
    for (var i = 0; i < v.length; i++) {
      final p = Offset(x0 + i * step, size.height - 2 - (v[i] / max) * (size.height - 6));
      i == 0 ? line.moveTo(p.dx, p.dy) : line.lineTo(p.dx, p.dy);
    }
    final fill = Path.from(line)
      ..lineTo(size.width, size.height)
      ..lineTo(x0, size.height)
      ..close();
    canvas.drawPath(
        fill,
        Paint()
          ..shader = LinearGradient(
            begin: Alignment.topCenter,
            end: Alignment.bottomCenter,
            colors: [color.withValues(alpha: .30), color.withValues(alpha: 0)],
          ).createShader(Offset.zero & size));
    canvas.drawPath(
        line,
        Paint()
          ..color = color
          ..style = PaintingStyle.stroke
          ..strokeWidth = 2.2
          ..strokeJoin = StrokeJoin.round);
    final last = Offset(size.width, size.height - 2 - (v.last / max) * (size.height - 6));
    canvas.drawCircle(last, 3.5, Paint()..color = color);
  }

  @override
  bool shouldRepaint(_SparkPainter o) => true;
}

/// A ring gauge for 0–100 %, amber past 75, red past 90.
class Ring extends StatelessWidget {
  final double percent;
  final String label;
  final double size;
  const Ring({super.key, required this.percent, required this.label, this.size = 74});

  @override
  Widget build(BuildContext context) {
    final p = percent.clamp(0, 100).toDouble();
    final color = p >= 90 ? Colors.red : (p >= 75 ? Brand.amber : Brand.green);
    final track = Theme.of(context).colorScheme.surfaceContainerHighest;
    return Column(mainAxisSize: MainAxisSize.min, children: [
      SizedBox.square(
        dimension: size,
        child: TweenAnimationBuilder<double>(
          tween: Tween(begin: 0, end: p),
          duration: const Duration(milliseconds: 700),
          curve: Curves.easeOutCubic,
          builder: (_, value, __) => CustomPaint(
            painter: _RingPainter(value, color, track),
            child: Center(
              child: Text('${value.round()}%', style: TextStyle(fontWeight: FontWeight.w800, fontSize: size * .22)),
            ),
          ),
        ),
      ),
      const SizedBox(height: 6),
      Text(label, style: Theme.of(context).textTheme.labelMedium),
    ]);
  }
}

class _RingPainter extends CustomPainter {
  final double p;
  final Color color, track;
  _RingPainter(this.p, this.color, this.track);
  @override
  void paint(Canvas canvas, Size size) {
    final r = Rect.fromLTWH(5, 5, size.width - 10, size.height - 10);
    final base = Paint()
      ..style = PaintingStyle.stroke
      ..strokeWidth = 8
      ..strokeCap = StrokeCap.round;
    canvas.drawArc(r, math.pi * .75, math.pi * 1.5, false, base..color = track);
    canvas.drawArc(r, math.pi * .75, math.pi * 1.5 * p / 100, false, base..color = color);
  }

  @override
  bool shouldRepaint(_RingPainter o) => o.p != p || o.color != color;
}

/// Bars with labels underneath; tap a bar to see its value.
class Bars extends StatefulWidget {
  final List<double> values;
  final List<String> labels;
  final String Function(double) format;
  final double height;
  const Bars({super.key, required this.values, required this.labels, required this.format, this.height = 140});
  @override
  State<Bars> createState() => _BarsState();
}

class _BarsState extends State<Bars> {
  int? picked;

  @override
  Widget build(BuildContext context) {
    final cs = Theme.of(context).colorScheme;
    final peak = widget.values.isEmpty ? 1.0 : math.max(1.0, widget.values.reduce(math.max));
    final n = widget.values.length;
    final showEvery = n <= 10 ? 1 : (n / 7).ceil();
    final sel = picked ?? (n == 0 ? null : n - 1);
    return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
      if (sel != null)
        Text('${widget.labels[sel]} · ${widget.format(widget.values[sel])}',
            style: const TextStyle(fontWeight: FontWeight.w700)),
      const SizedBox(height: 8),
      SizedBox(
        height: widget.height,
        child: Row(crossAxisAlignment: CrossAxisAlignment.end, children: [
          for (var i = 0; i < n; i++)
            Expanded(
              child: GestureDetector(
                behavior: HitTestBehavior.opaque,
                onTap: () => setState(() => picked = i),
                child: Align(
                  alignment: Alignment.bottomCenter,
                  child: AnimatedContainer(
                    duration: const Duration(milliseconds: 400),
                    curve: Curves.easeOutCubic,
                    margin: EdgeInsets.symmetric(horizontal: n > 40 ? .5 : 2),
                    height: 3 + (widget.height - 3) * widget.values[i] / peak,
                    decoration: BoxDecoration(
                      color: i == sel ? Brand.amber : Brand.green.withValues(alpha: .85),
                      borderRadius: const BorderRadius.vertical(top: Radius.circular(4)),
                    ),
                  ),
                ),
              ),
            ),
        ]),
      ),
      const SizedBox(height: 4),
      Row(children: [
        for (var i = 0; i < n; i++)
          Expanded(
            // the day names select their bar too — easier to hit than a thin bar
            child: GestureDetector(
              behavior: HitTestBehavior.opaque,
              onTap: () => setState(() => picked = i),
              child: Text(i % showEvery == 0 ? widget.labels[i] : '',
                  textAlign: TextAlign.center,
                  maxLines: 1,
                  overflow: TextOverflow.clip,
                  style: TextStyle(fontSize: 10, color: i == sel ? cs.onSurface : cs.onSurfaceVariant)),
            ),
          ),
      ]),
    ]);
  }
}
