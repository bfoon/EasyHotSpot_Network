// Print near you: hosted printers on a map-less list, and "Host a printer" — done standing at the provider's
// shop: pick the printer that just joined the network, the phone's GPS places it, set the prices.
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:geolocator/geolocator.dart';

import '../api.dart';
import '../brand.dart';
import 'box.dart' show Loader, toast;

/// The phone's position, asking for permission when needed.  Throws a sentence fit to show.
Future<Position> herePosition() async {
  if (!await Geolocator.isLocationServiceEnabled()) {
    throw 'Location is switched off on this phone. Turn it on and try again.';
  }
  var p = await Geolocator.checkPermission();
  if (p == LocationPermission.denied) p = await Geolocator.requestPermission();
  if (p == LocationPermission.denied || p == LocationPermission.deniedForever) {
    throw 'The app may not use your location. Allow it in the phone settings.';
  }
  return Geolocator.getCurrentPosition(
      locationSettings: const LocationSettings(accuracy: LocationAccuracy.best, timeLimit: Duration(seconds: 25)));
}

class PrintMarketScreen extends StatefulWidget {
  final Api api;
  final bool canChange;
  final String currency;
  const PrintMarketScreen({super.key, required this.api, required this.canChange, required this.currency});
  @override
  State<PrintMarketScreen> createState() => _PrintMarketScreenState();
}

class _PrintMarketScreenState extends State<PrintMarketScreen> {
  int gen = 0;
  void reload() => setState(() => gen++);

  Future<void> _place(String path, String what) async {
    try {
      final pos = await herePosition();
      await widget.api.post(path, {'lat': pos.latitude, 'lng': pos.longitude, 'accuracy': pos.accuracy});
      HapticFeedback.mediumImpact();
      if (mounted) toast(context, '$what placed here (±${pos.accuracy.round()} m)');
      reload();
    } catch (e) {
      if (mounted) toast(context, '$e');
    }
  }

