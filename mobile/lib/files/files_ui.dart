import 'dart:io';

import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:open_filex/open_filex.dart';
import 'package:share_plus/share_plus.dart';
import 'package:video_player/video_player.dart';

import '../api.dart';
import '../brand.dart';
import '../models.dart';
import 'backup.dart';
import 'chat.dart';
import 'chat_alerts.dart';
import 'files_api.dart';

IconData kindIcon(String? k) => switch (k) {
      'image' => Icons.image_outlined,
      'video' => Icons.movie_outlined,
      'audio' => Icons.music_note_outlined,
      'pdf' => Icons.picture_as_pdf_outlined,
      'doc' => Icons.description_outlined,
      'sheet' => Icons.table_chart_outlined,
      'slides' => Icons.slideshow_outlined,
      'archive' => Icons.folder_zip_outlined,
      'code' => Icons.code,
      _ => Icons.insert_drive_file_outlined,
    };

Color kindColor(String? k) => switch (k) {
      'image' => Brand.green,
      'video' => const Color(0xFF0C4DA2),
      'audio' => const Color(0xFF7B4BB7),
      'pdf' => const Color(0xFFCE1126),
      'doc' || 'sheet' || 'slides' || 'code' => const Color(0xFFC98900),
      'archive' => const Color(0xFF1A9AA0),
      _ => Colors.grey,
    };

void say(BuildContext c, String t) {
  if (!c.mounted) return;
  ScaffoldMessenger.of(c)
    ..hideCurrentSnackBar()
    ..showSnackBar(SnackBar(content: Text(t)));
}

Future<String?> askText(BuildContext c, String title, {String value = '', String ok = 'Save', String hint = ''}) {
  final t = TextEditingController(text: value);
  return showDialog<String>(
    context: c,
    builder: (d) => AlertDialog(
      title: Text(title),
      content: TextField(controller: t, autofocus: true, decoration: InputDecoration(hintText: hint), onSubmitted: (v) => Navigator.pop(d, v.trim())),
      actions: [
        TextButton(onPressed: () => Navigator.pop(d), child: const Text('Cancel')),
        FilledButton(onPressed: () => Navigator.pop(d, t.text.trim()), child: Text(ok)),
      ],
    ),
  );
}

/// The file server's home on the phone: files, photos, chat, phone backup.
class FilesHome extends StatefulWidget {
  final BoxProfile box;
  final bool standalone; // a "files only" person: this is the whole app for them
  const FilesHome({super.key, required this.box, this.standalone = false});
  @override
  State<FilesHome> createState() => _FilesHomeState();
}

class _FilesHomeState extends State<FilesHome> with WidgetsBindingObserver {
  late final FilesApi api = FilesApi(widget.box);
  Map<String, dynamic>? me;
  String? err;
  int tab = 0;
  int unread = 0;
  bool _alerts = false;

  @override
  void initState() {
    super.initState();
    _load();
    ChatAlerts.i.unread.addListener(_badge);
    ChatAlerts.i.pushBanner(_banner);
    BackupRunner.schedule(widget.box); // automatic backups while the app is open
    WidgetsBinding.instance.addObserver(this);
  }

  Future<void> _load() async {
    try {
      final m = await api.get('me');
      if (mounted) {
        setState(() {
          me = m;
          unread = (m['unread'] ?? 0) as int;
          err = null;
        });
        if (m['chat'] == true && !_alerts) {
          _alerts = true;
          ChatAlerts.i.start(widget.box); // a sound for new messages wherever you are in the app
        }
      }
      BackupRunner.runAll(widget.box, quiet: true); // catch up now that the app is open
    } catch (e) {
      if (mounted) setState(() => err = '$e');
    }
  }

  void _badge() {
    if (mounted) setState(() => unread = ChatAlerts.i.unread.value);
  }

  /// A message from a chat that is not on screen: a banner with Open.
  void _banner(Map m) {
    if (!mounted || me == null) return;
    final who = '${m['sender'] ?? ''}', title = '${m['title'] ?? 'Chat'}';
    ScaffoldMessenger.of(context)
      ..hideCurrentSnackBar()
      ..showSnackBar(SnackBar(
        content: Text('💬 $title${who.isNotEmpty && who != title ? ' · $who' : ''}: ${m['text'] ?? ''}',
            maxLines: 2, overflow: TextOverflow.ellipsis),
        action: SnackBarAction(
          label: 'Open',
          onPressed: () => Navigator.of(context).push(MaterialPageRoute(
              builder: (_) => ChatScreen(api: api, me: me!, chat: {'id': m['chat'], 'title': title, 'kind': 'direct'}))),
        ),
      ));
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState s) {
    if (s == AppLifecycleState.resumed) BackupRunner.resumed(widget.box); // catch up with new photos
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    BackupRunner.stop();
    ChatAlerts.i.unread.removeListener(_badge);
    ChatAlerts.i.popBanner(_banner);
    if (_alerts) ChatAlerts.i.stop();
    api.close();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    if (me == null) {
      return Scaffold(
        appBar: AppBar(title: const Text('Files')),
        body: Center(
          child: err == null
              ? const CircularProgressIndicator()
              : Padding(
                  padding: const EdgeInsets.all(28),
                  child: Column(mainAxisSize: MainAxisSize.min, children: [
                    const Icon(Icons.folder_off_outlined, size: 48),
                    const SizedBox(height: 10),
                    Text(err!, textAlign: TextAlign.center),
                    const SizedBox(height: 10),
                    FilledButton.tonal(onPressed: () {
                        setState(() => err = null);
                        _load();
                      }, child: const Text('Try again')),
                  ]),
                ),
        ),
      );
    }
    final pages = [
      FolderView(api: api, folderId: (me!['root'] as Map)['id'] as String, me: me!, top: true),
      PhotosView(api: api),
      if (me!['chat'] == true) ChatList(api: api, me: me!),
      if (me!['backup'] == true) BackupView(api: api, box: widget.box, me: me!),
    ];
    final i = tab.clamp(0, pages.length - 1);
    return Scaffold(
      body: pages[i],
      bottomNavigationBar: NavigationBar(
        selectedIndex: i,
        onDestinationSelected: (x) => setState(() => tab = x),
        destinations: [
          const NavigationDestination(icon: Icon(Icons.folder_outlined), selectedIcon: Icon(Icons.folder), label: 'Files'),
          const NavigationDestination(icon: Icon(Icons.photo_library_outlined), selectedIcon: Icon(Icons.photo_library), label: 'Photos'),
          if (me!['chat'] == true)
            NavigationDestination(
                icon: Badge(isLabelVisible: unread > 0, label: Text('$unread'), child: const Icon(Icons.chat_bubble_outline)),
                selectedIcon: const Icon(Icons.chat_bubble),
                label: 'Chat'),
          if (me!['backup'] == true) const NavigationDestination(icon: Icon(Icons.backup_outlined), selectedIcon: Icon(Icons.backup), label: 'Backup'),
        ],
      ),
    );
  }
}

