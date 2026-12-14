/// What the box's Talk API sends (see apps/talk/api.py on the box).
class TalkMe {
  final String number, full, name, kind, access, site, supportNumber, supportName, echoNumber, welcome;
  final bool discoverable, canSupport, canOnnet, canWorld, isSupport;
  final int maxFileMb;
  final String? sipUser, sipPassword, wsPath;

  TalkMe.fromJson(Map<String, dynamic> j)
      : number = '${j['number'] ?? ''}',
        full = '${j['full'] ?? ''}',
        name = '${j['name'] ?? ''}',
        kind = '${j['kind'] ?? ''}',
        access = '${j['access'] ?? 'off'}',
        site = '${j['site'] ?? ''}',
        supportNumber = '${j['support_number'] ?? '100'}',
        supportName = '${j['support_name'] ?? 'Support'}',
        echoNumber = '${j['echo_number'] ?? '600'}',
        welcome = '${j['welcome'] ?? ''}',
        discoverable = j['discoverable'] == true,
        isSupport = j['support'] == true,
        canSupport = (j['can'] ?? const {})['support'] == true,
        canOnnet = (j['can'] ?? const {})['onnet'] == true,
        canWorld = (j['can'] ?? const {})['world'] == true,
        maxFileMb = (j['max_file_mb'] ?? 16) as int,
        sipUser = (j['sip'] as Map?)?['user'] as String?,
        sipPassword = (j['sip'] as Map?)?['password'] as String?,
        wsPath = (j['sip'] as Map?)?['ws_path'] as String?;

  bool get isStaff => kind == 'staff';
  bool get canCall => sipUser != null;
}

class Msg {
  final String id, from, fromName, to, withNumber, kind, text, file, mime;
  final bool mine, read, sent;
  final int seconds, size;
  final DateTime at;

  Msg.fromJson(Map<String, dynamic> j)
      : id = '${j['id']}',
        from = '${j['from'] ?? ''}',
        fromName = '${j['from_name'] ?? ''}',
        to = '${j['to'] ?? ''}',
        withNumber = '${j['with'] ?? ''}',
        kind = '${j['kind'] ?? 'text'}',
        text = '${j['text'] ?? ''}',
        file = '${j['file'] ?? ''}',
        mime = '${j['mime'] ?? ''}',
        mine = j['mine'] == true,
        read = j['read'] == true,
        sent = j['sent'] != false,
        seconds = (j['seconds'] ?? 0) as int,
        size = (j['size'] ?? 0) as int,
        at = DateTime.tryParse('${j['at']}')?.toLocal() ?? DateTime.now();
}

class Chat {
  final String withNumber, name;
  final bool support, partner;
  final int unread;
  final Msg last;

  Chat.fromJson(Map<String, dynamic> j)
      : withNumber = '${j['with']}',
        name = '${j['name'] ?? ''}',
        support = j['support'] == true,
        partner = j['partner'] == true,
        unread = (j['unread'] ?? 0) as int,
        last = Msg.fromJson(Map<String, dynamic>.from(j['last'] as Map));
}

class CallRow {
  final DateTime at;
  final bool out;
  final String withNumber, name, status, kind;
  final int seconds;

  CallRow.fromJson(Map<String, dynamic> j)
      : at = DateTime.tryParse('${j['at']}')?.toLocal() ?? DateTime.now(),
        out = j['out'] == true,
        withNumber = '${j['with'] ?? ''}',
        name = '${j['name'] ?? ''}',
        status = '${j['status'] ?? ''}',
        kind = '${j['kind'] ?? ''}',
        seconds = (j['seconds'] ?? 0) as int;

  bool get missed => !out && status != 'answered';
}

class Person {
  final String number, name, kind;
  Person.fromJson(Map<String, dynamic> j)
      : number = '${j['number']}',
        name = '${j['name'] ?? ''}',
        kind = '${j['kind'] ?? ''}';
}
