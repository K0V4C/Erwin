import 'package:erwin/core/domain/domain.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  group('EntityId', () {
    final uuidV4Regex = RegExp(
      r'^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$',
    );

    test('generates valid canonical lowercase RFC 4122 UUIDv4 values', () {
      final id = EntityId.generate();
      expect(uuidV4Regex.hasMatch(id.value), isTrue);
      expect(id.toString(), id.value);
      expect(EntityId.parse(id.value), id);
    });

    test('generates 1,000 unique IDs without collisions', () {
      final seen = <String>{};
      for (var i = 0; i < 1000; i++) {
        final id = EntityId.generate();
        expect(uuidV4Regex.hasMatch(id.value), isTrue);
        seen.add(id.value);
      }
      expect(seen.length, 1000);
    });

    test('parses UUIDv4 and Crockford ULID and normalizes to lowercase', () {
      const upperUuid = '550E8400-E29B-41D4-A716-446655440000';
      final parsedUuid = EntityId.parse(upperUuid);
      expect(parsedUuid.value, upperUuid.toLowerCase());
      expect(EntityId.parse(upperUuid.toLowerCase()), parsedUuid);
      expect(
        EntityId.parse(upperUuid.toLowerCase()).hashCode,
        parsedUuid.hashCode,
      );

      const ulid = '01ARZ3NDEKTSV4RRFFQ69G5FAV';
      final parsedUlid = EntityId.parse(ulid);
      expect(parsedUlid.value, ulid.toLowerCase());
    });

    test('rejects invalid formats on parse and fromJson', () {
      expect(() => EntityId.parse(''), throwsFormatException);
      expect(() => EntityId.parse('not-an-id'), throwsFormatException);
      // UUIDv1 (version 1, not 4)
      expect(
        () => EntityId.parse('550e8400-e29b-11d4-a716-446655440000'),
        throwsFormatException,
      );
      // Invalid variant nibble (0 instead of 8/9/a/b)
      expect(
        () => EntityId.parse('550e8400-e29b-41d4-0716-446655440000'),
        throwsFormatException,
      );
      // ULID containing forbidden Crockford character 'I'
      expect(
        () => EntityId.parse('01ARZ3NDEKTSV4RRFFQ69G5FAI'),
        throwsFormatException,
      );
      // ULID overflow first char '8'
      expect(
        () => EntityId.parse('81ARZ3NDEKTSV4RRFFQ69G5FAV'),
        throwsFormatException,
      );
      // Leading/trailing whitespace rejected
      expect(
        () => EntityId.parse(' 550e8400-e29b-41d4-a716-446655440000 '),
        throwsFormatException,
      );
      expect(EntityId.tryParse('invalid'), isNull);
      expect(() => EntityId.fromJson(12345), throwsFormatException);
      expect(() => EntityId.fromJson(null), throwsFormatException);
    });

    test('round-trips through JSON cleanly', () {
      final id = EntityId.generate();
      final json = id.toJson();
      final restored = EntityId.fromJson(json);
      expect(restored, id);
      expect(restored.hashCode, id.hashCode);
    });
  });
}
