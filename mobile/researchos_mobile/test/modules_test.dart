import 'package:flutter_test/flutter_test.dart';
import 'package:researchos_mobile/features/modules/module_utils.dart';

void main() {
  group('moduleItems', () {
    test('accepts bare lists and {items/results/data} envelopes', () {
      expect(moduleItems([{'id': 'a'}]), hasLength(1));
      expect(moduleItems({'items': [{'id': 'b'}]}), hasLength(1));
      expect(moduleItems({'results': [{'id': 'c'}]}), hasLength(1));
      expect(moduleItems({'data': [{'id': 'd'}]}), hasLength(1));
      expect(moduleItems({'papers': [{'id': 'e'}]}, key: 'papers'), hasLength(1));
    });

    test('returns an empty list for unexpected payloads', () {
      expect(moduleItems(null), isEmpty);
      expect(moduleItems({'total': 0}), isEmpty);
      expect(moduleItems('text'), isEmpty);
    });
  });

  group('scalar coercion', () {
    test('keeps real values and respects defaults', () {
      expect(moduleInt('42'), 42);
      expect(moduleInt(null, 7), 7);
      expect(moduleDouble('1.5'), 1.5);
      expect(moduleDouble(null, 2.5), 2.5);
      expect(moduleBool(1), isTrue);
      expect(moduleBool('false', true), isFalse);
      expect(moduleText(null, '—'), '—');
    });
  });

  group('titles and totals', () {
    test('prefers the requested field and falls back to a real id', () {
      expect(moduleTitle({'title': 'Alpha'}), 'Alpha');
      expect(moduleTitle({'name': 'Beta'}), 'Beta');
      expect(moduleTitle({'id': 'gamma'}), 'gamma');
      expect(moduleTitle({}), '未命名记录');
    });

    test('total is read only when the server sent it', () {
      expect(moduleTotal({'total': 12}), 12);
      expect(moduleTotal({'items': []}), isNull);
    });
  });
}
