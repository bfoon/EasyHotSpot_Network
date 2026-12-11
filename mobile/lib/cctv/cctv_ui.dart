import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:intl/intl.dart';
import 'package:video_player/video_player.dart';

import '../api.dart';
import '../brand.dart';
import '../models.dart';
import 'cctv_api.dart';

/// CCTV on the phone: every camera live, alarms the moment they happen, events with their pictures, search in
/// plain words, play back, and arming / disarming — all through the private tunnel.
class CctvHome extends StatefulWidget {
  final BoxProfile box;
  final bool standalone;
  const CctvHome({super.key, required this.box, this.standalone = false});
  @override
  State<CctvHome> createState() => _CctvHomeState();
}

const _modes = {
  'disarmed': (Icons.shield_outlined, 'Disarmed', 'Cameras record, nothing alarms'),
  'home': (Icons.house_outlined, 'Home', 'Only the cameras marked for Home'),
  'away': (Icons.security, 'Away', 'Every armed camera alarms'),
  'night': (Icons.nightlight_round, 'Night', 'The night cameras alarm'),
};

IconData _kindIcon(String? k) => switch (k) {
      'person' => Icons.directions_walk,
      'vehicle' => Icons.directions_car,
      'animal' => Icons.pets,
      'line' => Icons.linear_scale,
      'loiter' => Icons.hourglass_bottom,
      'zone' => Icons.crop_free,
      'tamper' => Icons.visibility_off,
      'sound' => Icons.volume_up,
      'offline' => Icons.videocam_off,
      'online' => Icons.videocam,
      'bookmark' => Icons.bookmark,
      'manual' => Icons.campaign,
      _ => Icons.motion_photos_on,
    };

void _say(BuildContext c, String t) {
  if (!c.mounted) return;
  ScaffoldMessenger.of(c)
    ..hideCurrentSnackBar()
    ..showSnackBar(SnackBar(content: Text(t)));
}

String _when(String? iso) {
  if (iso == null) return '';
  final d = DateTime.parse(iso).toLocal(), now = DateTime.now();
  final same = d.year == now.year && d.month == now.month && d.day == now.day;
  return same ? DateFormat.Hms().format(d) : DateFormat('EEE d MMM, HH:mm').format(d);
}

class _CctvHomeState extends State<CctvHome> {
  late final CctvApi api = CctvApi(widget.box);
  int tab = 0;
  String mode = 'disarmed';
  int open = 0;
  String? since;
  Timer? _poll;
  bool ready = false;
  String? error;

  @override
  void initState() {
    super.initState();
    _start();
  }

  Future<void> _start() async {
    try {
      final me = await api.loadMe();
      setState(() {
        ready = true;
        mode = (me['mode'] ?? 'disarmed') as String;
        since = me['now'] as String?;
      });
      _poll = Timer.periodic(const Duration(seconds: 5), (_) => _alarms());
    } catch (e) {
      setState(() => error = e.toString());
    }
  }

  Future<void> _alarms() async {
    try {
      final r = await api.get('alarms?since=${Uri.encodeQueryComponent(since ?? '')}');
      since = r['now'] as String?;
      if (!mounted) return;
      setState(() {
        mode = (r['mode'] ?? mode) as String;
        open = (r['open'] ?? 0) as int;
      });
      final list = (r['new'] as List).cast<Map>();
      if (list.isNotEmpty) {
        HapticFeedback.heavyImpact();
        _alarmSheet(Map<String, dynamic>.from(list.last), list.length);
      }
    } catch (_) {}
  }

