import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:math';

import 'package:http/http.dart' as http;
import 'package:path_provider/path_provider.dart';

import '../api.dart';
import '../models.dart';

/// The box's file server, through the private tunnel: /api/v1/files/…
///
/// Uploads are resumable (chunks of up to 32 MiB, in order, several files at once): a dropped tunnel, a lift, a train — the next try asks the box
/// how much it already has and carries on. Originals travel byte for byte: no recompression, EXIF kept.
class FilesApi {
  final BoxProfile box;
  final http.Client _c = http.Client();
  FilesApi(this.box);

  String get base => 'http://${box.gateway}/api/v1/files/';
  Uri u(String p) => Uri.parse(base + p);
  Map<String, String> get auth => {'Authorization': 'Link ${box.token}', 'User-Agent': 'EasyHotSpot-app/1'};
  Map<String, String> get _h => {...auth, 'Content-Type': 'application/json', 'Accept': 'application/json'};

  String contentUrl(String id, {bool inline = true}) => '${base}files/$id/content${inline ? '?inline=1' : ''}';
  String thumbUrl(String id, {bool medium = false}) => '${base}files/$id/thumb${medium ? '?size=m' : ''}';

  Future<Map<String, dynamic>> get(String p) => _send(() => _c.get(u(p), headers: _h).timeout(const Duration(seconds: 20)));
  Future<Map<String, dynamic>> post(String p, [Map<String, dynamic>? body]) =>
      _send(() => _c.post(u(p), headers: _h, body: jsonEncode(body ?? {})).timeout(const Duration(seconds: 90)));

  Future<Map<String, dynamic>> _send(Future<http.Response> Function() call) async {
    try {
      final r = await call();
      Map<String, dynamic> j = {};
      try {
        final d = jsonDecode(utf8.decode(r.bodyBytes));
        if (d is Map) j = Map<String, dynamic>.from(d);
      } catch (_) {}
      if (r.statusCode >= 400) {
        throw ApiError((j['error'] ?? 'The box answered with error ${r.statusCode}.').toString(), r.statusCode);
      }
      return j;
    } on ApiError {
      rethrow;
    } on TimeoutException {
      throw ApiError('The box took too long to answer. Check the tunnel and try again.');
    } on SocketException {
      throw ApiError('Cannot reach the box through the tunnel.');
    } on http.ClientException {
      throw ApiError('The connection to the box was interrupted.');
    }
  }

  /// Send one file. [onProgress] gets (bytes sent, total). Returns the file as the box sees it.
  Future<Map<String, dynamic>> upload(
    File file, {
    String? folder,
    String? name,
    String? replace,
    String? backup,
    String? key,
    String? rel,
    int? mtime,
    void Function(int sent, int total)? onProgress,
    bool Function()? cancelled,
  }) async {
    final size = await file.length();
    final start = await post('uploads', {
      'folder': folder,
      'name': name ?? file.uri.pathSegments.last,
      'size': size,
      if (replace != null) 'replace': replace,
      if (backup != null) 'backup': backup,
      if (key != null) 'key': key,
      if (rel != null) 'rel': rel,
      'mtime': mtime ?? (await file.lastModified()).millisecondsSinceEpoch ~/ 1000,
    });
    if (start['file'] != null) return Map<String, dynamic>.from(start['file'] as Map);
    final up = start['upload'] as Map;
    final id = up['id'] as String;
    final chunk = (up['chunk'] ?? 8 * 1024 * 1024) as int;
    final raf = await file.open();
    var off = 0, tries = 0;
    try {
      while (off < size) {
        if (cancelled?.call() == true) {
          try {
            await _c.delete(u('uploads/$id'), headers: _h);
          } catch (_) {}
          throw ApiError('Cancelled');
        }
        await raf.setPosition(off);
        final bytes = await raf.read(min(chunk, size - off));
        if (bytes.isEmpty) throw ApiError('File changed during upload. Retry after it finishes saving.');
        try {
          final r = await _c
              .put(u('uploads/$id?offset=$off'), headers: {...auth, 'Content-Type': 'application/octet-stream'}, body: bytes)
              .timeout(const Duration(minutes: 3));
          if (r.statusCode >= 400) {
            final j = jsonDecode(utf8.decode(r.bodyBytes)) as Map;
            throw ApiError((j['error'] ?? 'error ${r.statusCode}').toString(), r.statusCode);
          }
          final received = (jsonDecode(r.body) as Map)['received'] as int;
          if (received <= off || received > size) throw ApiError('Invalid upload offset');
          off = received;
          tries = 0;
          onProgress?.call(off, size);
        } catch (e) {
          if (e is ApiError && e.status >= 400 && e.status < 500 && e.status != 400) rethrow;
          if (++tries > 8) rethrow;
          await Future.delayed(Duration(seconds: min(60, 1 << tries)));
          try {
            off = ((await get('uploads/$id'))['upload'] as Map)['received'] as int;
          } catch (_) {}
        }
      }
    } finally {
      await raf.close();
    }
    var fin = await post('uploads/$id/finish');
    final deadline = DateTime.now().add(const Duration(minutes: 30));
    while ((fin['upload'] as Map?)?['state'] == 'processing') {
      await Future.delayed(const Duration(seconds: 2));
      if (DateTime.now().isAfter(deadline)) throw ApiError('Processing timed out. Check the box before retrying.');
      final g = await get('uploads/$id');
      fin = {'upload': g['upload'], 'file': (g['upload'] as Map)['file']};
      if ((g['upload'] as Map)['state'] == 'failed') throw ApiError(((g['upload'] as Map)['error'] ?? 'failed').toString());
    }
    return Map<String, dynamic>.from((fin['file'] ?? (fin['upload'] as Map)['file']) as Map);
  }

