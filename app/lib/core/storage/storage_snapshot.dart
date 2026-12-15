import 'dart:convert';
import 'dart:typed_data';

import 'storage_error.dart';

const String kStorageEnvelopeFormat = 'erwin.local_store';
const int kCurrentStorageSchemaVersion = 1;
const int kMaxRecordKeyLength = 128;
const int kMaxFileNameLength = 128;
const int kMaxJsonNestingDepth = 32;
const int kMaxRawJsonNestingDepth = 128;
const int kMaxStoragePayloadBytes = 32 * 1024 * 1024;

final RegExp _collectionNamePattern = RegExp(r'^[a-z][a-z0-9_]{0,63}$');
final RegExp _positiveIntegerTokenPattern = RegExp(r'^[1-9][0-9]*$');
final RegExp _strictIso8601TimestampPattern = RegExp(
  r'^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.(\d{1,9}))?(Z|[+-](\d{2}):(\d{2}))$',
);

const Set<String> _windowsReservedDeviceNames = <String>{
  'CON',
  'PRN',
  'AUX',
  'NUL',
  'COM1',
  'COM2',
  'COM3',
  'COM4',
  'COM5',
  'COM6',
  'COM7',
  'COM8',
  'COM9',
  'LPT1',
  'LPT2',
  'LPT3',
  'LPT4',
  'LPT5',
  'LPT6',
  'LPT7',
  'LPT8',
  'LPT9',
};

bool isValidCollectionName(String name) =>
    _collectionNamePattern.hasMatch(name);

void requireValidCollectionName(String name) {
  if (!isValidCollectionName(name)) {
    throw ArgumentError.value(
      name,
      'collection',
      'Collection name must match ^[a-z][a-z0-9_]{0,63}\$.',
    );
  }
}

bool isValidRecordKey(String key) {
  if (key.isEmpty || key.length > kMaxRecordKeyLength) {
    return false;
  }
  for (var i = 0; i < key.length; i++) {
    final code = key.codeUnitAt(i);
    if (code < 0x20 || code == 0x7f) {
      return false;
    }
  }
  return true;
}

void requireValidRecordKey(String key) {
  if (!isValidRecordKey(key)) {
    throw ArgumentError.value(
      key,
      'key',
      'Record key must be 1..$kMaxRecordKeyLength chars without ASCII control characters.',
    );
  }
}

void validateStorageFileName(String fileName) {
  if (fileName.isEmpty || fileName.length > kMaxFileNameLength) {
    throw ArgumentError.value(
      fileName,
      'fileName',
      'Storage file name must be 1..$kMaxFileNameLength characters.',
    );
  }
  if (fileName == '.' ||
      fileName == '..' ||
      fileName.contains('..') ||
      fileName.contains('/') ||
      fileName.contains('\\') ||
      fileName.contains(':')) {
    throw ArgumentError.value(
      fileName,
      'fileName',
      'Storage file name must not contain path separators, colons, or traversal segments.',
    );
  }
  if (fileName.trim() != fileName || fileName.endsWith('.')) {
    throw ArgumentError.value(
      fileName,
      'fileName',
      'Storage file name must not have leading/trailing whitespace or a trailing dot.',
    );
  }
  for (var i = 0; i < fileName.length; i++) {
    final code = fileName.codeUnitAt(i);
    if (code < 0x20 || code == 0x7f) {
      throw ArgumentError.value(
        fileName,
        'fileName',
        'Storage file name must not contain control characters.',
      );
    }
  }
  final dotIndex = fileName.indexOf('.');
  final baseName = (dotIndex == -1 ? fileName : fileName.substring(0, dotIndex))
      .toUpperCase();
  if (_windowsReservedDeviceNames.contains(baseName)) {
    throw ArgumentError.value(
      fileName,
      'fileName',
      'Storage file name must not use a reserved OS device name.',
    );
  }
}

