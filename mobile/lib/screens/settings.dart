import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import '../brand.dart';
import '../lock.dart';

class SettingsScreen extends StatelessWidget {
  const SettingsScreen({super.key});

  @override
  Widget build(BuildContext context) {
    final lock = context.watch<AppLock>();
    return Scaffold(
      appBar: AppBar(title: const Text('Settings')),
      body: ListView(padding: const EdgeInsets.all(12), children: [
        Card(
          child: SwitchListTile(
            secondary: const Icon(Icons.fingerprint),
            title: const Text('App lock'),
            subtitle: Text(lock.available
                ? 'Ask for your fingerprint, face or phone PIN when the app opens, and after '
                    '${AppLock.grace.inMinutes} minutes away'
                : 'Set a screen lock on this phone first'),
            value: lock.enabled,
            onChanged: lock.available
                ? (v) async {
                    final ok = await lock.setEnabled(v);
                    if (!ok && context.mounted && lock.message.isNotEmpty) {
                      ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(lock.message)));
                    }
                  }
                : null,
          ),
        ),
        const Card(
          child: ListTile(
            leading: Icon(Icons.security_outlined),
            title: Text('Your keys stay on this phone'),
            subtitle: Text('Each box\'s WireGuard key and app token are kept in the phone\'s secure storage, '
                'are never backed up to the cloud, and only work through that box\'s tunnel. '
                'Lost the phone? Revoke it on the box: System → Phone app & tunnel.'),
          ),
        ),
        const SizedBox(height: 24),
        Center(child: BrandMark(size: 44, subtitle: 'Version ${Brand.version} (${Brand.build})')),
        const SizedBox(height: 10),
        Center(
          child: Text('Easy Solutions · Banjul, The Gambia', style: Theme.of(context).textTheme.bodySmall),
        ),
        const SizedBox(height: 8),
        Center(
          child: TextButton(
            onPressed: () => showLicensePage(
              context: context,
              applicationName: 'EasyHotSpot',
              applicationVersion: '${Brand.version} (${Brand.build})',
              applicationIcon: const Padding(padding: EdgeInsets.all(12), child: Logo(size: 56)),
            ),
            child: const Text('Open-source licences'),
          ),
        ),
      ]),
    );
  }
}