  /// Download a file into the phone's cache (resumes a part already there). Returns the local file.
  Future<File> download(String id, String name, {void Function(int got, int total)? onProgress, int? size}) async {
    final dir = Directory('${(await getTemporaryDirectory()).path}/ehs-files');
    await dir.create(recursive: true);
    final safe = name.replaceAll(RegExp(r'[\\/:*?"<>|]'), '_');
    final out = File('${dir.path}/${id.substring(0, 8)}-$safe');
    if (size != null && await out.exists() && await out.length() == size) return out;
    final part = File('${out.path}.part');
    var have = await part.exists() ? await part.length() : 0;
    final req = http.Request('GET', Uri.parse(contentUrl(id, inline: false)))..headers.addAll(auth);
    if (have > 0) req.headers['Range'] = 'bytes=$have-';
    final r = await _c.send(req).timeout(const Duration(seconds: 30));
    if (r.statusCode >= 400) throw ApiError('The box answered with error ${r.statusCode}.', r.statusCode);
    if (r.statusCode == 200) have = 0;
    final total = have + (r.contentLength ?? 0);
    final sink = part.openWrite(mode: have > 0 ? FileMode.append : FileMode.write);
    var got = have;
    try {
      await for (final b in r.stream) {
        sink.add(b);
        got += b.length;
        onProgress?.call(got, total);
      }
    } finally {
      await sink.close();
    }
    if (await out.exists()) await out.delete();
    return part.rename(out.path);
  }

  void close() => _c.close();
}

String fsize(num? b) {
  var v = (b ?? 0).toDouble();
  if (v < 1024) return '${v.toInt()} B';
  const u = ['KB', 'MB', 'GB', 'TB'];
  var i = -1;
  do {
    v /= 1024;
    i++;
  } while (v >= 1024 && i < u.length - 1);
  return '${v >= 100 ? v.toStringAsFixed(0) : v >= 10 ? v.toStringAsFixed(1) : v.toStringAsFixed(2)} ${u[i]}';
}

String ago(String? iso) {
  if (iso == null) return '';
  final d = DateTime.tryParse(iso)?.toLocal();
  if (d == null) return '';
  final s = DateTime.now().difference(d).inSeconds;
  if (s < 50) return 'just now';
  if (s < 3600) return '${s ~/ 60} min ago';
  if (s < 86400 && d.day == DateTime.now().day) {
    return '${d.hour.toString().padLeft(2, '0')}:${d.minute.toString().padLeft(2, '0')}';
  }
  const m = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  return '${d.day} ${m[d.month - 1]}${d.year != DateTime.now().year ? ' ${d.year}' : ''}';
}

String kindOf(String name) {
  final e = name.contains('.') ? name.split('.').last.toLowerCase() : '';
  const k = {
    'image': 'jpg jpeg png gif webp heic heif bmp avif dng',
    'video': 'mp4 mov m4v 3gp mkv webm avi',
    'audio': 'mp3 m4a aac wav ogg opus flac amr',
    'pdf': 'pdf',
    'doc': 'doc docx odt rtf txt md',
    'sheet': 'xls xlsx csv ods',
    'archive': 'zip rar 7z apk',
  };
  for (final x in k.entries) {
    if (x.value.split(' ').contains(e)) return x.key;
  }
  return 'other';
}