/// Returns a defensive deep clone of a JSON object record, rejecting non-JSON
/// values, non-finite doubles (`NaN`, `Infinity`), and excessive nesting depth.
Map<String, Object?> cloneJsonRecord(
  Map<String, Object?> record, {
  int depth = 0,
}) {
  if (depth > kMaxJsonNestingDepth) {
    throw ArgumentError(
      'JSON record exceeds maximum nesting depth of $kMaxJsonNestingDepth.',
    );
  }
  final copy = <String, Object?>{};
  for (final entry in record.entries) {
    copy[entry.key] = cloneJsonValue(entry.value, depth: depth + 1);
  }
  return copy;
}

/// Returns a defensive deep clone of a JSON value.
Object? cloneJsonValue(Object? value, {int depth = 0}) {
  if (depth > kMaxJsonNestingDepth) {
    throw ArgumentError(
      'JSON value exceeds maximum nesting depth of $kMaxJsonNestingDepth.',
    );
  }
  if (value == null || value is bool || value is String) {
    return value;
  }
  if (value is num) {
    if (value.isNaN || value.isInfinite) {
      throw ArgumentError('JSON numbers must be finite.');
    }
    return value;
  }
  if (value is List<Object?>) {
    return List<Object?>.generate(
      value.length,
      (int i) => cloneJsonValue(value[i], depth: depth + 1),
      growable: true,
    );
  }
  if (value is Map<Object?, Object?>) {
    final copy = <String, Object?>{};
    for (final entry in value.entries) {
      final key = entry.key;
      if (key is! String) {
        throw ArgumentError('JSON object keys must be strings.');
      }
      copy[key] = cloneJsonValue(entry.value, depth: depth + 1);
    }
    return copy;
  }
  throw ArgumentError('Unsupported JSON value type: ${value.runtimeType}.');
}

/// Deep-clones an entire collections map.
Map<String, Map<String, Map<String, Object?>>> cloneCollections(
  Map<String, Map<String, Map<String, Object?>>> source,
) {
  final copy = <String, Map<String, Map<String, Object?>>>{};
  for (final colEntry in source.entries) {
    final records = <String, Map<String, Object?>>{};
    for (final recEntry in colEntry.value.entries) {
      records[recEntry.key] = cloneJsonRecord(recEntry.value);
    }
    copy[colEntry.key] = records;
  }
  return copy;
}

/// Immutable in-memory representation of Erwin's versioned local store envelope.
final class StorageSnapshot {
  StorageSnapshot({
    required this.schemaVersion,
    required DateTime updatedAtUtc,
    required Map<String, Map<String, Map<String, Object?>>> collections,
  }) : updatedAtUtc = updatedAtUtc.toUtc(),
       collections = cloneCollections(collections) {
    if (schemaVersion < 1) {
      throw ArgumentError.value(
        schemaVersion,
        'schemaVersion',
        'Schema version must be >= 1.',
      );
    }
  }

  factory StorageSnapshot.empty({
    required int schemaVersion,
    DateTime? updatedAtUtc,
  }) {
    return StorageSnapshot(
      schemaVersion: schemaVersion,
      updatedAtUtc: (updatedAtUtc ?? DateTime.now().toUtc()).toUtc(),
      collections: <String, Map<String, Map<String, Object?>>>{},
    );
  }

  final int schemaVersion;
  final DateTime updatedAtUtc;
  final Map<String, Map<String, Map<String, Object?>>> collections;

  Uint8List encode({int maxPayloadBytes = kMaxStoragePayloadBytes}) {
    final envelope = <String, Object?>{
      'format': kStorageEnvelopeFormat,
      'schemaVersion': schemaVersion,
      'updatedAtUtc': updatedAtUtc.toUtc().toIso8601String(),
      'collections': collections,
    };
    final bytes = Uint8List.fromList(utf8.encode(jsonEncode(envelope)));
    if (bytes.length > maxPayloadBytes) {
      throw const StorageIoError(
        'Encoded store snapshot exceeds maximum allowed payload size.',
        operation: 'write',
      );
    }
    return bytes;
  }

