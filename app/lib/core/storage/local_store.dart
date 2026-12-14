import 'dart:async';

import 'storage_backend.dart';
import 'storage_error.dart';
import 'storage_migration.dart';
import 'storage_snapshot.dart';

enum _StoreLifecycle { unopened, open, closed }

/// Offline-first, versioned local persistence engine with deterministic
/// forward schema migrations and atomic transaction commits.
///
/// Async operations are serialized in FIFO order per [LocalStore] instance.
/// Atomic file replacement does not coordinate concurrent writers across
/// independent store instances, OS processes, or browser tabs.
final class LocalStore {
  LocalStore({
    required this._backend,
    int targetSchemaVersion = kCurrentStorageSchemaVersion,
    List<StorageMigration> migrations = const <StorageMigration>[],
    DateTime Function()? now,
    int maxPayloadBytes = kMaxStoragePayloadBytes,
  }) : _targetSchemaVersion = targetSchemaVersion,
       _migrationRunner = StorageMigrationRunner(migrations),
       _now = now ?? _defaultNow,
       _maxPayloadBytes = maxPayloadBytes {
    if (targetSchemaVersion < 1) {
      throw ArgumentError.value(
        targetSchemaVersion,
        'targetSchemaVersion',
        'Target schema version must be >= 1.',
      );
    }
    if (maxPayloadBytes < 1) {
      throw ArgumentError.value(
        maxPayloadBytes,
        'maxPayloadBytes',
        'Maximum payload bytes must be >= 1.',
      );
    }
  }

  /// Creates a [LocalStore] backed by [InMemoryStorageBackend] for tests.
  factory LocalStore.inMemory({
    int targetSchemaVersion = kCurrentStorageSchemaVersion,
    List<StorageMigration> migrations = const <StorageMigration>[],
    InMemoryStorageBackend? backend,
    DateTime Function()? now,
    int maxPayloadBytes = kMaxStoragePayloadBytes,
  }) {
    return LocalStore(
      backend: backend ?? InMemoryStorageBackend(),
      targetSchemaVersion: targetSchemaVersion,
      migrations: migrations,
      now: now,
      maxPayloadBytes: maxPayloadBytes,
    );
  }

  static DateTime _defaultNow() => DateTime.now().toUtc();

  final StorageBackend _backend;
  final int _targetSchemaVersion;
  final StorageMigrationRunner _migrationRunner;
  final DateTime Function() _now;
  final int _maxPayloadBytes;
  final Object _txZoneKey = Object();

  _StoreLifecycle _lifecycle = _StoreLifecycle.unopened;
  StorageSnapshot? _snapshot;
  Future<void>? _tail;

  bool get isOpen => _lifecycle == _StoreLifecycle.open;

  bool get isClosed => _lifecycle == _StoreLifecycle.closed;

  int? get schemaVersion => _snapshot?.schemaVersion;

  Future<void> open() {
    _guardNotInTransaction('open');
    return _enqueue<void>(() async {
      if (_lifecycle == _StoreLifecycle.closed) {
        throw const StorageStateError(
          'Cannot open a closed LocalStore.',
          operation: 'open',
        );
      }
      if (_lifecycle == _StoreLifecycle.open) {
        return;
      }

      final raw = await _backend.readRaw();
      if (raw == null) {
        final fresh = StorageSnapshot.empty(
          schemaVersion: _targetSchemaVersion,
          updatedAtUtc: _now().toUtc(),
        );
        await _backend.writeRaw(
          fresh.encode(maxPayloadBytes: _maxPayloadBytes),
        );
        _snapshot = fresh;
        _lifecycle = _StoreLifecycle.open;
        return;
      }

      final decoded = StorageSnapshot.decode(
        raw,
        maxSupportedSchemaVersion: _targetSchemaVersion,
        maxPayloadBytes: _maxPayloadBytes,
      );

      if (decoded.schemaVersion < _targetSchemaVersion) {
        final migrated = await runZoned<Future<StorageSnapshot>>(
          () => _migrationRunner.migrate(
            snapshot: decoded,
            targetSchemaVersion: _targetSchemaVersion,
            now: _now,
          ),
          zoneValues: <Object, Object?>{_txZoneKey: true},
        );
        try {
          final encoded = migrated.encode(maxPayloadBytes: _maxPayloadBytes);
          await _backend.writeRaw(encoded);
        } on Object catch (error) {
          throw StorageMigrationError(
            'Failed to commit migrated store snapshot.',
            fromVersion: decoded.schemaVersion,
            toVersion: _targetSchemaVersion,
            cause: error,
          );
        }
        _snapshot = migrated;
      } else {
        _snapshot = decoded;
      }

      _lifecycle = _StoreLifecycle.open;
    });
  }

