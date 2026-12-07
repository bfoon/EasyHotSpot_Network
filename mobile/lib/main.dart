import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import 'models.dart';
import 'screens/boxes.dart';
import 'store.dart';
import 'tunnel.dart';

void main() {
  WidgetsFlutterBinding.ensureInitialized();
  runApp(MultiProvider(providers: [
    ChangeNotifierProvider(create: (_) => Boxes()..load()),
    ChangeNotifierProvider(create: (_) => Tunnel()),
  ], child: const EasyHotSpotApp()));
}

class Boxes extends ChangeNotifier {
  final _store = BoxStore();
  List<BoxProfile> items = [];
  bool loaded = false;

  Future<void> load() async {
    items = await _store.load();
    loaded = true;
    notifyListeners();
  }

  Future<void> add(BoxProfile b) async {
    items.removeWhere((x) => x.id == b.id); // pairing again replaces the old keys
    items.add(b);
    await _store.save(items);
    notifyListeners();
  }

  Future<void> remove(BoxProfile b) async {
    items.removeWhere((x) => x.id == b.id);
    await _store.save(items);
    notifyListeners();
  }

  Future<void> touch() => _store.save(items);
}

class EasyHotSpotApp extends StatelessWidget {
  const EasyHotSpotApp({super.key});

  @override
  Widget build(BuildContext context) {
    const green = Color(0xFF0B7A4B);
    return MaterialApp(
      title: 'EasyHotSpot',
      debugShowCheckedModeBanner: false,
      theme: ThemeData(colorSchemeSeed: green, useMaterial3: true, brightness: Brightness.light),
      darkTheme: ThemeData(colorSchemeSeed: green, useMaterial3: true, brightness: Brightness.dark),
      home: const BoxesScreen(),
    );
  }
}
