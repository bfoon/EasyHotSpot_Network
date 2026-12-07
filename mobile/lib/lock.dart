import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:local_auth/local_auth.dart';

import 'brand.dart';
import 'store.dart';

/// App lock: the app holds WireGuard keys and can reboot boxes, so it can ask for the phone's
/// fingerprint / face / PIN when it opens and after it has been in the background for a while.
class AppLock extends ChangeNotifier with WidgetsBindingObserver {
  static const grace = Duration(minutes: 2);
  final _auth = LocalAuthentication();
  final _prefs = Prefs();

  bool ready = false;
  bool available = false; // the phone has a screen lock / biometrics
  bool enabled = false;
  bool locked = false;
  bool _busy = false;
  String message = '';
  DateTime? _away;

  Future<void> init() async {
    WidgetsBinding.instance.addObserver(this);
    try {
      available = await _auth.isDeviceSupported();
    } catch (_) {
      available = false;
    }
    enabled = available && await _prefs.lockEnabled();
    locked = enabled;
    ready = true;
    notifyListeners();
    // ask once the first screen is up (the system dialog needs the activity running)
    if (locked) WidgetsBinding.instance.addPostFrameCallback((_) => unlock());
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (!enabled) return;
    if (state == AppLifecycleState.paused || state == AppLifecycleState.hidden) {
      if (!_busy) _away ??= DateTime.now();
    } else if (state == AppLifecycleState.resumed) {
      final away = _away;
      _away = null;
      if (away != null && DateTime.now().difference(away) > grace && !locked) {
        locked = true;
        notifyListeners();
        WidgetsBinding.instance.addPostFrameCallback((_) => unlock());
      }
    }
  }

  Future<bool> _ask(String reason) async {
    _busy = true;
    try {
      return await _auth.authenticate(localizedReason: reason);
    } on PlatformException catch (e) {
      message = e.message ?? 'Could not check your fingerprint or PIN.';
      return false;
    } catch (e) {
      message = 'Could not check your fingerprint or PIN.';
      return false;
    } finally {
      _busy = false;
      _away = null; // the system dialog itself sends the app to the background
    }
  }

  Future<bool> unlock() async {
    if (_busy) return false;
    message = '';
    final ok = await _ask('Unlock EasyHotSpot');
    if (ok) locked = false;
    notifyListeners();
    return ok;
  }

  /// Turning the lock on or off needs the fingerprint / PIN too.
  Future<bool> setEnabled(bool on) async {
    if (!available) return false;
    final ok = await _ask(on ? 'Confirm to lock EasyHotSpot' : 'Confirm to remove the app lock');
    if (!ok) {
      notifyListeners();
      return false;
    }
    enabled = on;
    await _prefs.setLock(on);
    notifyListeners();
    return true;
  }
}

/// Covers every screen while locked (also hides the content in the recent-apps view).
class LockGate extends StatelessWidget {
  final AppLock lock;
  final Widget child;
  const LockGate({super.key, required this.lock, required this.child});

  @override
  Widget build(BuildContext context) => ListenableBuilder(
        listenable: lock,
        builder: (context, _) => Stack(children: [
          child,
          if (!lock.ready || lock.locked) Positioned.fill(child: _LockScreen(lock: lock)),
        ]),
      );
}

class _LockScreen extends StatelessWidget {
  final AppLock lock;
  const _LockScreen({required this.lock});

  @override
  Widget build(BuildContext context) => Material(
        child: Container(
          decoration: const BoxDecoration(gradient: Brand.gradient),
          child: SafeArea(
            child: Column(children: [
              const Spacer(flex: 3),
              const Logo(size: 112, tile: false),
              const SizedBox(height: 8),
              const Text('EasyHotSpot',
                  style: TextStyle(color: Colors.white, fontSize: 28, fontWeight: FontWeight.w800, letterSpacing: -.3)),
              const SizedBox(height: 6),
              Text(lock.ready ? 'Locked' : '',
                  style: TextStyle(color: Colors.white.withValues(alpha: .8), fontSize: 15)),
              const Spacer(flex: 2),
              if (lock.ready) ...[
                if (lock.message.isNotEmpty)
                  Padding(
                    padding: const EdgeInsets.symmetric(horizontal: 32, vertical: 8),
                    child: Text(lock.message, textAlign: TextAlign.center, style: const TextStyle(color: Colors.white)),
                  ),
                FilledButton.icon(
                  style: FilledButton.styleFrom(
                      backgroundColor: Colors.white,
                      foregroundColor: Brand.greenDark,
                      padding: const EdgeInsets.symmetric(horizontal: 28, vertical: 14)),
                  icon: const Icon(Icons.fingerprint),
                  label: const Text('Unlock'),
                  onPressed: lock.unlock,
                ),
              ],
              const SizedBox(height: 48),
            ]),
          ),
        ),
      );
}