  /// Decodes and validates a persisted UTF-8 JSON envelope.
  ///
  /// Checks [schemaVersion] against [maxSupportedSchemaVersion] before strict
  /// payload validation so newer-schema files always raise
  /// [UnsupportedSchemaVersionError] instead of [StorageCorruptionError].
  static StorageSnapshot decode(
    Uint8List bytes, {
    required int maxSupportedSchemaVersion,
    int maxPayloadBytes = kMaxStoragePayloadBytes,
  }) {
    if (bytes.isEmpty) {
      throw const StorageCorruptionError('Persisted store is empty.');
    }
    if (bytes.length > maxPayloadBytes) {
      throw const StorageCorruptionError(
        'Persisted store exceeds maximum allowed payload size.',
      );
    }

    final String text;
    try {
      text = utf8.decode(bytes, allowMalformed: false);
    } on FormatException catch (error) {
      throw StorageCorruptionError(
        'Persisted store contains invalid UTF-8.',
        cause: error,
      );
    }

    final metadata = _inspectTopLevelEnvelopeMetadata(text);
    if (metadata != null &&
        metadata.format == kStorageEnvelopeFormat &&
        metadata.schemaVersionToken != null &&
        _positiveIntegerTokenPattern.hasMatch(metadata.schemaVersionToken!)) {
      final scannedVersion = int.tryParse(metadata.schemaVersionToken!);
      if (scannedVersion != null &&
          scannedVersion > maxSupportedSchemaVersion) {
        throw UnsupportedSchemaVersionError(
          storedVersion: scannedVersion,
          supportedVersion: maxSupportedSchemaVersion,
        );
      }
    }

    _assertJsonNestingDepthWithinLimit(text);

    final Object? decoded;
    try {
      decoded = jsonDecode(text);
    } on FormatException catch (error) {
      throw StorageCorruptionError(
        'Persisted store contains malformed JSON.',
        cause: error,
      );
    }

    if (decoded is! Map<Object?, Object?>) {
      throw const StorageCorruptionError(
        'Persisted store root must be a JSON object.',
      );
    }

    if (decoded['format'] != kStorageEnvelopeFormat) {
      throw const StorageCorruptionError(
        'Persisted store has an invalid format marker.',
      );
    }

    final schemaVersionToken = metadata?.schemaVersionToken;
    final rawVersion = decoded['schemaVersion'];
    if (schemaVersionToken == null ||
        !_positiveIntegerTokenPattern.hasMatch(schemaVersionToken) ||
        rawVersion is! int ||
        rawVersion < 1) {
      throw const StorageCorruptionError(
        'Persisted store has an invalid schemaVersion.',
      );
    }

    if (rawVersion > maxSupportedSchemaVersion) {
      throw UnsupportedSchemaVersionError(
        storedVersion: rawVersion,
        supportedVersion: maxSupportedSchemaVersion,
      );
    }

    final rawUpdatedAt = decoded['updatedAtUtc'];
    if (rawUpdatedAt is! String) {
      throw const StorageCorruptionError(
        'Persisted store is missing a valid updatedAtUtc timestamp.',
      );
    }
    final parsedUpdatedAt = _parseStrictIso8601Timestamp(rawUpdatedAt);
    if (parsedUpdatedAt == null) {
      throw const StorageCorruptionError(
        'Persisted store has an unparseable updatedAtUtc timestamp.',
      );
    }

    final rawCollections = decoded['collections'];
    if (rawCollections is! Map<Object?, Object?>) {
      throw const StorageCorruptionError(
        'Persisted store is missing a valid collections map.',
      );
    }

    final validatedCollections = <String, Map<String, Map<String, Object?>>>{};
    for (final colEntry in rawCollections.entries) {
      final colName = colEntry.key;
      if (colName is! String || !isValidCollectionName(colName)) {
        throw const StorageCorruptionError(
          'Persisted store contains an invalid collection name.',
        );
      }

      final rawRecords = colEntry.value;
      if (rawRecords is! Map<Object?, Object?>) {
        throw StorageCorruptionError(
          'Persisted collection must be a JSON object.',
          collection: colName,
        );
      }

      final validatedRecords = <String, Map<String, Object?>>{};
      for (final recEntry in rawRecords.entries) {
        final recKey = recEntry.key;
        if (recKey is! String || !isValidRecordKey(recKey)) {
          throw StorageCorruptionError(
            'Persisted collection contains an invalid record key.',
            collection: colName,
          );
        }

        final rawRecord = recEntry.value;
        if (rawRecord is! Map<Object?, Object?>) {
          throw StorageCorruptionError(
            'Persisted record must be a JSON object.',
            collection: colName,
            recordId: recKey,
          );
        }

        try {
          final typedRecord = <String, Object?>{};
          for (final field in rawRecord.entries) {
            final fieldKey = field.key;
            if (fieldKey is! String) {
              throw ArgumentError('Record field key must be a string.');
            }
            typedRecord[fieldKey] = field.value;
          }
          validatedRecords[recKey] = cloneJsonRecord(typedRecord);
        } on ArgumentError catch (error) {
          throw StorageCorruptionError(
            'Persisted record contains invalid JSON data.',
            collection: colName,
            recordId: recKey,
            cause: error,
          );
        }
      }

      validatedCollections[colName] = validatedRecords;
    }

    return StorageSnapshot(
      schemaVersion: rawVersion,
      updatedAtUtc: parsedUpdatedAt.toUtc(),
      collections: validatedCollections,
    );
  }
}

