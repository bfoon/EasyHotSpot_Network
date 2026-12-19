import 'dart:async';
import 'dart:io';

import 'package:battery_plus/battery_plus.dart';
import 'package:connectivity_plus/connectivity_plus.dart';
import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';
import 'package:permission_handler/permission_handler.dart';
import 'package:photo_manager/photo_manager.dart';

import '../api.dart';
import '../brand.dart';
import '../models.dart';
import 'files_api.dart';
import 'files_ui.dart';

/// Keeps a phone folder or album in a server folder. The phone lists what it has; the box answers with what it
/// is missing; only that is sent — originals, resumable. Deleting on the phone never deletes on the box.
class BackupRunner {
  static final progress = ValueNotifier<String>('');
  static bool _running = false;
  static Timer? _timer;

  /// Automatic backups run while the app is open: at once, then every 30 minutes, and each time the app comes
  /// back to the screen (FilesHome calls [resumed]).
  static void schedule(BoxProfile box) {
    stop();
    unawaited(runAll(box, quiet: true));
    _timer = Timer.periodic(const Duration(minutes: 30), (_) => runAll(box, quiet: true));
  }

  static void resumed(BoxProfile box) => runAll(box, quiet: true);

  static void stop() {
    _timer?.cancel();
    _timer = null;
  }

  static Future<bool> _conditionsOk(Map set) async {
    if (set['paused'] == true) return false;
    if (set['wifi_only'] == true) {
      // Require a confirmed unmetered transport when the owner selected Wi-Fi only.
      final c = await Connectivity().checkConnectivity();
      final onWifi = c.contains(ConnectivityResult.wifi) || c.contains(ConnectivityResult.ethernet);
      if (!onWifi) return false;
    }
    if (set['charging_only'] == true) {
      final s = await Battery().batteryState;
      if (s != BatteryState.charging && s != BatteryState.full) return false;
    }
    return true;
  }

  /// Every automatic backup of this phone on this box (or one set when [only] is given).
  static Future<String> runAll(BoxProfile box, {bool quiet = false, String? only, Duration budget = const Duration(hours: 6)}) async {
    if (_running) return 'A backup is already running.';
    _running = true;
    final api = FilesApi(box);
    final until = DateTime.now().add(budget);
    final results = <String>[];
    try {
      final r = await api.get('backups?device=this');
      for (final set in (r['backups'] as List).cast<Map>()) {
        if (only != null && set['id'] != only) continue;
        try {
          if (only == null && (set['auto'] != true || !await _conditionsOk(set))) continue;
          results.add(await _runOne(api, set, until, automatic: only == null));
        } catch (e) {
          results.add("${set['name']}: $e");
          // Keep other folders running if this album is unavailable.
          try {
            await api.post("backups/${set['id']}", {'action': 'report', 'sent': 0, 'failed': 1,
              'note': 'Could not finish. Check phone permissions, storage and connection.'});
          } catch (_) {}
        }
      }
    } catch (e) {
      results.add('$e');
    } finally {
      _running = false;
      api.close();
      progress.value = '';
    }
    return results.isEmpty ? 'No eligible backups' : results.join('\n');
  }