// ───────────────────────────── folders
class FolderView extends StatefulWidget {
  final FilesApi api;
  final String folderId;
  final Map me;
  final bool top;
  final String? title;
  const FolderView({super.key, required this.api, required this.folderId, required this.me, this.top = false, this.title});
  @override
  State<FolderView> createState() => _FolderViewState();
}

class _FolderViewState extends State<FolderView> {
  Map<String, dynamic>? d;
  String? err;
  bool grid = true;
  final Map<String, double> sending = {};

  FilesApi get api => widget.api;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    try {
      final r = await api.get('folders/${widget.folderId}?sort=-updated');
      if (mounted) {
        setState(() {
          d = r;
          err = null;
        });
      }
    } catch (e) {
      if (mounted) setState(() => err = '$e');
    }
  }

  bool get canEdit => d != null && (d!['folder'] as Map)['level'] != 'view';

  Future<void> _upload() async {
    final r = await FilePicker.platform.pickFiles(allowMultiple: true, withData: false);
    if (r == null) return;
    final files = r.files.where((pf) => pf.path != null).toList();
    setState(() {
      for (final pf in files) {
        sending[pf.name] = 0;
      }
    });
    var next = 0;
    Future<void> worker() async {           // three at a time: much faster through the tunnel than one by one
      while (next < files.length) {
        final pf = files[next++];
        try {
          await api.upload(File(pf.path!), folder: widget.folderId, name: pf.name, onProgress: (s, t) {
            if (mounted) setState(() => sending[pf.name] = t == 0 ? 1 : s / t);
          });
        } catch (e) {
          if (mounted) say(context, '${pf.name}: $e');
        }
        if (mounted) setState(() => sending.remove(pf.name));
      }
    }

    await Future.wait([worker(), worker(), worker()]);
    _load();
  }

  Future<void> _newFolder() async {
    final n = await askText(context, 'New folder', value: 'New folder', ok: 'Create');
    if (n == null || n.isEmpty) return;
    try {
      await api.post('folders', {'parent': widget.folderId, 'name': n});
      _load();
    } catch (e) {
      if (mounted) say(context, '$e');
    }
  }

  void _openFolder(Map f) => Navigator.of(context).push(MaterialPageRoute(
      builder: (_) => FolderView(api: api, folderId: f['id'] as String, me: widget.me, title: f['name'] as String)));

  @override
  Widget build(BuildContext context) {
    final folders = (d?['folders'] as List? ?? []).cast<Map>();
    final files = (d?['files'] as List? ?? []).cast<Map>();
    final teams = widget.top ? (widget.me['teams'] as List).cast<Map>() : <Map>[];
    return Scaffold(
      appBar: AppBar(
        title: Text(widget.title ?? (widget.top ? 'My files' : (d?['folder']?['name'] ?? '') as String)),
        actions: [
          IconButton(
              tooltip: 'Search',
              icon: const Icon(Icons.search),
              onPressed: () => showSearch(context: context, delegate: _Search(api, widget.me))),
          IconButton(
              tooltip: grid ? 'List' : 'Tiles',
              icon: Icon(grid ? Icons.view_list_outlined : Icons.grid_view),
              onPressed: () => setState(() => grid = !grid)),
          if (widget.top)
            PopupMenuButton<String>(
              onSelected: (v) => Navigator.of(context).push(MaterialPageRoute(builder: (_) => _FlatList(api: api, me: widget.me, view: v))),
              itemBuilder: (_) => const [
                PopupMenuItem(value: 'recent', child: Text('Recent')),
                PopupMenuItem(value: 'starred', child: Text('Starred')),
                PopupMenuItem(value: 'shared', child: Text('Shared with me')),
                PopupMenuItem(value: 'trash', child: Text('Bin')),
              ],
            ),
        ],
      ),
      floatingActionButton: canEdit
          ? FloatingActionButton(
              onPressed: () => showModalBottomSheet(
                context: context,
                showDragHandle: true,
                builder: (c) => SafeArea(
                  child: Wrap(children: [
                    ListTile(leading: const Icon(Icons.upload_file), title: const Text('Upload from the phone'),
                        subtitle: const Text('Any size · originals, full quality'), onTap: () {
                          Navigator.pop(c);
                          _upload();
                        }),
                    ListTile(leading: const Icon(Icons.create_new_folder_outlined), title: const Text('New folder'),
                        onTap: () {
                          Navigator.pop(c);
                          _newFolder();
                        }),
                  ]),
                ),
              ),
              child: const Icon(Icons.add),
            )
          : null,
      body: err != null
          ? Center(child: Padding(padding: const EdgeInsets.all(24), child: Text(err!, textAlign: TextAlign.center)))
          : d == null
              ? const Center(child: CircularProgressIndicator())
              : RefreshIndicator(
                  onRefresh: _load,
                  child: CustomScrollView(slivers: [
                    if (widget.top) SliverToBoxAdapter(child: _Quota(me: widget.me)),
                    if (sending.isNotEmpty)
                      SliverToBoxAdapter(
                        child: Card(
                          margin: const EdgeInsets.all(10),
                          child: Column(children: [
                            for (final e in sending.entries)
                              ListTile(
                                dense: true,
                                leading: const Icon(Icons.cloud_upload_outlined),
                                title: Text(e.key, maxLines: 1, overflow: TextOverflow.ellipsis),
                                subtitle: LinearProgressIndicator(value: e.value),
                              ),
                          ]),
                        ),
                      ),
                    if (teams.isNotEmpty) ...[
                      const SliverToBoxAdapter(child: _Head('Team folders')),
                      SliverList.list(children: [
                        for (final t in teams)
                          ListTile(
                            leading: const CircleAvatar(child: Icon(Icons.groups_outlined)),
                            title: Text(t['name'] as String),
                            trailing: const Icon(Icons.chevron_right),
                            onTap: () => _openFolder(t),
                          ),
                      ]),
                    ],
                    if (folders.isNotEmpty) ...[
                      const SliverToBoxAdapter(child: _Head('Folders')),
                      SliverList.list(children: [
                        for (final f in folders)
                          ListTile(
                            leading: Icon(Icons.folder, color: _hex(f['color']) ?? const Color(0xFFE2A40C), size: 34),
                            title: Text(f['name'] as String),
                            subtitle: Text('${f['files']} files${(f['folders'] ?? 0) > 0 ? ' · ${f['folders']} folders' : ''}'),
                            onTap: () => _openFolder(f),
                            onLongPress: () => _folderSheet(f),
                          ),
                      ]),
                    ],
                    if (files.isNotEmpty) const SliverToBoxAdapter(child: _Head('Files')),
                    if (files.isNotEmpty && grid)
                      SliverPadding(
                        padding: const EdgeInsets.symmetric(horizontal: 8),
                        sliver: SliverGrid.builder(
                          gridDelegate: const SliverGridDelegateWithMaxCrossAxisExtent(maxCrossAxisExtent: 170, mainAxisSpacing: 8, crossAxisSpacing: 8, childAspectRatio: .82),
                          itemCount: files.length,
                          itemBuilder: (c, i) => _Tile(api: api, f: files[i], onTap: () => openFile(context, api, files, i, widget.me, _load), onLong: () => fileSheet(context, api, files[i], widget.me, _load)),
                        ),
                      ),
                    if (files.isNotEmpty && !grid)
                      SliverList.builder(
                        itemCount: files.length,
                        itemBuilder: (c, i) => FileRow(api: api, f: files[i], onTap: () => openFile(context, api, files, i, widget.me, _load), onMore: () => fileSheet(context, api, files[i], widget.me, _load)),
                      ),
                    if (files.isEmpty && folders.isEmpty)
                      SliverFillRemaining(
                        hasScrollBody: false,
                        child: Center(
                          child: Column(mainAxisSize: MainAxisSize.min, children: [
                            Icon(Icons.cloud_upload_outlined, size: 54, color: Theme.of(context).colorScheme.outline),
                            const SizedBox(height: 8),
                            Text(canEdit ? 'Empty — press + to add files' : 'Nothing here yet'),
                          ]),
                        ),
                      ),
                    const SliverToBoxAdapter(child: SizedBox(height: 90)),
                  ]),
                ),
    );
  }

  Future<void> _folderSheet(Map f) async {
    final a = await showModalBottomSheet<String>(
      context: context,
      showDragHandle: true,
      builder: (c) => SafeArea(
        child: Wrap(children: [
          ListTile(leading: const Icon(Icons.drive_file_rename_outline), title: const Text('Rename'), onTap: () => Navigator.pop(c, 'rename')),
          ListTile(leading: const Icon(Icons.link), title: const Text('Share link'), onTap: () => Navigator.pop(c, 'link')),
          ListTile(leading: const Icon(Icons.delete_outline), title: const Text('Delete'), onTap: () => Navigator.pop(c, 'trash')),
        ]),
      ),
    );
    if (a == null || !mounted) return;
    try {
      if (a == 'rename') {
        final n = await askText(context, 'Rename folder', value: f['name'] as String);
        if (n == null || n.isEmpty) return;
        await api.post('folders/${f['id']}/action', {'action': 'rename', 'name': n});
      } else if (a == 'trash') {
        await api.post('folders/${f['id']}/action', {'action': 'trash'});
        if (mounted) say(context, 'Moved to the bin');
      } else if (a == 'link') {
        if (mounted) await shareLink(context, api, folder: f['id'] as String);
      }
      _load();
    } catch (e) {
      if (mounted) say(context, '$e');
    }
  }
}