  Future<void> close() {
    _guardNotInTransaction('close');
    return _enqueue<void>(() async {
      _snapshot = null;
      _lifecycle = _StoreLifecycle.closed;
    });
  }

  Future<Map<String, Object?>?> get(String collection, String key) {
    _guardNotInTransaction('get');
    requireValidCollectionName(collection);
    requireValidRecordKey(key);
    return _enqueue<Map<String, Object?>?>(() async {
      final snapshot = _requireOpen('get');
      final record = snapshot.collections[collection]?[key];
      return record == null ? null : cloneJsonRecord(record);
    });
  }

  Future<Map<String, Map<String, Object?>>> getAll(String collection) {
    _guardNotInTransaction('getAll');
    requireValidCollectionName(collection);
    return _enqueue<Map<String, Map<String, Object?>>>(() async {
      final snapshot = _requireOpen('getAll');
      final records = snapshot.collections[collection];
      if (records == null) {
        return <String, Map<String, Object?>>{};
      }
      final result = <String, Map<String, Object?>>{};
      for (final entry in records.entries) {
        result[entry.key] = cloneJsonRecord(entry.value);
      }
      return result;
    });
  }

  Future<void> put(String collection, String key, Map<String, Object?> value) {
    _guardNotInTransaction('put');
    requireValidCollectionName(collection);
    requireValidRecordKey(key);
    final validated = cloneJsonRecord(value);
    return transaction<void>((StorageTransaction tx) {
      tx.put(collection, key, validated);
    });
  }

  Future<bool> delete(String collection, String key) {
    _guardNotInTransaction('delete');
    requireValidCollectionName(collection);
    requireValidRecordKey(key);
    return transaction<bool>((StorageTransaction tx) {
      return tx.delete(collection, key);
    });
  }

  /// Executes [action] against an isolated deep-cloned draft snapshot and
  /// atomically commits the result if [action] succeeds and mutated state.
  Future<T> transaction<T>(FutureOr<T> Function(StorageTransaction tx) action) {
    _guardNotInTransaction('transaction');
    return _enqueue<T>(() async {
      final current = _requireOpen('transaction');
      final draftCollections = cloneCollections(current.collections);
      final tx = DraftStorageTransaction(draftCollections);

      final result = await runZoned<Future<T>>(
        () async => await action(tx),
        zoneValues: <Object, Object?>{_txZoneKey: true},
      );

      if (!tx.hasMutations) {
        return result;
      }

      final nextSnapshot = StorageSnapshot(
        schemaVersion: current.schemaVersion,
        updatedAtUtc: _now().toUtc(),
        collections: draftCollections,
      );
      final encoded = nextSnapshot.encode(maxPayloadBytes: _maxPayloadBytes);
      await _backend.writeRaw(encoded);
      _snapshot = nextSnapshot;
      return result;
    });
  }

  void _guardNotInTransaction(String operation) {
    if (Zone.current[_txZoneKey] == true) {
      throw StorageStateError(
        'Cannot invoke $operation while already inside a LocalStore transaction.',
        operation: operation,
      );
    }
  }

  StorageSnapshot _requireOpen(String operation) {
    if (_lifecycle == _StoreLifecycle.closed) {
      throw StorageStateError(
        'Cannot perform $operation on a closed LocalStore.',
        operation: operation,
      );
    }
    final snapshot = _snapshot;
    if (_lifecycle != _StoreLifecycle.open || snapshot == null) {
      throw StorageStateError(
        'Cannot perform $operation before LocalStore.open() succeeds.',
        operation: operation,
      );
    }
    return snapshot;
  }

  Future<T> _enqueue<T>(Future<T> Function() action) {
    final previous = _tail;
    final done = Completer<void>();
    final currentTail = done.future;
    _tail = currentTail;

    Future<T> run() async {
      if (previous != null) {
        await previous;
      }
      try {
        return await action();
      } finally {
        if (identical(_tail, currentTail)) {
          _tail = null;
        }
        done.complete();
      }
    }

    return run();
  }
}
