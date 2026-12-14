import 'package:ehs_talk/ehs_talk.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  test('numbers and times are shown the way people read them', () {
    expect(pretty('343456'), '34 3456');
    expect(pretty('3456'), '3456');
    expect(mmss(75), '1:15');
    expect(initials('Awa Jallow', '3456'), 'AJ');
    expect(initials('', '3456'), '56');
  });

  test('a message from the box is read correctly', () {
    final m = Msg.fromJson({'id': 'x', 'from': '100', 'from_name': 'Support', 'to': '3456', 'mine': false,
        'with': '100', 'kind': 'voice', 'text': '', 'file': '/talk/api/file/x', 'seconds': 4, 'at': '2026-12-14T10:00:00Z',
        'read': false, 'sent': true});
    expect(m.kind, 'voice');
    expect(m.seconds, 4);
    final api = TalkApi('http://10.5.50.1', token: 'abc');
    expect(api.fileUrl(m.file), 'http://10.5.50.1/talk/api/file/x?t=abc');
    expect(api.wsUrl, 'ws://10.5.50.1/talk/ws');
  });
}