Color? _hex(dynamic h) {
  final s = (h ?? '') as String;
  if (!RegExp(r'^#[0-9a-fA-F]{6}$').hasMatch(s)) return null;
  return Color(int.parse('FF${s.substring(1)}', radix: 16));
}

class _Head extends StatelessWidget {
  final String t;
  const _Head(this.t);
  @override
  Widget build(BuildContext context) => Padding(
        padding: const EdgeInsets.fromLTRB(16, 14, 16, 6),
        child: Text(t.toUpperCase(), style: Theme.of(context).textTheme.labelSmall?.copyWith(letterSpacing: 1.1)),
      );
}

class _Quota extends StatelessWidget {
  final Map me;
  const _Quota({required this.me});
  @override
  Widget build(BuildContext context) {
    final q = (me['quota'] ?? 0) as num, u = (me['used'] ?? 0) as num;
    return Card(
      margin: const EdgeInsets.fromLTRB(12, 8, 12, 4),
      child: Padding(
        padding: const EdgeInsets.all(14),
        child: Row(children: [
          const Icon(Icons.shield_outlined, color: Brand.green),
          const SizedBox(width: 10),
          Expanded(
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text(q > 0 ? '${fsize(u)} of ${fsize(q)} used' : '${fsize(u)} in your files', style: const TextStyle(fontWeight: FontWeight.w600)),
              if (q > 0) ...[
                const SizedBox(height: 6),
                ClipRRect(borderRadius: BorderRadius.circular(6), child: LinearProgressIndicator(value: (u / q).clamp(0, 1).toDouble(), minHeight: 6)),
              ],
              const SizedBox(height: 4),
              Text('On your own server, through your private tunnel', style: Theme.of(context).textTheme.bodySmall),
            ]),
          ),
        ]),
      ),
    );
  }
}