  void _alarmSheet(Map<String, dynamic> e, int n) {
    showModalBottomSheet(
      context: context,
      showDragHandle: true,
      isScrollControlled: true,
      builder: (c) => SafeArea(
        child: Padding(
          padding: const EdgeInsets.fromLTRB(16, 0, 16, 16),
          child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, children: [
            Row(children: [
              const Icon(Icons.warning_amber_rounded, color: Colors.red),
              const SizedBox(width: 8),
              Expanded(child: Text(n > 1 ? '$n alarms' : 'Alarm', style: Theme.of(c).textTheme.titleLarge)),
            ]),
            const SizedBox(height: 8),
            ClipRRect(
              borderRadius: BorderRadius.circular(14),
              child: AspectRatio(aspectRatio: 16 / 9, child: _Live(api: api, camId: e['camera'] as String, fit: BoxFit.cover)),
            ),
            const SizedBox(height: 8),
            Text((e['label'] ?? e['kind_label'] ?? '') as String, style: const TextStyle(fontWeight: FontWeight.w700)),
            Text('${e['camera_name']} · ${_when(e['start'] as String?)}'),
            const SizedBox(height: 12),
            Row(children: [
              if (api.canAct)
                FilledButton.icon(
                  style: FilledButton.styleFrom(backgroundColor: Colors.red.shade700),
                  onPressed: () async {
                    Navigator.pop(c);
                    try {
                      await api.post('events/${e['id']}', {'action': 'ack'});
                    } catch (_) {}
                  },
                  icon: const Icon(Icons.check),
                  label: const Text('Seen'),
                ),
              const SizedBox(width: 8),
              OutlinedButton(
                onPressed: () {
                  Navigator.pop(c);
                  Navigator.of(context).push(MaterialPageRoute(
                      builder: (_) => RecordingPlayer(api: api, camId: e['camera'] as String, title: e['camera_name'] as String,
                          at: DateTime.parse(e['start'] as String).subtract(const Duration(seconds: 5)))));
                },
                child: const Text('Play back'),
              ),
            ]),
          ]),
        ),
      ),
    );
  }

  @override
  void dispose() {
    _poll?.cancel();
    api.close();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final m = _modes[mode] ?? _modes['disarmed']!;
    final body = error != null
        ? Center(child: Padding(padding: const EdgeInsets.all(24), child: Text(error!, textAlign: TextAlign.center)))
        : !ready
            ? const Center(child: CircularProgressIndicator())
            : [
                _LiveGrid(api: api),
                _EventsTab(api: api),
                _ArmTab(api: api, mode: mode, onMode: (v) => setState(() => mode = v)),
              ][tab];
    return Scaffold(
      appBar: AppBar(
        title: Text(widget.standalone ? widget.box.name : 'Cameras'),
        actions: [
          Padding(
            padding: const EdgeInsets.only(right: 10),
            child: ActionChip(
              avatar: Icon(m.$1, size: 18, color: mode == 'disarmed' ? null : Colors.white),
              label: Text(m.$2, style: TextStyle(color: mode == 'disarmed' ? null : Colors.white, fontWeight: FontWeight.w700)),
              backgroundColor: mode == 'disarmed' ? null : Colors.red.shade700,
              onPressed: () => setState(() => tab = 2),
            ),
          ),
        ],
      ),
      body: body,
      bottomNavigationBar: NavigationBar(
        selectedIndex: tab,
        onDestinationSelected: (i) => setState(() => tab = i),
        destinations: [
          const NavigationDestination(icon: Icon(Icons.videocam_outlined), label: 'Live'),
          NavigationDestination(
              icon: Badge(isLabelVisible: open > 0, label: Text('$open'), child: const Icon(Icons.manage_search)), label: 'Events'),
          const NavigationDestination(icon: Icon(Icons.shield_outlined), label: 'Arm'),
        ],
      ),
    );
  }
}

// ───────────────────────────── live
/// A camera's picture: HLS video from the box's engine when it runs, else a new picture every second.
class _Live extends StatefulWidget {
  final CctvApi api;
  final String camId;
  final String? stream;
  final bool video;
  final BoxFit fit;
  const _Live({required this.api, required this.camId, this.stream, this.video = false, this.fit = BoxFit.contain});
  @override
  State<_Live> createState() => _LiveState();
}

class _LiveState extends State<_Live> {
  VideoPlayerController? v;
  Timer? t;
  String url = '';
  bool failed = false;

  @override
  void initState() {
    super.initState();
    if (widget.video && widget.stream != null && widget.api.engine) {
      _video();
    } else {
      _pictures();
    }
  }

  Future<void> _video() async {
    try {
      final c = VideoPlayerController.networkUrl(await widget.api.hls(widget.stream!),
          formatHint: VideoFormat.hls, videoPlayerOptions: VideoPlayerOptions(mixWithOthers: true));
      await c.initialize().timeout(const Duration(seconds: 15));
      await c.setVolume(0);
      await c.play();
      if (!mounted) {
        c.dispose();
        return;
      }
      setState(() => v = c);
    } catch (_) {
      _pictures();
    }
  }

  void _pictures() {
    url = widget.api.snapshot(widget.camId, big: widget.video);
    t = Timer.periodic(Duration(milliseconds: widget.video ? 800 : 1500), (_) {
      if (mounted) setState(() => url = widget.api.snapshot(widget.camId, big: widget.video));
    });
    if (mounted) setState(() {});
  }