  static Future<List<({String key, int size, int mtime, String rel, Future<File?> Function() file, String name})>> _list(Map set) async {
    final out = <({String key, int size, int mtime, String rel, Future<File?> Function() file, String name})>[];
    if (set['source'] == 'photos') {
      final perm = await PhotoManager.requestPermissionExtend(); // answers at once when already allowed
      if (!perm.hasAccess) throw Exception('The app may not read your photos (phone settings › apps › EasyHotSpot › permissions).');
      final albums = await PhotoManager.getAssetPathList(type: RequestType.common, hasAll: true);
      final ref = (set['source_ref'] ?? '') as String;
      final album = albums.where((a) => ref.isEmpty ? a.isAll : a.id == ref).firstOrNull;
      if (album == null) throw Exception('Album unavailable. Check permissions or select it again.');
      final n = await album.assetCountAsync;
      for (var page = 0; page * 500 < n; page++) {
        for (final a in await album.getAssetListPaged(page: page, size: 500)) {
          final d = a.createDateTime;
          out.add((
            key: 'asset:${a.id}',
            size: 0,
            mtime: a.modifiedDateTime.millisecondsSinceEpoch ~/ 1000,
            rel: '${d.year}/${d.year}-${d.month.toString().padLeft(2, '0')}', // tidy: one folder per month
            file: () => a.originFile, // the original, untouched (EXIF and place kept)
            name: (a.title ?? '').trim().isNotEmpty ? a.title! :
                (a.type == AssetType.video ? 'video-${a.id}.mp4' : 'photo-${a.id}.jpg'),
          ));
        }
      }
    } else {
      final path = (set['source_ref'] ?? '') as String;
      if (set['source'] != 'folder' || path.isEmpty || path == '/') {
        throw Exception('Select a valid backup folder.');
      }
      final root = Directory(path);
      if (!await root.exists()) throw Exception('The phone folder ${root.path} is gone.');
      await for (final e in root.list(recursive: true, followLinks: false)) {
        if (e is! File) continue;
        final rel = e.path.substring(root.path.length).replaceAll('\\', '/');
        final name = rel.split('/').last;
        if (name.startsWith('.')) continue;
        final st = await e.stat();
        final dir = rel.contains('/') ? rel.substring(1, rel.lastIndexOf('/').clamp(1, rel.length)) : '';
        out.add((key: 'path:$rel', size: st.size, mtime: st.modified.millisecondsSinceEpoch ~/ 1000, rel: dir, file: () async => e, name: name));
      }
    }
    return out;
  }

  static Future<String> _runOne(FilesApi api, Map set, DateTime until, {required bool automatic}) async {
    final id = set['id'] as String;
    progress.value = '${set['name']}: looking for new files…';
    final items = await _list(set);
    final need = <String>{};
    for (var i = 0; i < items.length; i += 5000) {
      final chunk = items.sublist(i, (i + 5000).clamp(0, items.length));
      final r = await api.post('backups/$id', {
        'action': 'plan',
        'items': [for (final x in chunk) {'key': x.key, 'size': x.size, 'mtime': x.mtime}]
      });
      need.addAll((r['need'] as List).cast<String>());
    }
    var sent = 0, failed = 0;
    String? firstError;
    final todo = items.where((x) => need.contains(x.key)).toList();
    // three files travel at once: a phone's upload is rarely limited by one file, but by the round trips
    var next = 0;
    Future<void> worker() async {
      while (next < todo.length && !DateTime.now().isAfter(until)) {
        if (automatic && !await _conditionsOk(set)) return;
        if (next >= todo.length) return;
        final x = todo[next++];
        progress.value = '${set['name']}: ${sent + failed + 1} of ${todo.length} · ${x.name}';
        try {
          final f = await x.file();
          if (f == null) throw Exception('the phone could not open ${x.name}');
          await api.upload(f, name: x.name, backup: id, key: x.key, rel: x.rel, mtime: x.mtime);
          sent++;
        } catch (e) {
          failed++;
          firstError ??= '$e';
          if (e is ApiError && (e.status == 403 || e.status == 404)) {
            next = todo.length; // the set or its folder is gone: stop, and say why
          }
        }
      }
    }

    await Future.wait([worker(), worker(), worker()]);
    final left = todo.length - sent - failed;
    final note = todo.isEmpty
        ? 'Up to date'
        : '$sent sent${failed > 0 ? ', $failed failed ($firstError)' : ''}${left > 0 ? ', $left left for next time' : ''}';
    await api.post('backups/$id', {'action': 'report', 'sent': sent, 'failed': failed, 'note': note});
    return note;
  }
}

class BackupView extends StatefulWidget {
  final FilesApi api;
  final BoxProfile box;
  final Map me;
  const BackupView({super.key, required this.api, required this.box, required this.me});
  @override
  State<BackupView> createState() => _BackupViewState();
}