class FileThumb extends StatelessWidget {
  final FilesApi api;
  final Map f;
  final double size;
  final BoxFit fit;
  const FileThumb({super.key, required this.api, required this.f, this.size = 40, this.fit = BoxFit.cover});
  @override
  Widget build(BuildContext context) {
    if (f['thumb'] == true) {
      return Image.network(api.thumbUrl(f['id'] as String), headers: api.auth, fit: fit, width: size, height: size,
          errorBuilder: (_, __, ___) => Icon(kindIcon(f['kind'] as String?), color: kindColor(f['kind'] as String?)));
    }
    return SizedBox(width: size, height: size, child: Icon(kindIcon(f['kind'] as String?), color: kindColor(f['kind'] as String?), size: size * .6));
  }
}

class _Tile extends StatelessWidget {
  final FilesApi api;
  final Map f;
  final VoidCallback onTap, onLong;
  const _Tile({required this.api, required this.f, required this.onTap, required this.onLong});
  @override
  Widget build(BuildContext context) => Card(
        clipBehavior: Clip.antiAlias,
        margin: EdgeInsets.zero,
        child: InkWell(
          onTap: onTap,
          onLongPress: onLong,
          child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
            Expanded(
              child: Stack(fit: StackFit.expand, children: [
                Container(color: Theme.of(context).colorScheme.surfaceContainerHighest, child: FileThumb(api: api, f: f, size: 120)),
                if (f['kind'] == 'video') const Center(child: Icon(Icons.play_circle_fill, color: Colors.white, size: 36)),
                if (f['starred'] == true) const Positioned(top: 6, right: 6, child: Icon(Icons.star, color: Colors.amber, size: 18)),
              ]),
            ),
            Padding(
              padding: const EdgeInsets.fromLTRB(8, 6, 8, 8),
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Text(f['name'] as String, maxLines: 1, overflow: TextOverflow.ellipsis, style: const TextStyle(fontWeight: FontWeight.w600, fontSize: 13)),
                Text('${fsize(f['size'] as num)} · ${ago(f['updated'] as String?)}', style: Theme.of(context).textTheme.bodySmall, maxLines: 1),
              ]),
            ),
          ]),
        ),
      );
}

class FileRow extends StatelessWidget {
  final FilesApi api;
  final Map f;
  final VoidCallback onTap;
  final VoidCallback? onMore;
  const FileRow({super.key, required this.api, required this.f, required this.onTap, this.onMore});
  @override
  Widget build(BuildContext context) => ListTile(
        leading: ClipRRect(borderRadius: BorderRadius.circular(8), child: FileThumb(api: api, f: f, size: 44)),
        title: Text(f['name'] as String, maxLines: 1, overflow: TextOverflow.ellipsis),
        subtitle: Text('${fsize(f['size'] as num)} · ${f['folder_name'] ?? ago(f['updated'] as String?)}', maxLines: 1),
        trailing: onMore == null ? null : IconButton(icon: const Icon(Icons.more_vert), onPressed: onMore),
        onTap: onTap,
        onLongPress: onMore,
      );
}

// ───────────────────────────── open, actions, links
Future<void> openFile(BuildContext context, FilesApi api, List<Map> list, int i, Map me, VoidCallback reload) async {
  final f = list[i];
  final k = f['kind'];
  if (k == 'image' || k == 'video') {
    final media = list.where((x) => x['kind'] == 'image' || x['kind'] == 'video').toList();
    await Navigator.of(context).push(MaterialPageRoute(
        builder: (_) => Viewer(api: api, list: media, index: media.indexOf(f).clamp(0, media.length - 1), me: me, reload: reload)));
    return;
  }
  await openWithPhone(context, api, f);
}

Future<void> openWithPhone(BuildContext context, FilesApi api, Map f) async {
  final progress = ValueNotifier<double?>(null);
  showDialog(
    context: context,
    barrierDismissible: false,
    builder: (_) => AlertDialog(
      title: Text(f['name'] as String, maxLines: 2, overflow: TextOverflow.ellipsis),
      content: ValueListenableBuilder<double?>(
          valueListenable: progress, builder: (_, v, __) => LinearProgressIndicator(value: v)),
    ),
  );
  try {
    final file = await api.download(f['id'] as String, f['name'] as String,
        size: f['size'] as int?, onProgress: (g, t) => progress.value = t > 0 ? g / t : null);
    if (context.mounted) Navigator.of(context).pop();
    final r = await OpenFilex.open(file.path);
    if (r.type != ResultType.done && context.mounted) {
      await Share.shareXFiles([XFile(file.path)], text: f['name'] as String);
    }
  } catch (e) {
    if (context.mounted) {
      Navigator.of(context).pop();
      say(context, '$e');
    }
  }
}

