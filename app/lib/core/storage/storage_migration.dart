import 'dart:async';

import 'storage_error.dart';
import 'storage_snapshot.dart';

/// Isolated read/write view over the local store used inside atomic
/// transactions and forward schema migrations.
abstract interface class StorageTransaction {
  Map<String, Object?>? get(String collection, String key);

  Map<String, Map<String, Object?>> getCollection(String collection);

  List<String> get collectionNames;

  void put(String collection, String key, Map<String, Object?> value);

  bool delete(String collection, String key);

  bool deleteCollection(String collection);

  bool get hasMutations;
}

/// Internal mutable transaction operating on an isolated deep-cloned draft.
final class DraftStorageTransaction implements StorageTransaction {
  DraftStorageTransaction(this.draftCollections);

  final Map<String, Map<String, Map<String, Object?>>> draftCollections;
  bool _hasMutations = false;

  @override
  bool get hasMutations => _hasMutations;

  @override
  List<String> get collectionNames {
    final names = draftCollections.keys.toList()..sort();
    return List<String>.unmodifiable(names);
  }

  @override
  Map<String, Object?>? get(String collection, String key) {
    requireValidCollectionName(collection);
    requireValidRecordKey(key);
    final record = draftCollections[collection]?[key];
    return record == null ? null : cloneJsonRecord(record);
  }

  @override
  Map<String, Map<String, Object?>> getCollection(String collection) {
    requireValidCollectionName(collection);
    final records = draftCollections[collection];
    if (records == null) {
      return <String, Map<String, Object?>>{};
    }
    final result = <String, Map<String, Object?>>{};
    for (final entry in records.entries) {
      result[entry.key] = cloneJsonRecord(entry.value);
    }
    return result;
  }

  @override
  void put(String collection, String key, Map<String, Object?> value) {
    requireValidCollectionName(collection);
    requireValidRecordKey(key);
    final cloned = cloneJsonRecord(value);
    final bucket = draftCollections.putIfAbsent(
      collection,
      () => <String, Map<String, Object?>>{},
    );
    bucket[key] = cloned;
    _hasMutations = true;
  }

  @override
  bool delete(String collection, String key) {
    requireValidCollectionName(collection);
    requireValidRecordKey(key);
    final bucket = draftCollections[collection];
    if (bucket == null || !bucket.containsKey(key)) {
      return false;
    }
    bucket.remove(key);
    if (bucket.isEmpty) {
      draftCollections.remove(collection);
    }
    _hasMutations = true;
    return true;
  }

  @override
  bool deleteCollection(String collection) {
    requireValidCollectionName(collection);
    final removed = draftCollections.remove(collection) != null;
    if (removed) {
      _hasMutations = true;
    }
    return removed;
  }
}

/// A deterministic single-step forward schema migration (`vN -> vN+1`).
final class StorageMigration {
  StorageMigration({
    required this.fromVersion,
    required this.toVersion,
    required this.migrate,
  }) {
    if (fromVersion < 1) {
      throw ArgumentError.value(
        fromVersion,
        'fromVersion',
        'Migration fromVersion must be >= 1.',
      );
    }
    if (toVersion != fromVersion + 1) {
      throw ArgumentError.value(
        toVersion,
        'toVersion',
        'Migration must advance strictly by 1 (expected ${fromVersion + 1}).',
      );
    }
  }

  final int fromVersion;
  final int toVersion;
  final FutureOr<void> Function(StorageTransaction tx) migrate;
}

/// Validates and executes ordered forward schema migrations on an isolated
/// draft snapshot.
final class StorageMigrationRunner {
  StorageMigrationRunner(List<StorageMigration> migrations)
    : _byFromVersion = _indexMigrations(migrations);

  final Map<int, StorageMigration> _byFromVersion;

  static Map<int, StorageMigration> _indexMigrations(
    List<StorageMigration> migrations,
  ) {
    final indexed = <int, StorageMigration>{};
    for (final migration in migrations) {
      if (indexed.containsKey(migration.fromVersion)) {
        throw ArgumentError(
          'Duplicate migration registered for fromVersion ${migration.fromVersion}.',
        );
      }
      indexed[migration.fromVersion] = migration;
    }
    return indexed;
  }

  Future<StorageSnapshot> migrate({
    required StorageSnapshot snapshot,
    required int targetSchemaVersion,
    required DateTime Function() now,
  }) async {
    if (snapshot.schemaVersion == targetSchemaVersion) {
      return snapshot;
    }
    if (snapshot.schemaVersion > targetSchemaVersion) {
      throw UnsupportedSchemaVersionError(
        storedVersion: snapshot.schemaVersion,
        supportedVersion: targetSchemaVersion,
      );
    }

    final draftCollections = cloneCollections(snapshot.collections);
    var currentVersion = snapshot.schemaVersion;

    while (currentVersion < targetSchemaVersion) {
      final nextVersion = currentVersion + 1;
      final step = _byFromVersion[currentVersion];
      if (step == null) {
        throw StorageMigrationError(
          'Missing migration step from v$currentVersion to v$nextVersion.',
          fromVersion: currentVersion,
          toVersion: nextVersion,
        );
      }

      final tx = DraftStorageTransaction(draftCollections);
      try {
        await step.migrate(tx);
      } on StorageMigrationError {
        rethrow;
      } on Object catch (error) {
        throw StorageMigrationError(
          'Migration step failed.',
          fromVersion: currentVersion,
          toVersion: nextVersion,
          cause: error,
        );
      }

      currentVersion = nextVersion;
    }

    return StorageSnapshot(
      schemaVersion: targetSchemaVersion,
      updatedAtUtc: now().toUtc(),
      collections: draftCollections,
    );
  }
}