  @override
  void dispose() {
    t?.cancel();
    v?.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    if (v != null && v!.value.isInitialized) {
      return ColoredBox(
        color: Colors.black,
        child: Center(child: AspectRatio(aspectRatio: v!.value.aspectRatio, child: VideoPlayer(v!))),
      );
    }
    if (url.isEmpty) return const ColoredBox(color: Colors.black);
    return ColoredBox(
      color: Colors.black,
      child: Image.network(url,
          headers: widget.api.auth,
          fit: widget.fit,
          gaplessPlayback: true,
          errorBuilder: (_, __, ___) => const Center(child: Icon(Icons.videocam_off, color: Colors.white54, size: 36))),
    );
  }
}

class _LiveGrid extends StatefulWidget {
  final CctvApi api;
  const _LiveGrid({required this.api});
  @override
  State<_LiveGrid> createState() => _LiveGridState();
}

class _LiveGridState extends State<_LiveGrid> {
  List cams = const [];
  String group = '';
  int cols = 2;
  String? error;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    try {
      final r = await widget.api.get('cameras');
      setState(() {
        cams = (r['cameras'] as List).where((c) => c['enabled'] == true).toList();
        error = null;
      });
    } catch (e) {
      setState(() => error = e.toString());
    }
  }

  @override
  Widget build(BuildContext context) {
    if (error != null) return Center(child: TextButton(onPressed: _load, child: Text('$error\nTap to retry', textAlign: TextAlign.center)));
    final groups = {for (final c in cams) if ((c['location'] ?? '') != '') c['location'] as String}.toList()..sort();
    final shown = cams.where((c) => group.isEmpty || c['location'] == group).toList();
    return RefreshIndicator(
      onRefresh: _load,
      child: CustomScrollView(slivers: [
        SliverToBoxAdapter(
          child: SingleChildScrollView(
            scrollDirection: Axis.horizontal,
            padding: const EdgeInsets.fromLTRB(10, 8, 10, 4),
            child: Row(children: [
              ChoiceChip(label: Text('All (${cams.length})'), selected: group.isEmpty, onSelected: (_) => setState(() => group = '')),
              for (final g in groups)
                Padding(
                    padding: const EdgeInsets.only(left: 6),
                    child: ChoiceChip(label: Text(g), selected: group == g, onSelected: (_) => setState(() => group = g))),
              const SizedBox(width: 12),
              IconButton(
                  tooltip: 'Bigger / smaller',
                  onPressed: () => setState(() => cols = cols == 1 ? 2 : (cols == 2 ? 3 : 1)),
                  icon: Icon(cols == 1 ? Icons.grid_view : Icons.view_agenda_outlined)),
            ]),
          ),
        ),
        if (shown.isEmpty)
          const SliverFillRemaining(child: Center(child: Text('No cameras yet. Add them on the box: CCTV › Cameras.')))
        else
          SliverPadding(
            padding: const EdgeInsets.all(6),
            sliver: SliverGrid.count(
              crossAxisCount: cols,
              childAspectRatio: 16 / 10,
              mainAxisSpacing: 6,
              crossAxisSpacing: 6,
              children: [
                for (final c in shown)
                  GestureDetector(
                    onTap: () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => CameraScreen(api: widget.api, cam: c as Map))),
                    child: ClipRRect(
                      borderRadius: BorderRadius.circular(12),
                      child: Stack(fit: StackFit.expand, children: [
                        _Live(api: widget.api, camId: c['id'] as String, fit: BoxFit.cover),
                        Positioned(
                          left: 0,
                          right: 0,
                          top: 0,
                          child: Container(
                            padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 5),
                            decoration: const BoxDecoration(
                                gradient: LinearGradient(colors: [Colors.black54, Colors.transparent], begin: Alignment.topCenter, end: Alignment.bottomCenter)),
                            child: Row(children: [
                              Icon(Icons.circle, size: 8, color: c['status'] == 'online' ? Colors.greenAccent : Colors.redAccent),
                              const SizedBox(width: 6),
                              Expanded(
                                  child: Text(c['name'] as String,
                                      maxLines: 1, overflow: TextOverflow.ellipsis, style: const TextStyle(color: Colors.white, fontWeight: FontWeight.w600, fontSize: 12))),
                              if (c['recording'] == true) const Text('● REC', style: TextStyle(color: Colors.redAccent, fontSize: 10, fontWeight: FontWeight.w800)),
                              if (c['armed'] == true) const Padding(padding: EdgeInsets.only(left: 4), child: Icon(Icons.shield, size: 13, color: Colors.redAccent)),
                            ]),
                          ),
                        ),
                      ]),
                    ),
                  ),
              ],
            ),
          ),
      ]),
    );
  }
}

