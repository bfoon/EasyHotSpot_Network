import 'package:easyhotspot_app/brand.dart';
import 'package:easyhotspot_app/screens/voucher_cards.dart';
import 'package:easyhotspot_app/widgets/charts.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  testWidgets('charts draw with real-looking data', (t) async {
    await t.pumpWidget(MaterialApp(
      theme: Brand.theme(Brightness.light),
      home: Scaffold(
        body: ListView(children: [
          const Sparkline(values: [0, 1200000, 800000, 2400000, 1900000]),
          const Sparkline(values: []),
          const Row(children: [Ring(percent: 34, label: 'CPU'), Ring(percent: 93, label: 'Disk')]),
          Bars(values: const [10, 0, 45, 30], labels: const ['Mon', 'Tue', 'Wed', 'Thu'], format: (v) => '$v D'),
        ]),
      ),
    ));
    await t.pumpAndSettle();
    expect(find.text('Thu · 30.0 D'), findsOneWidget); // the last bar is picked by default
    await t.tap(find.text('Wed'));
    await t.pumpAndSettle();
    expect(find.text('Wed · 45.0 D'), findsOneWidget);
    expect(find.text('93%'), findsOneWidget);
    expect(t.takeException(), isNull);
  });

  testWidgets('voucher cards show code, plan, price and a QR', (t) async {
    await t.pumpWidget(MaterialApp(
      theme: Brand.theme(Brightness.light),
      home: const VoucherCardsScreen(
        codes: ['48213977', '55120934'],
        plan: '1 day',
        price: 25,
        box: 'Kunda Net',
        portalHost: 'login.hotspot',
        currency: 'GMD',
      ),
    ));
    await t.pumpAndSettle();
    expect(find.text('48213977'), findsOneWidget);
    expect(find.text('1 DAY'), findsNWidgets(2));
    expect(find.text('2 vouchers'), findsOneWidget);
    expect(find.text('Share as picture'), findsOneWidget);
    expect(t.takeException(), isNull);
  });
}