  @override
  Widget build(BuildContext context) => Scaffold(
        appBar: AppBar(title: const Text('Print near you')),
        floatingActionButton: widget.canChange
            ? FloatingActionButton.extended(
                icon: const Icon(Icons.add),
                label: const Text('Host a printer'),
                onPressed: () async {
                  final done = await Navigator.of(context).push<bool>(MaterialPageRoute(
                      builder: (_) => HostPrinterScreen(api: widget.api, currency: widget.currency)));
                  if (done == true) reload();
                })
            : null,
        body: Loader(
          key: ValueKey(gen),
          load: () => widget.api.get('print-market'),
          builder: (c, d, _) {
            if (d['enabled'] != true) {
              return const Center(child: Padding(padding: EdgeInsets.all(24), child: Text('The print server module is off on this box.')));
            }
            final shops = (d['shops'] as List).cast<Map>();
            final providers = (d['providers'] as List).cast<Map>();
            final t = d['today'] as Map;
            return ListView(padding: const EdgeInsets.fromLTRB(12, 12, 12, 96), children: [
              Card(
                child: Column(children: [
                  SwitchListTile(
                    title: Text(d['on'] == true ? 'On — customers see it on the portal' : 'Off'),
                    subtitle: Text('Today: ${t['prints']} prints · ${t['pages']} pages · ${widget.currency} ${t['total']}'
                        '${((d['open_orders'] ?? 0) as num) > 0 ? ' · ${d['open_orders']} waiting' : ''}'),
                    value: d['on'] == true,
                    onChanged: widget.canChange
                        ? (v) async {
                            try {
                              final r = await widget.api.post('print-market/switch', {'on': v});
                              if (c.mounted) toast(c, r['needs_apply'] == true ? 'On — press Apply on the box once' : 'Off');
                              reload();
                            } catch (e) {
                              if (c.mounted) toast(c, '$e');
                            }
                          }
                        : null,
                  ),
                  ListTile(
                    leading: Icon(Icons.wifi_tethering, color: d['site'] == null ? Colors.orange : Brand.green),
                    title: Text(d['site'] == null ? 'Where is your hotspot?' : 'Your hotspot is on the map'),
                    subtitle: const Text('Customers without GPS are measured from here'),
                    trailing: widget.canChange
                        ? TextButton(onPressed: () => _place('print-market/place', 'Your hotspot'), child: const Text('I am there'))
                        : null,
                  ),
                ]),
              ),
              const SizedBox(height: 8),
              if (shops.isEmpty)
                const Card(
                    child: Padding(
                        padding: EdgeInsets.all(18),
                        child: Text('No printer is hosted yet.\n\nGo to the provider\'s shop, connect their printer to your '
                            'network (cable, or your hotspot Wi-Fi) and press “Host a printer”.'))),
              for (final s in shops)
                Card(
                  child: ListTile(
                    leading: Icon(Icons.print, color: (s['printer'] == 'idle' || s['printer'] == 'processing') ? Brand.green : Colors.grey),
                    title: Text('${s['name']}'),
                    subtitle: Text('${s['provider']} · ${s['ip']} · ${s['link'] == 'wifi' ? 'Wi-Fi' : 'cable'}\n'
                        '${widget.currency} ${s['price_bw']}${s['colour'] == true ? ' / ${s['price_colour']} colour' : ''} a page'
                        '${((s['discount_pct'] ?? 0) as num) > 0 ? ' · −${s['discount_pct']}% from ${s['discount_from']} pages' : ''}'
                        '${s['lat'] == null ? '\nNot on the map yet' : ''}${('${s['error']}').isNotEmpty ? '\n${s['error']}' : ''}'),
                    isThreeLine: true,
                    trailing: widget.canChange
                        ? IconButton(
                            tooltip: 'It is where I am standing',
                            icon: Icon(Icons.my_location, color: s['lat'] == null ? Colors.orange : null),
                            onPressed: () => _place('print-market/shops/${s['id']}/place', '${s['name']}'))
                        : null,
                  ),
                ),
              if (providers.isNotEmpty && widget.canChange) ...[
                const Padding(padding: EdgeInsets.fromLTRB(8, 14, 8, 4), child: Text('Providers\' desks', style: TextStyle(fontWeight: FontWeight.w700))),
                for (final p in providers)
                  Card(
                    child: ListTile(
                      leading: const Icon(Icons.storefront_outlined),
                      title: Text('${p['name']}'),
                      subtitle: Text('Desk PIN ${p['pin']} · http://${widget.api.box.gateway}${p['desk']}'),
                      trailing: IconButton(
                          icon: const Icon(Icons.copy),
                          onPressed: () {
                            Clipboard.setData(ClipboardData(text: 'Your print desk: ${p['desk']}  PIN ${p['pin']}'));
                            toast(c, 'Copied');
                          }),
                    ),
                  ),
              ],
            ]);
          },
        ),
      );
}

class HostPrinterScreen extends StatefulWidget {
  final Api api;
  final String currency;
  const HostPrinterScreen({super.key, required this.api, required this.currency});
  @override
  State<HostPrinterScreen> createState() => _HostPrinterScreenState();
}

class _HostPrinterScreenState extends State<HostPrinterScreen> {
  final provider = TextEditingController(), phone = TextEditingController(), wave = TextEditingController();
  final name = TextEditingController(), landmark = TextEditingController(), hours = TextEditingController();
  final bw = TextEditingController(text: '5'), col = TextEditingController(text: '15');
  final from = TextEditingController(text: '0'), pct = TextEditingController(text: '0');
  final ip = TextEditingController(), mac = TextEditingController();
  List<Map> devices = [];
  bool scanning = false, colour = false, busy = false, wifi = false;
  String probe = '';
  bool probeOk = false;
  Position? pos;
  String gps = 'Finding where you are…';

  @override
  void initState() {
    super.initState();
    _scan();
    _gps();
  }

  Future<void> _scan() async {
    setState(() => scanning = true);
    try {
      final r = await widget.api.get('print-market/scan');
      devices = (r['devices'] as List).cast<Map>();
    } catch (e) {
      if (mounted) toast(context, '$e');
    }
    if (mounted) setState(() => scanning = false);
  }