/// One camera, full screen: live (pinch to zoom), PTZ, light, siren, bookmark, the last 30 s, its events.
class CameraScreen extends StatefulWidget {
  final CctvApi api;
  final Map cam;
  const CameraScreen({super.key, required this.api, required this.cam});
  @override
  State<CameraScreen> createState() => _CameraScreenState();
}

class _CameraScreenState extends State<CameraScreen> {
  Map get cam => widget.cam;
  Map get caps => (cam['caps'] ?? const {}) as Map;

  Future<void> _act(Map<String, dynamic> body, [String ok = 'Done']) async {
    try {
      await widget.api.post('cameras/${cam['id']}/action', body);
      if (mounted) _say(context, ok);
    } catch (e) {
      if (mounted) _say(context, e.toString());
    }
  }

  Widget _ptzButton(IconData i, double x, double y, [double z = 0]) => GestureDetector(
        onTapDown: (_) => widget.api.post('cameras/${cam['id']}/action', {'action': 'ptz', 'op': 'move', 'x': x, 'y': y, 'zoom': z}).catchError((_) => <String, dynamic>{}),
        onTapUp: (_) => widget.api.post('cameras/${cam['id']}/action', {'action': 'ptz', 'op': 'stop'}).catchError((_) => <String, dynamic>{}),
        onTapCancel: () => widget.api.post('cameras/${cam['id']}/action', {'action': 'ptz', 'op': 'stop'}).catchError((_) => <String, dynamic>{}),
        child: CircleAvatar(radius: 24, backgroundColor: Theme.of(context).colorScheme.surfaceContainerHigh, child: Icon(i)),
      );

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: Text(cam['name'] as String)),
      body: ListView(children: [
        AspectRatio(
          aspectRatio: 16 / 9,
          child: InteractiveViewer(
            maxScale: 8,
            child: _Live(api: widget.api, camId: cam['id'] as String, stream: cam['stream'] as String?, video: true),
          ),
        ),
        Padding(
          padding: const EdgeInsets.all(12),
          child: Wrap(spacing: 8, runSpacing: 8, children: [
            FilledButton.tonalIcon(
              onPressed: () => Navigator.of(context).push(MaterialPageRoute(
                  builder: (_) => RecordingPlayer(api: widget.api, camId: cam['id'] as String, title: cam['name'] as String,
                      at: DateTime.now().subtract(const Duration(seconds: 30))))),
              icon: const Icon(Icons.replay_30),
              label: const Text('Last 30 s'),
            ),
            FilledButton.tonalIcon(
              onPressed: () => _act({'action': 'bookmark', 'note': 'Bookmark from the app'}, 'Bookmarked'),
              icon: const Icon(Icons.bookmark_add_outlined),
              label: const Text('Bookmark'),
            ),
            if (caps['light'] == true && widget.api.canAct)
              FilledButton.tonalIcon(onPressed: () => _act({'action': 'light', 'on': true}, 'Light on'), icon: const Icon(Icons.lightbulb_outline), label: const Text('Light')),
            if (caps['siren'] == true && widget.api.canAct)
              FilledButton.tonalIcon(
                style: FilledButton.styleFrom(foregroundColor: Colors.red.shade700),
                onPressed: () async {
                  final ok = await showDialog<bool>(
                      context: context,
                      builder: (c) => AlertDialog(title: const Text('Sound the siren?'), actions: [
                            TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('Cancel')),
                            FilledButton(onPressed: () => Navigator.pop(c, true), child: const Text('Sound it')),
                          ]));
                  if (ok == true) _act({'action': 'siren', 'on': true}, 'Siren on');
                },
                icon: const Icon(Icons.campaign_outlined),
                label: const Text('Siren'),
              ),
            if (widget.api.canAct)
              FilledButton.tonalIcon(
                onPressed: () => _act({'action': 'arm', 'armed': cam['armed'] != true}, cam['armed'] == true ? 'Disarmed' : 'Armed')
                    .then((_) => setState(() => cam['armed'] = cam['armed'] != true)),
                icon: Icon(cam['armed'] == true ? Icons.shield : Icons.shield_outlined),
                label: Text(cam['armed'] == true ? 'Disarm this camera' : 'Arm this camera'),
              ),
          ]),
        ),
        if (caps['ptz'] == true && widget.api.canAct)
          Center(
            child: Column(children: [
              _ptzButton(Icons.keyboard_arrow_up, 0, 0.5),
              Row(mainAxisSize: MainAxisSize.min, children: [
                _ptzButton(Icons.keyboard_arrow_left, -0.5, 0),
                const SizedBox(width: 56),
                _ptzButton(Icons.keyboard_arrow_right, 0.5, 0),
              ]),
              _ptzButton(Icons.keyboard_arrow_down, 0, -0.5),
              const SizedBox(height: 8),
              Row(mainAxisSize: MainAxisSize.min, children: [
                _ptzButton(Icons.zoom_out, 0, 0, -0.5),
                const SizedBox(width: 16),
                _ptzButton(Icons.zoom_in, 0, 0, 0.5),
              ]),
            ]),
          ),
        const Padding(padding: EdgeInsets.fromLTRB(16, 16, 16, 4), child: Text('Latest events', style: TextStyle(fontWeight: FontWeight.w700))),
        _EventList(api: widget.api, query: 'cameras=${cam['id']}', shrink: true),
      ]),
    );
  }
}

