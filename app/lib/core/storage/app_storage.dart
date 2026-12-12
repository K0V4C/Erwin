import 'backends/default_storage_backend.dart';
import 'local_store.dart';
import 'repository.dart';
import 'storage_backend.dart';
import 'storage_error.dart';
import 'storage_migration.dart';
import 'storage_snapshot.dart';

/// Application-level storage dependency container injected via [StorageScope].
final class AppStorage {
  AppStorage({required this.store})
    : settings = LocalKeyValueRepository(
        store: store,
        collection: settingsCollection,
      );

  factory AppStorage.inMemory({
    int targetSchemaVersion = kCurrentStorageSchemaVersion,
    List<StorageMigration> migrations = const <StorageMigration>[],
    InMemoryStorageBackend? backend,
    DateTime Function()? now,
  }) {
    return AppStorage(
      store: LocalStore.inMemory(
        targetSchemaVersion: targetSchemaVersion,
        migrations: migrations,
        backend: backend,
        now: now,
      ),
    );
  }

  factory AppStorage.platformDefault({
    int targetSchemaVersion = kCurrentStorageSchemaVersion,
    List<StorageMigration> migrations = const <StorageMigration>[],
    DateTime Function()? now,
  }) {
    return AppStorage(
      store: LocalStore(
        backend: createDefaultStorageBackend(),
        targetSchemaVersion: targetSchemaVersion,
        migrations: migrations,
        now: now,
      ),
    );
  }

  static const String settingsCollection = 'settings';

  final LocalStore store;
  final KeyValueRepository settings;
  StorageError? _startupError;

  StorageError? get startupError => _startupError;

  bool get isReady => store.isOpen && _startupError == null;

  EntityRepository<T> entityRepository<T>({
    required String collection,
    required EntityCodec<T> codec,
  }) {
    return LocalEntityRepository<T>(
      store: store,
      collection: collection,
      codec: codec,
    );
  }

  KeyValueRepository keyValueRepository({required String collection}) {
    return LocalKeyValueRepository(store: store, collection: collection);
  }

  Future<void> open() async {
    await store.open();
    _startupError = null;
  }

  /// Attempts to open the store, capturing any [StorageError] on [startupError]
  /// so app launch can surface recovery UI without crashing or wiping data.
  Future<bool> tryOpen() async {
    try {
      await store.open();
      _startupError = null;
      return true;
    } on StorageError catch (error) {
      _startupError = error;
      return false;
    }
  }

  Future<void> close() => store.close();
}