class _BackupViewState extends State<BackupView> {
  List<Map>? sets;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    try {
      final r = await widget.api.get('backups?device=this');
      if (mounted) setState(() => sets = (r['backups'] as List).cast<Map>());
    } catch (e) {
      if (mounted) say(context, '$e');
    }
  }

  Future<void> _now(Map s) async {
    say(context, 'Backing up ${s['name']}…');
    final r = await BackupRunner.runAll(widget.box, only: s['id'] as String);
    if (mounted) say(context, r);
    _load();
  }

  Future<void> _update(Map s, Map<String, dynamic> body) async {
    await widget.api.post('backups/${s['id']}', {'action': 'update', ...body});
    _load();
  }

  Future<void> _add() async {
    final made = await Navigator.of(context).push<String>(MaterialPageRoute(builder: (_) => _NewBackup(api: widget.api, me: widget.me)));
    if (made != null) {
      await _load();
      if (mounted) {
        await BackupRunner.runAll(widget.box, quiet: true);
        if (mounted) await _load();
      }
    }
  }

  @override
  Widget build(BuildContext context) => Scaffold(
        appBar: AppBar(title: const Text('Phone backup')),
        floatingActionButton: FloatingActionButton.extended(onPressed: _add, icon: const Icon(Icons.add), label: const Text('Back up a folder')),
        body: RefreshIndicator(
          onRefresh: _load,
          child: ListView(padding: const EdgeInsets.fromLTRB(12, 8, 12, 100), children: [
            ValueListenableBuilder<String>(
              valueListenable: BackupRunner.progress,
              builder: (_, v, __) => v.isEmpty
                  ? const SizedBox()
                  : Card(child: ListTile(leading: const SizedBox(width: 22, height: 22, child: CircularProgressIndicator(strokeWidth: 2.5)), title: Text(v, maxLines: 2))),
            ),
            Card(
              child: Padding(
                padding: const EdgeInsets.all(14),
                child: Row(children: [
                  const Icon(Icons.verified_user_outlined, color: Brand.green, size: 30),
                  const SizedBox(width: 12),
                  Expanded(
                    child: Text('Your photos and files go to your own server, as originals, through the private tunnel. '
                        'Deleting something on the phone never deletes it on the server.', style: Theme.of(context).textTheme.bodySmall),
                  ),
                ]),
              ),
            ),
            if (sets == null) const Padding(padding: EdgeInsets.all(40), child: Center(child: CircularProgressIndicator())),
            if (sets != null && sets!.isEmpty)
              const Padding(
                padding: EdgeInsets.all(30),
                child: Column(children: [
                  Icon(Icons.backup_outlined, size: 56),
                  SizedBox(height: 10),
                  Text('Nothing backed up yet', style: TextStyle(fontWeight: FontWeight.w700)),
                  SizedBox(height: 4),
                  Text('Choose your camera photos, WhatsApp media, Documents — any folder — and a folder on the server.', textAlign: TextAlign.center),
                ]),
              ),
            for (final s in sets ?? <Map>[])
              Card(
                child: Padding(
                  padding: const EdgeInsets.fromLTRB(14, 12, 8, 8),
                  child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                    Row(children: [
                      Icon(s['source'] == 'photos' ? Icons.photo_library_outlined : Icons.folder_outlined, color: Brand.green),
                      const SizedBox(width: 10),
                      Expanded(
                        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                          Text(s['name'] as String, style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 16)),
                          Text('→ ${s['folder_name']} · ${s['files']} files · ${fsize(s['bytes'] as num)}', style: Theme.of(context).textTheme.bodySmall),
                        ]),
                      ),
                      FilledButton.tonal(onPressed: () => _now(s), child: const Text('Back up now')),
                    ]),
                    const SizedBox(height: 6),
                    Text(
                        '${s['last_ok'] != null ? 'Last complete ${ago(s['last_ok'] as String?)}' : 'Not complete yet'}${(s['status'] ?? '') != '' ? ' · ${s['status']}' : ''}',
                        style: Theme.of(context).textTheme.bodySmall),
                    SwitchListTile(
                      contentPadding: EdgeInsets.zero,
                      dense: true,
                      title: const Text('Automatically'),
                      subtitle: const Text('Whenever the app is open, and every half hour while it stays open'),
                      value: s['auto'] == true && s['paused'] != true,
                      onChanged: (v) => _update(s, {'auto': v, 'paused': false}),
                    ),
                    SwitchListTile(
                      contentPadding: EdgeInsets.zero,
                      dense: true,
                      title: const Text('Only on Wi-Fi'),
                      value: s['wifi_only'] == true,
                      onChanged: (v) => _update(s, {'wifi_only': v}),
                    ),
                    SwitchListTile(
                      contentPadding: EdgeInsets.zero,
                      dense: true,
                      title: const Text('Only while charging'),
                      value: s['charging_only'] == true,
                      onChanged: (v) => _update(s, {'charging_only': v}),
                    ),
                    Align(
                      alignment: Alignment.centerRight,
                      child: TextButton.icon(
                        icon: const Icon(Icons.stop_circle_outlined),
                        label: const Text('Stop this backup'),
                        onPressed: () async {
                          final ok = await showDialog<bool>(
                              context: context,
                              builder: (d) => AlertDialog(
                                    title: const Text('Stop this backup?'),
                                    content: const Text('The files already on the server stay there.'),
                                    actions: [
                                      TextButton(onPressed: () => Navigator.pop(d, false), child: const Text('Cancel')),
                                      FilledButton(onPressed: () => Navigator.pop(d, true), child: const Text('Stop')),
                                    ],
                                  ));
                          if (ok == true) {
                            await widget.api.post('backups/${s['id']}', {'action': 'delete'});
                            _load();
                          }
                        },
                      ),
                    ),
                  ]),
                ),
              ),
          ]),
        ),
      );
}