// ───────────────────────────── events
class _EventsTab extends StatefulWidget {
  final CctvApi api;
  const _EventsTab({required this.api});
  @override
  State<_EventsTab> createState() => _EventsTabState();
}

class _EventsTabState extends State<_EventsTab> {
  final q = TextEditingController();
  String filter = '';
  int stamp = 0;

  String get query {
    final p = <String>[];
    if (q.text.trim().isNotEmpty) p.add('q=${Uri.encodeQueryComponent(q.text.trim())}');
    switch (filter) {
      case 'people':
        p.add('objects=person');
      case 'vehicles':
        p.add('objects=vehicle');
      case 'alarms':
        p.add('alarm=1');
      case 'open':
        p.add('open=1');
    }
    return p.join('&');
  }

  @override
  Widget build(BuildContext context) => Column(children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(12, 10, 12, 4),
          child: TextField(
            controller: q,
            textInputAction: TextInputAction.search,
            onSubmitted: (_) => setState(() => stamp++),
            decoration: InputDecoration(
              prefixIcon: const Icon(Icons.search),
              hintText: 'e.g. person in a red shirt last night',
              isDense: true,
              suffixIcon: IconButton(icon: const Icon(Icons.arrow_forward), onPressed: () => setState(() => stamp++)),
            ),
          ),
        ),
        SingleChildScrollView(
          scrollDirection: Axis.horizontal,
          padding: const EdgeInsets.symmetric(horizontal: 10),
          child: Row(children: [
            for (final f in const [('', 'All'), ('alarms', 'Alarms'), ('open', 'Not seen'), ('people', 'People'), ('vehicles', 'Vehicles')])
              Padding(
                padding: const EdgeInsets.only(right: 6),
                child: ChoiceChip(label: Text(f.$2), selected: filter == f.$1, onSelected: (_) => setState(() => filter = f.$1)),
              ),
          ]),
        ),
        Expanded(child: _EventList(key: ValueKey('$query#$stamp'), api: widget.api, query: query)),
      ]);
}

class _EventList extends StatefulWidget {
  final CctvApi api;
  final String query;
  final bool shrink;
  const _EventList({super.key, required this.api, required this.query, this.shrink = false});
  @override
  State<_EventList> createState() => _EventListState();
}

class _EventListState extends State<_EventList> {
  late Future<Map<String, dynamic>> f = widget.api.get('events?size=60&${widget.query}');

