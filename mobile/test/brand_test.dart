import 'package:easyhotspot_app/brand.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  testWidgets('logo and brand mark draw in light and dark themes', (t) async {
    for (final b in Brightness.values) {
      await t.pumpWidget(MaterialApp(
        theme: Brand.theme(b),
        home: const Scaffold(
          body: Column(children: [
            Logo(size: 64),
            Logo(size: 24, tile: false),
            BrandMark(size: 40, subtitle: 'Version test'),
            Pulse(color: Brand.amber),
          ]),
        ),
      ));
      await t.pump(const Duration(milliseconds: 400)); // the pulse animates
      expect(find.byType(Logo), findsNWidgets(3)); // BrandMark has one inside
      expect(find.text('Version test'), findsOneWidget);
      expect(t.takeException(), isNull);
    }
  });
}