/// Performs an iterative O(N) pre-parse scan to reject excessively nested JSON
/// containers before `jsonDecode`, preventing JS/VM stack overflows on corrupt
/// payloads while remaining high enough for future schema versions.
void _assertJsonNestingDepthWithinLimit(
  String text, {
  int maxDepth = kMaxRawJsonNestingDepth,
}) {
  var depth = 0;
  var inString = false;
  var escaped = false;
  for (var i = 0; i < text.length; i++) {
    final c = text.codeUnitAt(i);
    if (inString) {
      if (escaped) {
        escaped = false;
      } else if (c == 0x5c) {
        escaped = true;
      } else if (c == 0x22) {
        inString = false;
      }
      continue;
    }
    if (c == 0x22) {
      inString = true;
    } else if (c == 0x7b || c == 0x5b) {
      depth++;
      if (depth > maxDepth) {
        throw const StorageCorruptionError(
          'Persisted store exceeds maximum JSON nesting depth.',
        );
      }
    } else if (c == 0x7d || c == 0x5d) {
      if (depth > 0) {
        depth--;
      }
    }
  }
}

DateTime? _parseStrictIso8601Timestamp(String raw) {
  final match = _strictIso8601TimestampPattern.firstMatch(raw);
  if (match == null) {
    return null;
  }
  final year = int.parse(match.group(1)!);
  final month = int.parse(match.group(2)!);
  final day = int.parse(match.group(3)!);
  final hour = int.parse(match.group(4)!);
  final minute = int.parse(match.group(5)!);
  final second = int.parse(match.group(6)!);

  if (month < 1 || month > 12) {
    return null;
  }
  if (day < 1 || day > _daysInMonth(year, month)) {
    return null;
  }
  if (hour > 23 || minute > 59 || second > 59) {
    return null;
  }

  final tz = match.group(8)!;
  if (tz != 'Z') {
    final offsetHour = int.parse(match.group(9)!);
    final offsetMinute = int.parse(match.group(10)!);
    if (offsetHour > 23 || offsetMinute > 59) {
      return null;
    }
  }

  return DateTime.tryParse(raw)?.toUtc();
}

int _daysInMonth(int year, int month) {
  switch (month) {
    case 2:
      final isLeap = (year % 4 == 0 && year % 100 != 0) || (year % 400 == 0);
      return isLeap ? 29 : 28;
    case 4:
    case 6:
    case 9:
    case 11:
      return 30;
    default:
      return 31;
  }
}

final class _TopLevelEnvelopeMetadata {
  const _TopLevelEnvelopeMetadata({this.format, this.schemaVersionToken});

  final String? format;
  final String? schemaVersionToken;
}

