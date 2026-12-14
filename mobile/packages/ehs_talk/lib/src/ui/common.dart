import 'package:flutter/material.dart';
import 'package:intl/intl.dart';

const talkGreen = Color(0xFF0B7A4B);
const talkGreen2 = Color(0xFF0E9A5E);
const talkDark = Color(0xFF0B3D2C);
const talkMe = Color(0xFFD9FDD3);
const talkChatBg = Color(0xFFEFEAE2);

String initials(String name, String number) {
  final n = name.trim();
  if (n.isEmpty) return number.length > 2 ? number.substring(number.length - 2) : number;
  final p = n.split(RegExp(r'\s+'));
  return (p.first[0] + (p.length > 1 ? p.last[0] : '')).toUpperCase();
}

Color colorFor(String s) {
  var h = 0;
  for (final c in s.codeUnits) {
    h = (h * 31 + c) & 0x7fffffff;
  }
  return HSLColor.fromAHSL(1, (h % 360).toDouble(), .45, .45).toColor();
}

String pretty(String n) => (n.length == 6 || n.length == 5) ? '${n.substring(0, 2)} ${n.substring(2)}' : n;

String mmss(num s) {
  final t = s.round().clamp(0, 1 << 30);
  return '${t ~/ 60}:${(t % 60).toString().padLeft(2, '0')}';
}

String when(DateTime d) {
  final now = DateTime.now();
  if (d.year == now.year && d.month == now.month && d.day == now.day) return DateFormat.Hm().format(d);
  final y = now.subtract(const Duration(days: 1));
  if (d.year == y.year && d.month == y.month && d.day == y.day) return 'Yesterday';
  return DateFormat('d MMM').format(d);
}

class TalkAvatar extends StatelessWidget {
  final String name, number;
  final double size;
  final IconData? icon;
  const TalkAvatar({super.key, required this.name, required this.number, this.size = 44, this.icon});
  @override
  Widget build(BuildContext context) => CircleAvatar(
        radius: size / 2,
        backgroundColor: icon != null ? talkGreen : colorFor(number.isEmpty ? name : number),
        child: icon != null
            ? Icon(icon, color: Colors.white, size: size * .5)
            : Text(initials(name, number),
                style: TextStyle(color: Colors.white, fontWeight: FontWeight.w700, fontSize: size * .36)),
      );
}

void talkToast(BuildContext context, String text) {
  if (!context.mounted) return;
  ScaffoldMessenger.of(context)
    ..hideCurrentSnackBar()
    ..showSnackBar(SnackBar(content: Text(text)));
}
