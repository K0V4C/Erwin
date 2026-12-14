import 'package:path_provider/path_provider.dart';

import '../storage_backend.dart';
import 'file_storage_backend.dart';

/// Creates the default native filesystem storage backend under the OS
/// application support directory.
StorageBackend createDefaultStorageBackend() {
  return FileStorageBackend(directoryResolver: getApplicationSupportDirectory);
}