Future<void> shareLink(BuildContext context, FilesApi api, {String? file, String? folder}) async {
  var days = 7;
  var pw = '';
  final ok = await showModalBottomSheet<bool>(
    context: context,
    isScrollControlled: true,
    showDragHandle: true,
    builder: (c) => StatefulBuilder(
      builder: (c, set) => Padding(
        padding: EdgeInsets.fromLTRB(20, 0, 20, 20 + MediaQuery.of(c).viewInsets.bottom),
        child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, children: [
          const Text('Share link', style: TextStyle(fontSize: 18, fontWeight: FontWeight.w700)),
          const SizedBox(height: 4),
          const Text('Anyone with the link can open it — no account needed.'),
          const SizedBox(height: 14),
          SegmentedButton<int>(
            segments: const [ButtonSegment(value: 1, label: Text('1 day')), ButtonSegment(value: 7, label: Text('7 days')), ButtonSegment(value: 30, label: Text('30 days'))],
            selected: {days},
            onSelectionChanged: (s) => set(() => days = s.first),
          ),
          const SizedBox(height: 12),
          TextField(decoration: const InputDecoration(labelText: 'Password (optional)', border: OutlineInputBorder()), onChanged: (v) => pw = v),
          const SizedBox(height: 14),
          SizedBox(width: double.infinity, child: FilledButton.icon(onPressed: () => Navigator.pop(c, true), icon: const Icon(Icons.link), label: const Text('Make the link'))),
        ]),
      ),
    ),
  );
  if (ok != true) return;
  try {
    final r = await api.post('links', {if (file != null) 'file': file, if (folder != null) 'folder': folder, 'days': days, 'password': pw});
    final link = r['link'] as Map;
    final url = (link['public_url'] ?? 'http://${api.box.gateway}${link['url']}') as String; // the box says how outsiders reach it
    await Clipboard.setData(ClipboardData(text: url));
    if (context.mounted) {
      await Share.share(url, subject: 'Shared with you');
    }
  } catch (e) {
    if (context.mounted) say(context, '$e');
  }
}

Future<void> fileSheet(BuildContext context, FilesApi api, Map f, Map me, VoidCallback reload) async {
  final a = await showModalBottomSheet<String>(
    context: context,
    showDragHandle: true,
    builder: (c) => SafeArea(
      child: SingleChildScrollView(
        child: Column(children: [
          ListTile(
            leading: ClipRRect(borderRadius: BorderRadius.circular(8), child: FileThumb(api: api, f: f, size: 44)),
            title: Text(f['name'] as String, maxLines: 2),
            subtitle: Text('${fsize(f['size'] as num)}${f['encrypted'] == true ? ' · encrypted on the box' : ''}'),
          ),
          const Divider(),
          ListTile(leading: const Icon(Icons.open_in_new), title: const Text('Open with…'), onTap: () => Navigator.pop(c, 'open')),
          ListTile(leading: const Icon(Icons.ios_share), title: const Text('Send from the phone'), subtitle: const Text('WhatsApp, email… (downloads it first)'), onTap: () => Navigator.pop(c, 'share')),
          if (me['chat'] == true) ListTile(leading: const Icon(Icons.send_outlined), title: const Text('Send in chat'), subtitle: const Text('Instant, full quality, no upload'), onTap: () => Navigator.pop(c, 'chat')),
          if (me['links'] == true) ListTile(leading: const Icon(Icons.link), title: const Text('Share link'), onTap: () => Navigator.pop(c, 'link')),
          ListTile(leading: Icon(f['starred'] == true ? Icons.star : Icons.star_border), title: Text(f['starred'] == true ? 'Unstar' : 'Star'), onTap: () => Navigator.pop(c, 'star')),
          ListTile(leading: const Icon(Icons.drive_file_rename_outline), title: const Text('Rename'), onTap: () => Navigator.pop(c, 'rename')),
          ListTile(leading: const Icon(Icons.drive_file_move_outline), title: const Text('Move'), onTap: () => Navigator.pop(c, 'move')),
          ListTile(leading: const Icon(Icons.delete_outline), title: const Text('Delete'), onTap: () => Navigator.pop(c, 'trash')),
        ]),
      ),
    ),
  );
  if (a == null || !context.mounted) return;
  final id = f['id'] as String;
  try {
    switch (a) {
      case 'open':
        await openWithPhone(context, api, f);
      case 'share':
        final file = await api.download(id, f['name'] as String, size: f['size'] as int?);
        await Share.shareXFiles([XFile(file.path)]);
      case 'chat':
        final who = await pickPerson(context, api);
        if (who == null) return;
        final c = (await api.post('chats', {'users': [who['id']]}))['chat'] as Map;
        await api.post('chats/${c['id']}', {'files': [id], 'text': ''});
        if (context.mounted) say(context, 'Sent to ${who['name']}');
      case 'link':
        await shareLink(context, api, file: id);
      case 'star':
        await api.post('files/$id/action', {'action': f['starred'] == true ? 'unstar' : 'star'});
      case 'rename':
        final n = await askText(context, 'Rename', value: f['name'] as String);
        if (n == null || n.isEmpty) return;
        await api.post('files/$id/action', {'action': 'rename', 'name': n});
      case 'move':
        final to = await pickFolder(context, api, title: 'Move to');
        if (to == null) return;
        await api.post('files/$id/action', {'action': 'move', 'to': to});
      case 'trash':
        await api.post('files/$id/action', {'action': 'trash'});
        if (context.mounted) say(context, 'Moved to the bin');
    }
    reload();
  } catch (e) {
    if (context.mounted) say(context, '$e');
  }
}

