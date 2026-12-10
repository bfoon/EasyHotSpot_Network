import 'package:easyhotspot_app/files/files_api.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  test('sizes read like people write them', () {
    expect(fsize(0), '0 B');
    expect(fsize(1536), '1.50 KB');
    expect(fsize(5 * 1024 * 1024), '5.00 MB');
    expect(fsize(250 * 1024 * 1024 * 1024), '250 GB');
  });

  test('kinds from file names', () {
    expect(kindOf('IMG_0001.HEIC'), 'image');
    expect(kindOf('clip.mov'), 'video');
    expect(kindOf('Budget.xlsx'), 'sheet');
    expect(kindOf('notes'), 'other');
  });
}
