import 'dart:convert';
import 'dart:typed_data';

import 'storage_error.dart';

const String kStorageEnvelopeFormat = 'erwin.local_store';
const int kCurrentStorageSchemaVersion = 1;
const int kMaxRecordKeyLength = 128;
const int kMaxFileNameLength = 128;
const int kMaxJsonNestingDepth = 32;
const int kMaxStoragePayloadBytes = 32 * 1024 * 1024;

final RegExp _collectionNamePattern = RegExp(r'^[a-z][a-z0-9_]{0,63}$');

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
      fileName.contains('\\')) {
    throw ArgumentError.value(
      fileName,
      'fileName',
      'Storage file name must not contain path separators or traversal segments.',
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
  if (value == null || value is bool || value is int || value is String) {
    return value;
  }
  if (value is double) {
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

  StorageSnapshot deepCopy({int? schemaVersion, DateTime? updatedAtUtc}) {
    return StorageSnapshot(
      schemaVersion: schemaVersion ?? this.schemaVersion,
      updatedAtUtc: (updatedAtUtc ?? this.updatedAtUtc).toUtc(),
      collections: collections,
    );
  }

  Uint8List encode() {
    final envelope = <String, Object?>{
      'format': kStorageEnvelopeFormat,
      'schemaVersion': schemaVersion,
      'updatedAtUtc': updatedAtUtc.toUtc().toIso8601String(),
      'collections': collections,
    };
    return Uint8List.fromList(utf8.encode(jsonEncode(envelope)));
  }

  /// Decodes and validates a persisted UTF-8 JSON envelope.
  ///
  /// Checks [schemaVersion] against [maxSupportedSchemaVersion] before strict
  /// payload validation so newer-schema files always raise
  /// [UnsupportedSchemaVersionError] instead of [StorageCorruptionError].
  static StorageSnapshot decode(
    Uint8List bytes, {
    required int maxSupportedSchemaVersion,
  }) {
    if (bytes.isEmpty) {
      throw const StorageCorruptionError('Persisted store is empty.');
    }
    if (bytes.length > kMaxStoragePayloadBytes) {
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

    final rawVersion = decoded['schemaVersion'];
    if (rawVersion is! int || rawVersion < 1) {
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
    final parsedUpdatedAt = DateTime.tryParse(rawUpdatedAt);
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
