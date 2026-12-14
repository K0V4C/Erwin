import '../storage_backend.dart';
import '../storage_error.dart';

/// Fallback stub when neither `dart:io` nor `dart:js_interop` is available.
StorageBackend createDefaultStorageBackend() {
  throw const StorageIoError(
    'No local storage backend is available on this platform.',
    operation: 'init',
  );
}
