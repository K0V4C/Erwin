import 'dart:math';

/// Immutable, validated domain entity identifier wrapping a canonical
/// lowercase RFC 4122 UUIDv4 or Crockford ULID string.
final class EntityId implements Comparable<EntityId> {
  const EntityId._(this.value);

  /// Generates a new cryptographically random RFC 4122 UUIDv4 [EntityId].
  factory EntityId.generate() {
    final bytes = List<int>.generate(16, (_) => _secureRandom.nextInt(256));

    // Set version to 4 (0100xxxx) and variant to RFC 4122 (10xxxxxx).
    bytes[6] = (bytes[6] & 0x0f) | 0x40;
    bytes[8] = (bytes[8] & 0x3f) | 0x80;

    final buffer = StringBuffer();
    for (var i = 0; i < 16; i++) {
      if (i == 4 || i == 6 || i == 8 || i == 10) {
        buffer.write('-');
      }
      buffer.write(bytes[i].toRadixString(16).padLeft(2, '0'));
    }

    return EntityId._(buffer.toString());
  }

  /// Parses and validates [input] as either an RFC 4122 UUIDv4 or a 26-char
  /// Crockford Base32 ULID, normalizing to canonical lowercase.
  ///
  /// Throws a [FormatException] if [input] does not match either format.
  factory EntityId.parse(String input) {
    if (_uuidV4Pattern.hasMatch(input) || _ulidPattern.hasMatch(input)) {
      return EntityId._(input.toLowerCase());
    }
    throw FormatException(
      'EntityId must be a valid RFC 4122 UUIDv4 or Crockford ULID.',
      input,
    );
  }

  /// Deserializes an [EntityId] from a JSON string.
  factory EntityId.fromJson(Object? json) {
    if (json is! String) {
      throw FormatException(
        'Expected a String for EntityId, got ${json.runtimeType}.',
      );
    }
    return EntityId.parse(json);
  }

  static final Random _secureRandom = Random.secure();

  static final RegExp _uuidV4Pattern = RegExp(
    r'^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-4[0-9a-fA-F]{3}-[89abAB][0-9a-fA-F]{3}-[0-9a-fA-F]{12}$',
  );

  // Crockford Base32 excludes I, L, O, U; first char 0-7 keeps timestamp 48-bit.
  static final RegExp _ulidPattern = RegExp(
    r'^[0-7][0-9a-hjkmnp-tv-zA-HJKMNP-TV-Z]{25}$',
  );

  /// Canonical lowercase string representation.
  final String value;

  /// Attempts to parse [input], returning `null` on invalid input.
  static EntityId? tryParse(String input) {
    try {
      return EntityId.parse(input);
    } on FormatException {
      return null;
    }
  }

  /// Serializes this [EntityId] to its canonical string value.
  String toJson() => value;

  @override
  int compareTo(EntityId other) => value.compareTo(other.value);

  @override
  bool operator ==(Object other) =>
      identical(this, other) || other is EntityId && other.value == value;

  @override
  int get hashCode => value.hashCode;

  @override
  String toString() => value;
}