  Future<void> _gps() async {
    setState(() => gps = 'Finding where you are…');
    try {
      final p = await herePosition();
      if (mounted) {
        setState(() {
          pos = p;
          gps = 'GPS: ${p.latitude.toStringAsFixed(5)}, ${p.longitude.toStringAsFixed(5)} (±${p.accuracy.round()} m)';
        });
      }
    } catch (e) {
      if (mounted) setState(() => gps = '$e');
    }
  }

  Future<void> _probe() async {
    if (ip.text.trim().isEmpty) return;
    setState(() => probe = 'Asking ${ip.text.trim()} if it is a printer…');
    try {
      final r = await widget.api.post('print-market/probe', {'ip': ip.text.trim()});
      setState(() {
        probeOk = r['ok'] == true;
        if (probeOk) colour = r['color'] == true;
        probe = probeOk
            ? 'A printer answers: ${r['model'] ?? 'printer'} · ${r['color'] == true ? 'colour' : 'black & white'}'
            : '${r['error'] ?? 'No printer answered there.'}';
      });
    } catch (e) {
      setState(() {
        probeOk = false;
        probe = '$e';
      });
    }
  }

  Future<void> _host() async {
    if (provider.text.trim().isEmpty) {
      toast(context, 'Enter the provider\'s business name');
      return;
    }
    if (ip.text.trim().isEmpty) {
      toast(context, 'Pick the printer first');
      return;
    }
    setState(() => busy = true);
    try {
      final r = await widget.api.post('print-market/host', {
        'provider_name': provider.text.trim(),
        'phone': phone.text.trim(),
        'wave_number': wave.text.trim().isEmpty ? phone.text.trim() : wave.text.trim(),
        'name': name.text.trim().isEmpty ? provider.text.trim() : name.text.trim(),
        'landmark': landmark.text.trim(),
        'hours': hours.text.trim(),
        'ip': ip.text.trim(),
        'mac': mac.text.trim(),
        'link': wifi ? 'wifi' : 'cable',
        'colour': colour,
        'price_bw': bw.text.trim(),
        'price_colour': col.text.trim(),
        'discount_from': from.text.trim(),
        'discount_pct': pct.text.trim(),
        if (pos != null) 'lat': pos!.latitude,
        if (pos != null) 'lng': pos!.longitude,
        if (pos != null) 'accuracy': pos!.accuracy,
      });
      HapticFeedback.heavyImpact();
      if (!mounted) return;
      await showDialog<void>(
          context: context,
          builder: (d) => AlertDialog(
                title: const Text('Hosted'),
                content: Text('${(r['notes'] as List).join('\n\n')}\n\nThe provider\'s desk PIN: ${r['pin']}\n'
                    'Desk: http://${widget.api.box.gateway}${r['desk']}'),
                actions: [FilledButton(onPressed: () => Navigator.pop(d), child: const Text('OK'))],
              ));
      if (mounted) Navigator.pop(context, true);
    } catch (e) {
      if (mounted) toast(context, '$e');
    }
    if (mounted) setState(() => busy = false);
  }

  Widget _f(TextEditingController c, String label, {TextInputType? type, String? hint}) => Padding(
      padding: const EdgeInsets.only(bottom: 10),
      child: TextField(
          controller: c,
          keyboardType: type,
          decoration: InputDecoration(labelText: label, hintText: hint, border: const OutlineInputBorder(), isDense: true)));

