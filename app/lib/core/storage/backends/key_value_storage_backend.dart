import 'dart:convert';
import 'dart:typed_data';

import '../storage_backend.dart';
import '../storage_error.dart';

/// Synchronous string key-value primitive implemented by browser `localStorage`
/// on Web and by lightweight fakes in Dart VM unit tests.
abstract interface class KeyValueStore {
  String? getItem(String key);

  void setItem(String key, String value);
}

/// Pure-Dart [StorageBackend] backed by a single [KeyValueStore] entry.
final class KeyValueStorageBackend implements StorageBackend {
  KeyValueStorageBackend({
    required this._store,
    this.storageKey = defaultStorageKey,
  }) {
    if (storageKey.isEmpty) {
      throw ArgumentError.value(
        storageKey,
        'storageKey',
        'Storage key must not be empty.',
      );
    }
  }

  static const String defaultStorageKey = 'erwin.local_store.v1';

  final KeyValueStore _store;
  final String storageKey;

  @override
  Future<Uint8List?> readRaw() async {
    try {
      final raw = _store.getItem(storageKey);
      if (raw == null) {
        return null;
      }
      if (raw.isEmpty) {
        return Uint8List(0);
      }
      return Uint8List.fromList(utf8.encode(raw));
    } on StorageError {
      rethrow;
    } on Object catch (error) {
      throw _mapError(error, operation: 'read');
    }
  }

  @override
  Future<void> writeRaw(Uint8List bytes) async {
    final String encoded;
    try {
      encoded = utf8.decode(bytes, allowMalformed: false);
    } on FormatException catch (error) {
      throw StorageIoError(
        'Cannot persist non-UTF-8 bytes to key-value storage.',
        operation: 'write',
        cause: error,
      );
    }

    try {
      _store.setItem(storageKey, encoded);
    } on StorageError {
      rethrow;
    } on Object catch (error) {
      throw _mapError(error, operation: 'write');
    }
  }

  StorageError _mapError(Object error, {required String operation}) {
    final description = error.toString().toLowerCase();
    if (description.contains('securityerror') ||
        description.contains('permission')) {
      return StoragePermissionError(
        'Browser storage access was denied.',
        operation: operation,
        cause: error,
      );
    }
    if (description.contains('quotaexceedederror') ||
        description.contains('quota')) {
      return StorageIoError(
        'Browser storage quota exceeded.',
        operation: operation,
        cause: error,
      );
    }
    return StorageIoError(
      'Key-value storage operation failed.',
      operation: operation,
      cause: error,
    );
  }
}