  @override
  Widget build(BuildContext context) => FutureBuilder<Map<String, dynamic>>(
        future: f,
        builder: (c, s) {
          if (s.connectionState != ConnectionState.done) return const Padding(padding: EdgeInsets.all(24), child: Center(child: CircularProgressIndicator()));
          if (s.hasError) return Padding(padding: const EdgeInsets.all(24), child: Text(s.error.toString()));
          final evs = (s.data!['events'] as List).cast<Map>();
          final chips = (s.data!['chips'] as List).cast<Map>();
          final items = <Widget>[
            if (chips.isNotEmpty)
              Padding(
                padding: const EdgeInsets.fromLTRB(12, 4, 12, 0),
                child: Wrap(spacing: 4, children: [for (final ch in chips) Chip(visualDensity: VisualDensity.compact, label: Text('${ch['k']}: ${ch['v']}'))]),
              ),
            if (evs.isEmpty) const Padding(padding: EdgeInsets.all(24), child: Center(child: Text('Nothing found.'))),
            for (final e in evs)
              ListTile(
                leading: ClipRRect(
                  borderRadius: BorderRadius.circular(8),
                  child: SizedBox(
                    width: 64,
                    height: 48,
                    child: (e['crop'] ?? e['snapshot']) != null
                        ? Image.network(widget.api.abs((e['crop'] ?? e['snapshot']) as String), headers: widget.api.auth, fit: BoxFit.cover,
                            errorBuilder: (_, __, ___) => Icon(_kindIcon(e['kind'] as String?)))
                        : ColoredBox(color: Brand.green.withValues(alpha: .12), child: Icon(_kindIcon(e['kind'] as String?), color: Brand.green)),
                  ),
                ),
                title: Text((e['label'] ?? e['kind_label']) as String, maxLines: 2, overflow: TextOverflow.ellipsis),
                subtitle: Text('${e['camera_name']} · ${_when(e['start'] as String?)}'),
                trailing: e['alarm'] == true
                    ? Icon(e['ack'] == null ? Icons.notification_important : Icons.check_circle_outline, color: e['ack'] == null ? Colors.red : Colors.grey)
                    : null,
                onTap: () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => EventScreen(api: widget.api, event: Map<String, dynamic>.from(e)))),
              ),
          ];
          if (widget.shrink) return Column(children: items);
          return RefreshIndicator(
            onRefresh: () async {
              final next = widget.api.get('events?size=60&${widget.query}');
              setState(() {
                f = next;
              });
              await next.catchError((_) => <String, dynamic>{});
            },
            child: ListView(children: items),
          );
        },
      );
}

class EventScreen extends StatefulWidget {
  final CctvApi api;
  final Map<String, dynamic> event;
  const EventScreen({super.key, required this.api, required this.event});
  @override
  State<EventScreen> createState() => _EventScreenState();
}

class _EventScreenState extends State<EventScreen> {
  late Map<String, dynamic> e = widget.event;

  Future<void> _do(String action, [Map<String, dynamic>? extra]) async {
    try {
      final r = await widget.api.post('events/${e['id']}', {'action': action, ...?extra});
      setState(() => e = Map<String, dynamic>.from(r['event'] as Map));
    } catch (x) {
      if (mounted) _say(context, x.toString());
    }
  }

  @override
  Widget build(BuildContext context) {
    final a = (e['attrs'] ?? const {}) as Map;
    final box = a['box'] as List?;
    return Scaffold(
      appBar: AppBar(title: Text(e['kind_label'] as String? ?? 'Event')),
      body: ListView(padding: const EdgeInsets.all(12), children: [
        if (e['snapshot'] != null)
          ClipRRect(
            borderRadius: BorderRadius.circular(14),
            child: AspectRatio(
              aspectRatio: 16 / 9,
              child: LayoutBuilder(
                builder: (c, k) => Stack(fit: StackFit.expand, children: [
                  Image.network(widget.api.abs(e['snapshot'] as String), headers: widget.api.auth, fit: BoxFit.fill),
                  if (box != null && box.length == 4)
                    Positioned(
                      left: (box[0] as num).toDouble() * k.maxWidth,
                      top: (box[1] as num).toDouble() * k.maxHeight,
                      width: ((box[2] as num) - (box[0] as num)).toDouble() * k.maxWidth,
                      height: ((box[3] as num) - (box[1] as num)).toDouble() * k.maxHeight,
                      child: DecoratedBox(decoration: BoxDecoration(border: Border.all(color: Colors.amber, width: 2), borderRadius: BorderRadius.circular(4))),
                    ),
                ]),
              ),
            ),
          ),
        const SizedBox(height: 12),
        Text((e['label'] ?? '') as String, style: Theme.of(context).textTheme.titleMedium),
        Text('${e['camera_name']}${(e['zone'] ?? '') != '' ? ' · ${e['zone']}' : ''} · ${_when(e['start'] as String?)}'),
        if (a['upper'] != null || a['lower'] != null || a['color'] != null)
          Padding(
            padding: const EdgeInsets.only(top: 6),
            child: Text([
              if (a['upper'] != null) 'top: ${a['upper']}',
              if (a['lower'] != null) 'bottom: ${a['lower']}',
              if (a['color'] != null) 'colour: ${a['color']}',
              if (a['direction'] != null && a['direction'] != 'standing') 'going ${a['direction']}',
            ].join(' · ')),
          ),
        if ((e['caption'] ?? '') != '')
          Card(child: Padding(padding: const EdgeInsets.all(12), child: Text('🤖 ${e['caption']}'))),
        const SizedBox(height: 12),
        Wrap(spacing: 8, runSpacing: 8, children: [
          FilledButton.icon(
            onPressed: () => Navigator.of(context).push(MaterialPageRoute(
                builder: (_) => RecordingPlayer(api: widget.api, camId: e['camera'] as String, title: e['camera_name'] as String,
                    at: DateTime.parse(e['start'] as String).subtract(const Duration(seconds: 5))))),
            icon: const Icon(Icons.play_arrow),
            label: const Text('Play'),
          ),
          if (widget.api.canAct && e['alarm'] == true && e['ack'] == null)
            FilledButton.tonalIcon(onPressed: () => _do('ack'), icon: const Icon(Icons.check), label: const Text('Seen')),
          if (widget.api.canAct)
            FilledButton.tonalIcon(
                onPressed: () => _do('star', {'on': e['starred'] != true}),
                icon: Icon(e['starred'] == true ? Icons.star : Icons.star_border),
                label: const Text('Star')),
          if (widget.api.canAct && e['alarm'] == true)
            OutlinedButton(onPressed: () => _do('false'), child: const Text('False alarm')),
          if (widget.api.canAct && (e['caption'] ?? '') == '')
            OutlinedButton.icon(onPressed: () => _do('describe'), icon: const Icon(Icons.auto_awesome), label: const Text('Describe')),
        ]),
      ]),
    );
  }
}