class _NewBackup extends StatefulWidget {
  final FilesApi api;
  final Map me;
  const _NewBackup({required this.api, required this.me});
  @override
  State<_NewBackup> createState() => _NewBackupState();
}

class _NewBackupState extends State<_NewBackup> {
  String source = 'photos';
  String? album, albumName, path;
  String? folder, folderName;
  String newFolder = '';
  bool wifi = true, charging = false, auto = true, busy = false;
  List<AssetPathEntity> albums = [];

  @override
  void initState() {
    super.initState();
    folder = (widget.me['root'] as Map)['id'] as String;
    folderName = 'My files';
    newFolder = 'Phone camera';
    _albums();
  }

  Future<void> _albums() async {
    final p = await PhotoManager.requestPermissionExtend();
    if (!p.hasAccess) return;
    final list = await PhotoManager.getAssetPathList(type: RequestType.common, hasAll: true);
    if (mounted) setState(() => albums = list);
  }

  Future<void> _pickPhoneFolder() async {
    if (Platform.isAndroid) {
      // reading any folder (WhatsApp, Documents, Downloads…) needs "All files access" on Android 11+
      if (!await Permission.manageExternalStorage.isGranted) {
        final ok = await showDialog<bool>(
          context: context,
          builder: (d) => AlertDialog(
            title: const Text('Allow access to your files'),
            content: const Text('To back up a folder, Android asks you to allow EasyHotSpot to read your files. '
                'The files only ever go to your own server.'),
            actions: [
              TextButton(onPressed: () => Navigator.pop(d, false), child: const Text('Not now')),
              FilledButton(onPressed: () => Navigator.pop(d, true), child: const Text('Allow')),
            ],
          ),
        );
        if (ok != true) return;
        await Permission.manageExternalStorage.request();
        if (!await Permission.manageExternalStorage.isGranted) await Permission.storage.request();
      }
    }
    final p = await FilePicker.platform.getDirectoryPath(dialogTitle: 'Folder to back up');
    if (p != null && mounted) {
      setState(() {
        path = p;
        final n = p.split('/').where((x) => x.isNotEmpty).lastOrNull ?? 'Phone folder';
        newFolder = n;
      });
    }
  }

  Future<void> _create() async {
    if (source == 'folder' && path == null) {
      say(context, 'Choose a folder on the phone first');
      return;
    }
    setState(() => busy = true);
    try {
      final saved = await widget.api.post('backups', {
        'name': source == 'photos' ? (albumName ?? 'Camera & photos') : newFolder,
        'source': source,
        'source_ref': source == 'photos' ? (album ?? '') : path,
        'folder': folder,
        'new_folder': newFolder.trim(),
        'auto': auto,
        'wifi_only': wifi,
        'charging_only': charging,
      });
      if (mounted) Navigator.pop(context, (saved['backup'] as Map)['id'] as String);
    } catch (e) {
      if (mounted) say(context, '$e');
    } finally {
      if (mounted) setState(() => busy = false);
    }
  }