  Widget _step(int n, String title, List<Widget> children) => Card(
      child: Padding(
          padding: const EdgeInsets.all(14),
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Row(children: [
              CircleAvatar(radius: 13, backgroundColor: Brand.green, child: Text('$n', style: const TextStyle(color: Colors.white, fontSize: 13))),
              const SizedBox(width: 8),
              Text(title, style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 16)),
            ]),
            const SizedBox(height: 12),
            ...children,
          ])));

  @override
  Widget build(BuildContext context) {
    const dec = TextInputType.numberWithOptions(decimal: true);
    return Scaffold(
      appBar: AppBar(title: const Text('Host a printer')),
      body: ListView(padding: const EdgeInsets.all(12), children: [
        _step(1, 'Whose printer is it?', [
          _f(provider, 'Business name', hint: 'Awa\'s Print Shop'),
          _f(phone, 'Phone', type: TextInputType.phone),
          _f(wave, 'Wave number (to be paid)', type: TextInputType.phone, hint: 'same as phone'),
        ]),
        _step(2, 'Connect the printer and pick it', [
          const Text('Cable: plug it into your network. Wi-Fi: join it to your hotspot Wi-Fi from the printer\'s menu. '
              'It gets a fixed address and no internet.'),
          const SizedBox(height: 8),
          Row(children: [
            FilledButton.tonalIcon(onPressed: scanning ? null : _scan, icon: const Icon(Icons.refresh), label: Text(scanning ? 'Looking…' : 'Look again')),
            const Spacer(),
            const Text('Wi-Fi'),
            Switch(value: wifi, onChanged: (v) => setState(() => wifi = v)),
          ]),
          for (final d in devices.take(10))
            ListTile(
              dense: true,
              contentPadding: EdgeInsets.zero,
              selected: ip.text == d['ip'],
              leading: Icon(d['likely'] == true ? Icons.print : Icons.devices_other, color: d['likely'] == true ? Brand.green : null),
              title: Text('${('${d['name']}').isNotEmpty ? d['name'] : (('${d['vendor']}').isNotEmpty ? d['vendor'] : 'Unknown device')}'),
              subtitle: Text('${d['ip']} · ${d['mac']}'),
              onTap: () {
                setState(() {
                  ip.text = '${d['ip']}';
                  mac.text = '${d['mac']}';
                });
                _probe();
              },
            ),
          ExpansionTile(tilePadding: EdgeInsets.zero, title: const Text('Type the address myself'), children: [
            _f(ip, 'IP address', type: TextInputType.url),
            _f(mac, 'MAC address'),
            Align(alignment: Alignment.centerLeft, child: TextButton(onPressed: _probe, child: const Text('Check'))),
          ]),
          if (probe.isNotEmpty) Text(probe, style: TextStyle(color: probeOk ? Brand.green : Colors.red)),
        ]),
        _step(3, 'Where is it?', [
          Row(children: [
            Icon(Icons.my_location, color: pos != null ? Brand.green : Colors.orange),
            const SizedBox(width: 8),
            Expanded(child: Text(gps)),
            TextButton(onPressed: _gps, child: const Text('Again')),
          ]),
          const Text('Stand at the printer: the position is taken from this phone.'),
          const SizedBox(height: 10),
          _f(name, 'Name customers see', hint: 'same as the business'),
          _f(landmark, 'How to find it', hint: 'next to the pharmacy, blue door'),
          _f(hours, 'Opening hours', hint: 'Mon–Sat 8–20'),
        ]),
        _step(4, 'Prices (${widget.currency})', [
          Row(children: [
            Expanded(child: _f(bw, 'B/W a page', type: dec)),
            const SizedBox(width: 8),
            Expanded(child: _f(col, 'Colour a page', type: dec)),
          ]),
          Row(children: [
            Expanded(child: _f(from, 'Discount from (pages)', type: TextInputType.number)),
            const SizedBox(width: 8),
            Expanded(child: _f(pct, 'Discount %', type: TextInputType.number)),
          ]),
          SwitchListTile(
              contentPadding: EdgeInsets.zero,
              title: const Text('Prints in colour'),
              value: colour,
              onChanged: (v) => setState(() => colour = v)),
        ]),
        const SizedBox(height: 6),
        FilledButton.icon(
            onPressed: busy ? null : _host,
            icon: const Icon(Icons.check_circle_outline),
            label: Padding(padding: const EdgeInsets.all(12), child: Text(busy ? 'Hosting…' : 'Host this printer'))),
        const SizedBox(height: 30),
      ]),
    );
  }
}