/// Play the recordings of one camera from a moment: segment after segment, with sound.
class RecordingPlayer extends StatefulWidget {
  final CctvApi api;
  final String camId;
  final String title;
  final DateTime at;
  const RecordingPlayer({super.key, required this.api, required this.camId, required this.title, required this.at});
  @override
  State<RecordingPlayer> createState() => _RecordingPlayerState();
}

class _RecordingPlayerState extends State<RecordingPlayer> {
  VideoPlayerController? v;
  Map? rec;
  String? msg;
  DateTime? start;

  @override
  void initState() {
    super.initState();
    _load(widget.at);
  }

  Future<void> _load(DateTime t, {bool next = false}) async {
    try {
      final r = await widget.api.get('play?camera=${widget.camId}&t=${Uri.encodeQueryComponent(t.toUtc().toIso8601String())}${next ? '&dir=next' : ''}');
      final x = r['recording'] as Map?;
      if (x == null) {
        setState(() => msg = 'No recording from this moment.');
        return;
      }
      final old = v;
      final c = VideoPlayerController.networkUrl(Uri.parse(widget.api.abs(x['url'] as String)), httpHeaders: widget.api.auth);
      await c.initialize();
      if (!next) await c.seekTo(Duration(milliseconds: (((r['offset'] ?? 0) as num) * 1000).round()));
      c.addListener(() {
        final val = c.value;
        if (val.isInitialized && !val.isPlaying && val.position >= val.duration && val.duration > Duration.zero && rec == x) {
          rec = null;
          _load(DateTime.parse(x['end'] as String).add(const Duration(milliseconds: 100)), next: true);
        }
        if (mounted) setState(() {});
      });
      await c.play();
      if (!mounted) {
        c.dispose();
        return;
      }
      setState(() {
        v = c;
        rec = x;
        start = DateTime.parse(x['start'] as String);
        msg = null;
      });
      old?.dispose();
    } catch (e) {
      setState(() => msg = e.toString());
    }
  }

