import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import 'brand.dart';
import 'lock.dart';
import 'models.dart';
import 'screens/boxes.dart';
import 'store.dart';
import 'tunnel.dart';

void main() {
  WidgetsFlutterBinding.ensureInitialized();
  runApp(MultiProvider(providers: [
    ChangeNotifierProvider(create: (_) => AppLock()..init()),
    ChangeNotifierProvider(create: (_) => Boxes()..load()),
    ChangeNotifierProvider(create: (_) => Tunnel()),
  ], child: const EasyHotSpotApp()));
}

class Boxes extends ChangeNotifier {
  final _store = BoxStore();
  List<BoxProfile> items = [];
  bool loaded = false;

  Future<void> load() async {
    try {
      items = await _store.load();
    } catch (_) {
      items = []; // unreadable storage (e.g. restored from another phone): start clean, pair again
    }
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
  Widget build(BuildContext context) => MaterialApp(
        title: 'EasyHotSpot',
        debugShowCheckedModeBanner: false,
        theme: Brand.theme(Brightness.light),
        darkTheme: Brand.theme(Brightness.dark),
        // the lock covers every screen, dialogs included
        builder: (context, child) => LockGate(lock: context.read<AppLock>(), child: child ?? const SizedBox()),
        home: const BoxesScreen(),
      );
}