  @override
  Widget build(BuildContext context) => Scaffold(
        appBar: AppBar(title: const Text('New backup')),
        body: ListView(padding: const EdgeInsets.all(16), children: [
          const Text('1 · What to back up', style: TextStyle(fontWeight: FontWeight.w700, fontSize: 16)),
          const SizedBox(height: 8),
          SegmentedButton<String>(
            segments: const [
              ButtonSegment(value: 'photos', icon: Icon(Icons.photo_library_outlined), label: Text('Photos & videos')),
              ButtonSegment(value: 'folder', icon: Icon(Icons.folder_outlined), label: Text('A folder')),
            ],
            selected: {source},
            onSelectionChanged: (s) => setState(() {
              source = s.first;
              newFolder = source == 'photos' ? 'Phone camera' : (path?.split('/').lastOrNull ?? 'Phone folder');
            }),
          ),
          const SizedBox(height: 10),
          if (source == 'photos')
            DropdownButtonFormField<String>(
              initialValue: album ?? '',
              decoration: const InputDecoration(labelText: 'Album', border: OutlineInputBorder()),
              items: [
                const DropdownMenuItem(value: '', child: Text('All photos and videos')),
                for (final a in albums.where((a) => !a.isAll)) DropdownMenuItem(value: a.id, child: Text(a.name)),
              ],
              onChanged: (v) => setState(() {
                album = v;
                albumName = v == null || v.isEmpty ? null : albums.firstWhere((a) => a.id == v).name;
                newFolder = albumName ?? 'Phone camera';
              }),
            )
          else
            ListTile(
              shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12), side: BorderSide(color: Theme.of(context).colorScheme.outlineVariant)),
              leading: const Icon(Icons.folder_open),
              title: Text(path ?? 'Choose a folder on the phone'),
              subtitle: const Text('e.g. WhatsApp media, Documents, Download'),
              onTap: _pickPhoneFolder,
            ),
          const SizedBox(height: 22),
          const Text('2 · Where on the server', style: TextStyle(fontWeight: FontWeight.w700, fontSize: 16)),
          const SizedBox(height: 8),
          ListTile(
            shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12), side: BorderSide(color: Theme.of(context).colorScheme.outlineVariant)),
            leading: const Icon(Icons.folder, color: Color(0xFFE2A40C)),
            title: Text(folderName ?? ''),
            subtitle: const Text('Tap to choose another folder'),
            onTap: () async {
              final to = await pickFolder(context, widget.api, title: 'Back up into', ok: 'Use');
              if (to != null && mounted) {
                final d = await widget.api.get('folders/$to?limit=1');
                setState(() {
                  folder = to;
                  folderName = (d['folder'] as Map)['name'] as String;
                });
              }
            },
          ),
          const SizedBox(height: 8),
          TextFormField(
            key: ValueKey('nf-$source-$albumName-$path'),
            initialValue: newFolder,
            decoration: InputDecoration(labelText: 'New folder inside it (empty = put files straight into “$folderName”)', border: const OutlineInputBorder()),
            onChanged: (v) => newFolder = v,
          ),
          if (source == 'photos')
            const Padding(padding: EdgeInsets.only(top: 6), child: Text('Photos are sorted by month: 2026 › 2026-07 …')),
          const SizedBox(height: 22),
          const Text('3 · When', style: TextStyle(fontWeight: FontWeight.w700, fontSize: 16)),
          SwitchListTile(contentPadding: EdgeInsets.zero, title: const Text('Automatically'), subtitle: const Text('New photos and files go on their own'), value: auto, onChanged: (v) => setState(() => auto = v)),
          SwitchListTile(contentPadding: EdgeInsets.zero, title: const Text('Only on Wi-Fi'), value: wifi, onChanged: (v) => setState(() => wifi = v)),
          SwitchListTile(contentPadding: EdgeInsets.zero, title: const Text('Only while charging'), value: charging, onChanged: (v) => setState(() => charging = v)),
          const SizedBox(height: 16),
          FilledButton.icon(
            onPressed: busy ? null : _create,
            icon: busy ? const SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2)) : const Icon(Icons.backup),
            label: const Text('Start backing up'),
            style: FilledButton.styleFrom(minimumSize: const Size.fromHeight(50)),
          ),
        ]),
      );
}