  @override
  void dispose() {
    v?.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final c = v;
    final now = c != null && start != null ? start!.add(c.value.position).toLocal() : null;
    return Scaffold(
      backgroundColor: Colors.black,
      appBar: AppBar(title: Text(widget.title), backgroundColor: Colors.black, foregroundColor: Colors.white),
      body: Column(children: [
        Expanded(
          child: Center(
            child: msg != null
                ? Text(msg!, style: const TextStyle(color: Colors.white70))
                : c == null
                    ? const CircularProgressIndicator()
                    : InteractiveViewer(maxScale: 8, child: AspectRatio(aspectRatio: c.value.aspectRatio, child: VideoPlayer(c))),
          ),
        ),
        if (c != null)
          Padding(
            padding: const EdgeInsets.all(12),
            child: Row(children: [
              IconButton(
                color: Colors.white,
                onPressed: () => c.seekTo(c.value.position - const Duration(seconds: 10)),
                icon: const Icon(Icons.replay_10),
              ),
              IconButton(
                color: Colors.white,
                iconSize: 36,
                onPressed: () => c.value.isPlaying ? c.pause() : c.play(),
                icon: Icon(c.value.isPlaying ? Icons.pause_circle : Icons.play_circle),
              ),
              IconButton(
                color: Colors.white,
                onPressed: () => c.seekTo(c.value.position + const Duration(seconds: 10)),
                icon: const Icon(Icons.forward_10),
              ),
              const SizedBox(width: 8),
              Text(now == null ? '' : DateFormat('EEE d MMM HH:mm:ss').format(now), style: const TextStyle(color: Colors.white)),
              const Spacer(),
              PopupMenuButton<double>(
                initialValue: c.value.playbackSpeed,
                onSelected: c.setPlaybackSpeed,
                itemBuilder: (_) => [for (final s in const [0.5, 1.0, 2.0, 4.0]) PopupMenuItem(value: s, child: Text('${s}×'))],
                child: Text('${c.value.playbackSpeed}×', style: const TextStyle(color: Colors.white, fontWeight: FontWeight.w700)),
              ),
            ]),
          ),
      ]),
    );
  }
}

// ───────────────────────────── arming
class _ArmTab extends StatelessWidget {
  final CctvApi api;
  final String mode;
  final ValueChanged<String> onMode;
  const _ArmTab({required this.api, required this.mode, required this.onMode});

  Future<void> _set(BuildContext context, String m) async {
    if (!api.canAct) {
      _say(context, 'Your account can only watch.');
      return;
    }
    final pin = TextEditingController();
    int minutes = 0;
    final needPin = m == 'disarmed' && api.me['pin'] == true && api.me['admin'] != true;
    final ok = await showDialog<bool>(
      context: context,
      builder: (c) => StatefulBuilder(
        builder: (c, set) => AlertDialog(
          title: Text(_modes[m]!.$2),
          content: Column(mainAxisSize: MainAxisSize.min, children: [
            DropdownButtonFormField<int>(
              value: minutes,
              decoration: const InputDecoration(labelText: 'For how long'),
              items: const [
                DropdownMenuItem(value: 0, child: Text('Until the schedule changes it')),
                DropdownMenuItem(value: 60, child: Text('1 hour')),
                DropdownMenuItem(value: 240, child: Text('4 hours')),
                DropdownMenuItem(value: 720, child: Text('12 hours')),
              ],
              onChanged: (v) => set(() => minutes = v ?? 0),
            ),
            if (needPin) TextField(controller: pin, obscureText: true, keyboardType: TextInputType.number, decoration: const InputDecoration(labelText: 'PIN')),
          ]),
          actions: [
            TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('Cancel')),
            FilledButton(onPressed: () => Navigator.pop(c, true), child: Text(m == 'disarmed' ? 'Disarm' : 'Arm')),
          ],
        ),
      ),
    );
    if (ok != true) return;
    try {
      final r = await api.post('arm', {'mode': m, if (minutes > 0) 'minutes': minutes, if (needPin) 'pin': pin.text});
      onMode((r['mode'] ?? m) as String);
      if (context.mounted) _say(context, '${_modes[m]!.$2} ✓');
    } on ApiError catch (e) {
      if (context.mounted) _say(context, e.message);
    }
  }

  @override
  Widget build(BuildContext context) => ListView(padding: const EdgeInsets.all(12), children: [
        for (final e in _modes.entries)
          Card(
            color: e.key == mode ? (e.key == 'disarmed' ? Brand.green : Colors.red.shade700) : null,
            child: ListTile(
              contentPadding: const EdgeInsets.symmetric(horizontal: 16, vertical: 10),
              leading: Icon(e.value.$1, size: 34, color: e.key == mode ? Colors.white : null),
              title: Text(e.value.$2, style: TextStyle(fontWeight: FontWeight.w800, fontSize: 18, color: e.key == mode ? Colors.white : null)),
              subtitle: Text(e.value.$3, style: TextStyle(color: e.key == mode ? Colors.white70 : null)),
              trailing: e.key == mode ? const Icon(Icons.check_circle, color: Colors.white) : null,
              onTap: e.key == mode ? null : () => _set(context, e.key),
            ),
          ),
        const Padding(
          padding: EdgeInsets.all(8),
          child: Text('Schedules and which camera alarms in which mode are set on the box: CCTV › Arming & alerts.', style: TextStyle(fontSize: 12)),
        ),
      ]);
}