Future<Map?> pickPerson(BuildContext context, FilesApi api) async {
  final r = await api.get('people');
  if (!context.mounted) return null;
  final ppl = (r['people'] as List).cast<Map>();
  return showModalBottomSheet<Map>(
    context: context,
    showDragHandle: true,
    isScrollControlled: true,
    builder: (c) => DraggableScrollableSheet(
      expand: false,
      initialChildSize: .6,
      builder: (c, sc) => ListView(controller: sc, children: [
        const Padding(padding: EdgeInsets.fromLTRB(20, 0, 20, 8), child: Text('Choose someone', style: TextStyle(fontSize: 18, fontWeight: FontWeight.w700))),
        for (final p in ppl)
          ListTile(
            leading: Avatar(p['name'] as String),
            title: Text(p['name'] as String),
            subtitle: Text((p['title'] ?? '') as String),
            onTap: () => Navigator.pop(c, p),
          ),
        if (ppl.isEmpty) const Padding(padding: EdgeInsets.all(20), child: Text('Nobody else uses the file server yet.')),
      ]),
    ),
  );
}

/// Choose (or create) a folder on the box.
Future<String?> pickFolder(BuildContext context, FilesApi api, {String title = 'Choose a folder', String ok = 'Choose'}) =>
    Navigator.of(context).push<String>(MaterialPageRoute(builder: (_) => _FolderPicker(api: api, title: title, ok: ok)));

class _FolderPicker extends StatefulWidget {
  final FilesApi api;
  final String title, ok;
  final String? parent;
  final String? parentName;
  const _FolderPicker({required this.api, required this.title, required this.ok, this.parent, this.parentName});
  @override
  State<_FolderPicker> createState() => _FolderPickerState();
}

class _FolderPickerState extends State<_FolderPicker> {
  List<Map>? list;
  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    final r = await widget.api.get(widget.parent == null ? 'tree' : 'tree?parent=${widget.parent}');
    if (mounted) setState(() => list = (r['folders'] as List).cast<Map>().where((f) => f['level'] != 'view').toList());
  }

  @override
  Widget build(BuildContext context) => Scaffold(
        appBar: AppBar(title: Text(widget.parentName ?? widget.title)),
        body: list == null
            ? const Center(child: CircularProgressIndicator())
            : ListView(children: [
                for (final f in list!)
                  ListTile(
                    leading: Icon(f['parent'] == null ? (f['space'] == 'team' ? Icons.groups_outlined : Icons.home_outlined) : Icons.folder, color: const Color(0xFFE2A40C)),
                    title: Text(f['name'] as String),
                    trailing: f['has'] == true ? const Icon(Icons.chevron_right) : null,
                    onTap: () async {
                      if (f['has'] == true) {
                        final r = await Navigator.of(context).push<String>(MaterialPageRoute(
                            builder: (_) => _FolderPicker(api: widget.api, title: widget.title, ok: widget.ok, parent: f['id'] as String, parentName: f['name'] as String)));
                        if (r != null && context.mounted) Navigator.pop(context, r);
                      } else {
                        Navigator.pop(context, f['id'] as String);
                      }
                    },
                    onLongPress: () => Navigator.pop(context, f['id'] as String),
                  ),
                if (list!.isEmpty) const Padding(padding: EdgeInsets.all(20), child: Text('No folders inside.')),
              ]),
        bottomNavigationBar: widget.parent == null
            ? null
            : SafeArea(
                child: Padding(
                  padding: const EdgeInsets.all(12),
                  child: Row(children: [
                    Expanded(
                      child: OutlinedButton.icon(
                        icon: const Icon(Icons.create_new_folder_outlined),
                        label: const Text('New folder here'),
                        onPressed: () async {
                          final n = await askText(context, 'New folder', ok: 'Create');
                          if (n == null || n.isEmpty) return;
                          final r = await widget.api.post('folders', {'parent': widget.parent, 'name': n});
                          if (context.mounted) Navigator.pop(context, (r['folder'] as Map)['id'] as String);
                        },
                      ),
                    ),
                    const SizedBox(width: 10),
                    Expanded(child: FilledButton(onPressed: () => Navigator.pop(context, widget.parent), child: Text('${widget.ok} “${widget.parentName}”', overflow: TextOverflow.ellipsis))),
                  ]),
                ),
              ),
      );
}

class Avatar extends StatelessWidget {
  final String name;
  final double r;
  const Avatar(this.name, {super.key, this.r = 20});
  static const colors = [Color(0xFF0B7A4B), Color(0xFF0C4DA2), Color(0xFFC98900), Color(0xFF7B4BB7), Color(0xFF1A9AA0), Color(0xFFB4532A)];
  @override
  Widget build(BuildContext context) {
    var h = 0;
    for (final c in name.codeUnits) {
      h = (h * 31 + c) & 0x7fffffff;
    }
    final ini = name.trim().split(RegExp(r'\s+')).where((w) => w.isNotEmpty).map((w) => w[0]).take(2).join().toUpperCase();
    return CircleAvatar(radius: r, backgroundColor: colors[h % colors.length], child: Text(ini, style: TextStyle(color: Colors.white, fontSize: r * .75, fontWeight: FontWeight.w700)));
  }
}

// ───────────────────────────── lists across folders, search
class _FlatList extends StatefulWidget {
  final FilesApi api;
  final Map me;
  final String view;
  const _FlatList({required this.api, required this.me, required this.view});
  @override
  State<_FlatList> createState() => _FlatListState();
}

