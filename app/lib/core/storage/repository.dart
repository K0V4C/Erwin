import '../domain/entity_id.dart';
import 'local_store.dart';
import 'storage_error.dart';
import 'storage_migration.dart';
import 'storage_snapshot.dart';

/// Bidirectional JSON codec for domain entities stored in [EntityRepository].
abstract interface class EntityCodec<T> {
  Map<String, Object?> toJson(T entity);

  T fromJson(Map<String, Object?> json);
}

/// Typed repository contract keyed by validated [EntityId].
abstract interface class EntityRepository<T> {
  Future<T?> getById(EntityId id);

  Future<List<T>> getAll();

  Future<void> save(EntityId id, T entity);

  Future<void> saveAll(Map<EntityId, T> entities);

  Future<bool> delete(EntityId id);
}

/// [EntityRepository] implementation backed by [LocalStore].
final class LocalEntityRepository<T> implements EntityRepository<T> {
  LocalEntityRepository({
    required this._store,
    required this.collection,
    required this._codec,
  }) {
    requireValidCollectionName(collection);
  }

  final LocalStore _store;
  final String collection;
  final EntityCodec<T> _codec;

  @override
  Future<T?> getById(EntityId id) async {
    final raw = await _store.get(collection, id.value);
    if (raw == null) {
      return null;
    }
    return _decodeRecord(id.value, raw);
  }

  @override
  Future<List<T>> getAll() async {
    final records = await _store.getAll(collection);
    final keys = records.keys.toList()..sort();
    final entities = <T>[];
    for (final key in keys) {
      try {
        EntityId.parse(key);
      } on FormatException catch (error) {
        throw StorageCorruptionError(
          'Persisted entity key is not a valid EntityId.',
          collection: collection,
          recordId: key,
          cause: error,
        );
      }
      entities.add(_decodeRecord(key, records[key]!));
    }
    return List<T>.unmodifiable(entities);
  }

  @override
  Future<void> save(EntityId id, T entity) async {
    final encoded = _codec.toJson(entity);
    await _store.put(collection, id.value, encoded);
  }

  @override
  Future<void> saveAll(Map<EntityId, T> entities) async {
    if (entities.isEmpty) {
      await _store.transaction<void>((_) {});
      return;
    }
    final encodedEntries = <String, Map<String, Object?>>{};
    for (final entry in entities.entries) {
      encodedEntries[entry.key.value] = cloneJsonRecord(
        _codec.toJson(entry.value),
      );
    }
    await _store.transaction<void>((StorageTransaction tx) {
      for (final entry in encodedEntries.entries) {
        tx.put(collection, entry.key, entry.value);
      }
    });
  }

  @override
  Future<bool> delete(EntityId id) => _store.delete(collection, id.value);

  T _decodeRecord(String recordId, Map<String, Object?> raw) {
    try {
      return _codec.fromJson(raw);
    } on StorageError {
      rethrow;
    } on FormatException catch (error) {
      throw StorageCorruptionError(
        'Failed to parse persisted entity record.',
        collection: collection,
        recordId: recordId,
        cause: error,
      );
    } on TypeError catch (error) {
      throw StorageCorruptionError(
        'Persisted entity record has an unexpected field type.',
        collection: collection,
        recordId: recordId,
        cause: error,
      );
    } on RangeError catch (error) {
      throw StorageCorruptionError(
        'Persisted entity record contains out-of-range values.',
        collection: collection,
        recordId: recordId,
        cause: error,
      );
    } on ArgumentError catch (error) {
      throw StorageCorruptionError(
        'Persisted entity record contains invalid values.',
        collection: collection,
        recordId: recordId,
        cause: error,
      );
    } on StateError catch (error) {
      throw StorageCorruptionError(
        'Persisted entity record violates domain invariants.',
        collection: collection,
        recordId: recordId,
        cause: error,
      );
    } on Exception catch (error) {
      throw StorageCorruptionError(
        'Failed to deserialize persisted entity record.',
        collection: collection,
        recordId: recordId,
        cause: error,
      );
    }
  }
}

/// Repository contract for named JSON document collections (e.g. `'settings'`).
abstract interface class KeyValueRepository {
  Future<Map<String, Object?>?> get(String key);

  Future<Map<String, Map<String, Object?>>> getAll();

  Future<void> set(String key, Map<String, Object?> value);

  Future<bool> delete(String key);
}

/// [KeyValueRepository] implementation backed by [LocalStore].
final class LocalKeyValueRepository implements KeyValueRepository {
  LocalKeyValueRepository({required this._store, required this.collection}) {
    requireValidCollectionName(collection);
  }

  final LocalStore _store;
  final String collection;

  @override
  Future<Map<String, Object?>?> get(String key) => _store.get(collection, key);

  @override
  Future<Map<String, Map<String, Object?>>> getAll() =>
      _store.getAll(collection);

  @override
  Future<void> set(String key, Map<String, Object?> value) =>
      _store.put(collection, key, value);

  @override
  Future<bool> delete(String key) => _store.delete(collection, key);
}