/// Inspects top-level `"format"` and `"schemaVersion"` metadata with a bounded,
/// nonrecursive O(N) scan before applying the supported-schema payload nesting
/// limit, so deep newer-schema envelopes still surface
/// [UnsupportedSchemaVersionError] while malformed containers are rejected.
_TopLevelEnvelopeMetadata? _inspectTopLevelEnvelopeMetadata(String text) {
  final length = text.length;
  var pos = _skipJsonWhitespace(text, 0);
  if (pos >= length || text.codeUnitAt(pos) != 0x7b) {
    return null;
  }
  pos = _skipJsonWhitespace(text, pos + 1);
  if (pos < length && text.codeUnitAt(pos) == 0x7d) {
    final trailing = _skipJsonWhitespace(text, pos + 1);
    return trailing == length ? const _TopLevelEnvelopeMetadata() : null;
  }

  String? format;
  String? schemaVersionToken;
  while (pos < length) {
    if (text.codeUnitAt(pos) != 0x22) {
      return null;
    }
    final keyEnd = _scanJsonStringEnd(text, pos);
    if (keyEnd < 0) {
      return null;
    }
    final Object? key;
    try {
      key = jsonDecode(text.substring(pos, keyEnd));
    } on FormatException {
      return null;
    }
    if (key is! String) {
      return null;
    }
    pos = _skipJsonWhitespace(text, keyEnd);
    if (pos >= length || text.codeUnitAt(pos) != 0x3a) {
      return null;
    }
    pos = _skipJsonWhitespace(text, pos + 1);
    final valueStart = pos;
    pos = _scanJsonValueEnd(text, pos);
    if (pos < 0) {
      return null;
    }
    if (key == 'format') {
      final token = text.substring(valueStart, pos);
      if (token.length <= 128 && token.startsWith('"')) {
        try {
          final decodedFormat = jsonDecode(token);
          if (decodedFormat is String) {
            format = decodedFormat;
          }
        } on FormatException {
          return null;
        }
      } else {
        format = null;
      }
    } else if (key == 'schemaVersion') {
      schemaVersionToken = text.substring(valueStart, pos);
    }
    pos = _skipJsonWhitespace(text, pos);
    if (pos >= length) {
      return null;
    }
    final next = text.codeUnitAt(pos);
    if (next == 0x7d) {
      final trailing = _skipJsonWhitespace(text, pos + 1);
      if (trailing != length) {
        return null;
      }
      break;
    }
    if (next != 0x2c) {
      return null;
    }
    pos = _skipJsonWhitespace(text, pos + 1);
  }
  return _TopLevelEnvelopeMetadata(
    format: format,
    schemaVersionToken: schemaVersionToken,
  );
}

int _skipJsonWhitespace(String text, int start) {
  var pos = start;
  while (pos < text.length) {
    final c = text.codeUnitAt(pos);
    if (c == 0x20 || c == 0x09 || c == 0x0a || c == 0x0d) {
      pos++;
      continue;
    }
    break;
  }
  return pos;
}

int _scanJsonStringEnd(String text, int start) {
  var pos = start + 1;
  while (pos < text.length) {
    final c = text.codeUnitAt(pos);
    if (c < 0x20) {
      return -1;
    }
    if (c == 0x5c) {
      pos += 2;
      continue;
    }
    if (c == 0x22) {
      return pos + 1;
    }
    pos++;
  }
  return -1;
}

int _scanJsonValueEnd(String text, int start) {
  if (start >= text.length) {
    return -1;
  }
  final first = text.codeUnitAt(start);
  if (first == 0x22) {
    return _scanJsonStringEnd(text, start);
  }
  if (first == 0x7b || first == 0x5b) {
    final stack = <int>[];
    var pos = start;
    while (pos < text.length) {
      final c = text.codeUnitAt(pos);
      if (c == 0x22) {
        pos = _scanJsonStringEnd(text, pos);
        if (pos < 0) {
          return -1;
        }
        continue;
      }
      if (c == 0x7b) {
        stack.add(0x7d);
      } else if (c == 0x5b) {
        stack.add(0x5d);
      } else if (c == 0x7d || c == 0x5d) {
        if (stack.isEmpty || stack.removeLast() != c) {
          return -1;
        }
        if (stack.isEmpty) {
          return pos + 1;
        }
      }
      pos++;
    }
    return -1;
  }
  var pos = start;
  while (pos < text.length) {
    final c = text.codeUnitAt(pos);
    if (c == 0x20 ||
        c == 0x09 ||
        c == 0x0a ||
        c == 0x0d ||
        c == 0x2c ||
        c == 0x7d ||
        c == 0x5d) {
      return pos > start ? pos : -1;
    }
    pos++;
  }
  return pos > start ? pos : -1;
}