class _FlatListState extends State<_FlatList> {
  Map<String, dynamic>? r;
  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    final x = await widget.api.get(widget.view);
    if (mounted) setState(() => r = x);
  }

  @override
  Widget build(BuildContext context) {
    final title = {'recent': 'Recent', 'starred': 'Starred', 'shared': 'Shared with me', 'trash': 'Bin'}[widget.view]!;
    final files = (r?['files'] as List? ?? []).cast<Map>();
    final folders = (r?['folders'] as List? ?? []).cast<Map>();
    return Scaffold(
      appBar: AppBar(title: Text(title)),
      body: r == null
          ? const Center(child: CircularProgressIndicator())
          : RefreshIndicator(
              onRefresh: _load,
              child: ListView(children: [
                for (final d in folders)
                  ListTile(
                    leading: const Icon(Icons.folder, color: Color(0xFFE2A40C)),
                    title: Text(d['name'] as String),
                    subtitle: Text(widget.view == 'trash' ? 'deleted ${ago(d['trashed'] as String?)}' : (d['owner'] ?? '') as String),
                    trailing: widget.view == 'trash'
                        ? TextButton(onPressed: () async {
                          await widget.api.post('folders/${d['id']}/action', {'action': 'restore'});
                          _load();
                        }, child: const Text('Restore'))
                        : null,
                    onTap: widget.view == 'trash'
                        ? null
                        : () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => FolderView(api: widget.api, folderId: d['id'] as String, me: widget.me, title: d['name'] as String))),
                  ),
                for (var i = 0; i < files.length; i++)
                  widget.view == 'trash'
                      ? ListTile(
                          leading: Icon(kindIcon(files[i]['kind'] as String?)),
                          title: Text(files[i]['name'] as String),
                          subtitle: Text('${fsize(files[i]['size'] as num)} · from ${files[i]['folder_name']}'),
                          trailing: TextButton(
                              onPressed: () async {
                                await widget.api.post('files/${files[i]['id']}/action', {'action': 'restore'});
                                _load();
                              },
                              child: const Text('Restore')),
                        )
                      : FileRow(api: widget.api, f: files[i], onTap: () => openFile(context, widget.api, files, i, widget.me, _load), onMore: () => fileSheet(context, widget.api, files[i], widget.me, _load)),
                if (files.isEmpty && folders.isEmpty) const Padding(padding: EdgeInsets.all(40), child: Center(child: Text('Nothing here'))),
              ]),
            ),
    );
  }
}

class _Search extends SearchDelegate<void> {
  final FilesApi api;
  final Map me;
  _Search(this.api, this.me) : super(searchFieldLabel: 'Search your files');
  @override
  List<Widget>? buildActions(BuildContext context) => [IconButton(onPressed: () => query = '', icon: const Icon(Icons.clear))];
  @override
  Widget? buildLeading(BuildContext context) => BackButton(onPressed: () => close(context, null));
  @override
  Widget buildSuggestions(BuildContext context) => query.length < 2 ? const SizedBox() : buildResults(context);
  @override
  Widget buildResults(BuildContext context) => FutureBuilder<Map<String, dynamic>>(
        future: api.get('search?q=${Uri.encodeQueryComponent(query)}'),
        builder: (c, s) {
          if (!s.hasData) return const Center(child: CircularProgressIndicator());
          final files = (s.data!['files'] as List).cast<Map>();
          final folders = (s.data!['folders'] as List).cast<Map>();
          return ListView(children: [
            for (final d in folders)
              ListTile(
                leading: const Icon(Icons.folder, color: Color(0xFFE2A40C)),
                title: Text(d['name'] as String),
                subtitle: Text((d['path'] ?? '') as String),
                onTap: () => Navigator.of(c).push(MaterialPageRoute(builder: (_) => FolderView(api: api, folderId: d['id'] as String, me: me, title: d['name'] as String))),
              ),
            for (var i = 0; i < files.length; i++) FileRow(api: api, f: files[i], onTap: () => openFile(c, api, files, i, me, () {}), onMore: () => fileSheet(c, api, files[i], me, () {})),
            if (files.isEmpty && folders.isEmpty) const Padding(padding: EdgeInsets.all(30), child: Center(child: Text('Nothing matches'))),
          ]);
        },
      );
}

// ───────────────────────────── photos timeline
class PhotosView extends StatefulWidget {
  final FilesApi api;
  const PhotosView({super.key, required this.api});
  @override
  State<PhotosView> createState() => _PhotosViewState();
}

class _PhotosViewState extends State<PhotosView> {
  final List<Map> items = [];
  String? next;
  bool loading = false, done = false;
  final sc = ScrollController();

  @override
  void initState() {
    super.initState();
    _more();
    sc.addListener(() {
      if (sc.position.pixels > sc.position.maxScrollExtent - 600) _more();
    });
  }

  Future<void> _more({bool reset = false}) async {
    if (loading || (done && !reset)) return;
    loading = true;
    try {
      if (reset) {
        items.clear();
        next = null;
        done = false;
      }
      final r = await widget.api.get('photos${next != null ? '?before=${Uri.encodeComponent(next!)}' : ''}');
      items.addAll((r['files'] as List).cast<Map>());
      next = r['next'] as String?;
      done = next == null;
    } catch (_) {
    } finally {
      loading = false;
      if (mounted) setState(() {});
    }
  }

