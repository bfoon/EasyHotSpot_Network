import 'dart:convert';

/// One EasyHotSpot box this phone is paired with — everything comes from the pairing QR (`ehslink:…`).
class BoxProfile {
  final String id; // the box's hardware id
  final String name;
  final String boxKey; // box WireGuard public key
  final String address; // this phone's tunnel address, e.g. 10.250.17.2/32
  final String privateKey; // this phone's WireGuard private key (kept in secure storage)
  final String token; // API token — only valid through the tunnel
  final String gateway; // the box inside the tunnel, e.g. 10.250.17.1
  final List<String> allowed; // networks routed through the tunnel
  final List<Endpoint> endpoints; // ways to reach the box, best first
  final String role;
  String lastPath;

  BoxProfile({
    required this.id,
    required this.name,
    required this.boxKey,
    required this.address,
    required this.privateKey,
    required this.token,
    required this.gateway,
    required this.allowed,
    required this.endpoints,
    required this.role,
    this.lastPath = '',
  });

  bool get canChange => role == 'admin';

  /// Parses the QR text shown on the box (System → Phone app & tunnel → Pair a phone).
  static BoxProfile fromPairing(String text) {
    var t = text.trim();
    if (!t.startsWith('ehslink:')) {
      throw const FormatException('This is not an EasyHotSpot pairing code.');
    }
    t = t.substring(8);
    final pad = (4 - t.length % 4) % 4;
    final raw = utf8.decode(base64Url.decode(t + '=' * pad));
    final j = jsonDecode(raw) as Map<String, dynamic>;
    if (j['v'] != 1) throw const FormatException('Pairing code from a newer box — update the app.');
    return BoxProfile(
      id: j['box'] as String,
      name: (j['name'] ?? 'EasyHotSpot') as String,
      boxKey: j['k'] as String,
      address: j['a'] as String,
      privateKey: j['p'] as String,
      token: j['t'] as String,
      gateway: j['g'] as String,
      allowed: List<String>.from(j['n'] as List),
      endpoints: [for (final e in j['e'] as List) Endpoint(e[0] as String, e[1] as String)],
      role: (j['role'] ?? 'viewer') as String,
    );
  }

  Map<String, dynamic> toJson() => {
        'id': id, 'name': name, 'k': boxKey, 'a': address, 'p': privateKey, 't': token, 'g': gateway,
        'n': allowed, 'e': [for (final e in endpoints) [e.kind, e.address]], 'role': role, 'last': lastPath,
      };

  static BoxProfile fromJson(Map<String, dynamic> j) => BoxProfile(
        id: j['id'], name: j['name'], boxKey: j['k'], address: j['a'], privateKey: j['p'], token: j['t'],
        gateway: j['g'], allowed: List<String>.from(j['n']),
        endpoints: [for (final e in j['e'] as List) Endpoint(e[0] as String, e[1] as String)],
        role: j['role'] ?? 'viewer', lastPath: j['last'] ?? '',
      );

  /// A standard WireGuard (wg-quick) config for one endpoint.
  String wgConfig(Endpoint ep) => [
        '[Interface]',
        'PrivateKey = $privateKey',
        'Address = $address',
        '',
        '[Peer]',
        'PublicKey = $boxKey',
        'AllowedIPs = ${allowed.join(', ')}',
        'Endpoint = ${ep.address}',
        'PersistentKeepalive = 25',
        '',
      ].join('\n');

  /// Endpoints in the order worth trying: the one that worked last time first.
  List<Endpoint> tryOrder() {
    final list = [...endpoints];
    list.sort((a, b) {
      int rank(Endpoint e) => e.kind == lastPath ? -1 : const {'lan': 0, 'public': 1, 'relay': 2}[e.kind] ?? 9;
      return rank(a).compareTo(rank(b));
    });
    return list;
  }
}

class Endpoint {
  final String kind; // lan | public | relay
  final String address; // host:port
  const Endpoint(this.kind, this.address);

  String get label => const {'lan': 'Office network', 'public': 'Internet (direct)', 'relay': 'Relay'}[kind] ?? kind;
}