  @override
  Widget build(BuildContext context) {
    final months = <String, List<int>>{};
    const names = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];
    for (var i = 0; i < items.length; i++) {
      final d = DateTime.tryParse((items[i]['when'] ?? items[i]['created']) as String)?.toLocal() ?? DateTime.now();
      months.putIfAbsent('${names[d.month - 1]} ${d.year}', () => []).add(i);
    }
    return Scaffold(
      appBar: AppBar(title: const Text('Photos & videos')),
      body: RefreshIndicator(
        onRefresh: () => _more(reset: true),
        child: items.isEmpty && !loading
            ? ListView(children: const [
                SizedBox(height: 120),
                Icon(Icons.photo_library_outlined, size: 56),
                SizedBox(height: 10),
                Center(child: Text('No photos yet — turn on Backup for your camera')),
              ])
            : CustomScrollView(controller: sc, slivers: [
                for (final m in months.entries) ...[
                  SliverToBoxAdapter(child: Padding(padding: const EdgeInsets.fromLTRB(14, 16, 14, 8), child: Text(m.key, style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 16)))),
                  SliverGrid.builder(
                    gridDelegate: const SliverGridDelegateWithMaxCrossAxisExtent(maxCrossAxisExtent: 130, mainAxisSpacing: 2, crossAxisSpacing: 2),
                    itemCount: m.value.length,
                    itemBuilder: (c, j) {
                      final f = items[m.value[j]];
                      return GestureDetector(
                        onTap: () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => Viewer(api: widget.api, list: items, index: m.value[j], me: const {}, reload: () {}))),
                        child: Stack(fit: StackFit.expand, children: [
                          Container(color: Theme.of(context).colorScheme.surfaceContainerHighest, child: FileThumb(api: widget.api, f: f, size: 130)),
                          if (f['kind'] == 'video') const Positioned(right: 4, bottom: 4, child: Icon(Icons.play_circle_fill, color: Colors.white, size: 20)),
                        ]),
                      );
                    },
                  ),
                ],
                if (loading) const SliverToBoxAdapter(child: Padding(padding: EdgeInsets.all(20), child: Center(child: CircularProgressIndicator()))),
              ]),
      ),
    );
  }
}

// ───────────────────────────── viewer: photos at full quality, videos streamed (seekable)
class Viewer extends StatefulWidget {
  final FilesApi api;
  final List<Map> list;
  final int index;
  final Map me;
  final VoidCallback reload;
  const Viewer({super.key, required this.api, required this.list, required this.index, required this.me, required this.reload});
  @override
  State<Viewer> createState() => _ViewerState();
}

class _ViewerState extends State<Viewer> {
  late final PageController pc = PageController(initialPage: widget.index);
  late int i = widget.index;
  final Set<int> original = {};

  @override
  Widget build(BuildContext context) {
    final f = widget.list[i];
    return Scaffold(
      backgroundColor: Colors.black,
      appBar: AppBar(
        backgroundColor: Colors.black,
        foregroundColor: Colors.white,
        title: Text(f['name'] as String, style: const TextStyle(fontSize: 15)),
        actions: [
          if (f['kind'] == 'image' && !original.contains(i))
            TextButton(onPressed: () => setState(() => original.add(i)), child: const Text('Original', style: TextStyle(color: Colors.white))),
          IconButton(icon: const Icon(Icons.more_vert), onPressed: () => fileSheet(context, widget.api, f, widget.me.isEmpty ? {'chat': true, 'links': true} : widget.me, widget.reload)),
        ],
      ),
      body: PageView.builder(
        controller: pc,
        itemCount: widget.list.length,
        onPageChanged: (x) => setState(() => i = x),
        itemBuilder: (c, x) {
          final g = widget.list[x];
          if (g['kind'] == 'video') return _Video(api: widget.api, f: g);
          final orig = original.contains(x) || g['thumb'] != true;
          return InteractiveViewer(
            maxScale: 8,
            child: Center(
              child: Image.network(
                orig ? widget.api.contentUrl(g['id'] as String) : widget.api.thumbUrl(g['id'] as String, medium: true),
                headers: widget.api.auth,
                fit: BoxFit.contain,
                loadingBuilder: (c, w, p) => p == null ? w : const Center(child: CircularProgressIndicator(color: Colors.white)),
                errorBuilder: (_, __, ___) => const Icon(Icons.broken_image_outlined, color: Colors.white54, size: 60),
              ),
            ),
          );
        },
      ),
      bottomNavigationBar: Container(
        color: Colors.black,
        padding: const EdgeInsets.all(12),
        child: SafeArea(
          child: Text(
            '${i + 1} of ${widget.list.length} · ${fsize(f['size'] as num)}${f['w'] != null ? ' · ${f['w']}×${f['h']}' : ''}${f['owner'] != null && f['owner'] != '' ? ' · ${f['owner']}' : ''}',
            textAlign: TextAlign.center,
            style: const TextStyle(color: Colors.white70, fontSize: 12),
          ),
        ),
      ),
    );
  }
}

class _Video extends StatefulWidget {
  final FilesApi api;
  final Map f;
  const _Video({required this.api, required this.f});
  @override
  State<_Video> createState() => _VideoState();
}

class _VideoState extends State<_Video> {
  late final VideoPlayerController v = VideoPlayerController.networkUrl(Uri.parse(widget.api.contentUrl(widget.f['id'] as String)), httpHeaders: widget.api.auth);
  String? err;

  @override
  void initState() {
    super.initState();
    v.initialize().then((_) {
      if (mounted) setState(() {});
      v.play();
    }).catchError((Object e) {
      if (mounted) setState(() => err = 'This video cannot play on the phone. Use ⋮ › Open with…');
    });
  }

  @override
  void dispose() {
    v.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    if (err != null) return Center(child: Padding(padding: const EdgeInsets.all(24), child: Text(err!, style: const TextStyle(color: Colors.white70), textAlign: TextAlign.center)));
    if (!v.value.isInitialized) return const Center(child: CircularProgressIndicator(color: Colors.white));
    return Center(
      child: AspectRatio(
        aspectRatio: v.value.aspectRatio,
        child: Stack(alignment: Alignment.bottomCenter, children: [
          GestureDetector(
              onTap: () {
                v.value.isPlaying ? v.pause() : v.play();
                setState(() {});
              },
              child: VideoPlayer(v)),
          VideoProgressIndicator(v, allowScrubbing: true, padding: const EdgeInsets.all(8)),
          if (!v.value.isPlaying) const Center(child: Icon(Icons.play_circle_fill, color: Colors.white70, size: 64)),
        ]),
      ),
    );
  }
}

/// Is this ApiError the box saying the file server is off?
bool filesOff(Object e) => e is ApiError && e.status == 404;
