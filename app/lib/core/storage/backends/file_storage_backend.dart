import 'dart:io';
import 'dart:typed_data';

import '../storage_backend.dart';
import '../storage_error.dart';
import '../storage_snapshot.dart';

typedef StorageDirectoryResolver = Future<Directory> Function();
typedef StorageFileReplacer = Future<void> Function(
  File tempFile,
  String targetPath,
);

/// Native filesystem [StorageBackend] using atomic temp-file + flush + rename.
final class FileStorageBackend implements StorageBackend {
  FileStorageBackend({
    Directory? directory,
    StorageDirectoryResolver? directoryResolver,
    this.fileName = defaultFileName,
    this._replaceFile,
  }) : _directory = directory,
       _directoryResolver = directoryResolver {
    if (directory == null && directoryResolver == null) {
      throw ArgumentError(
        'Either directory or directoryResolver must be provided.',
      );
    }
    validateStorageFileName(fileName);
  }

  static const String defaultFileName = 'erwin_store.json';

  static int _tempFileSequence = 0;

  // POSIX: EPERM (1), EACCES (13), EROFS (30).
  // Windows: ERROR_ACCESS_DENIED (5), ERROR_WRITE_PROTECT (19).
  static const Set<int> _permissionErrorCodes = <int>{1, 5, 13, 19, 30};

  final Directory? _directory;
  final StorageDirectoryResolver? _directoryResolver;
  final String fileName;
  final StorageFileReplacer? _replaceFile;

  @override
  Future<Uint8List?> readRaw() async {
    try {
      final dir = await _resolveDirectory();
      if (!await dir.exists()) {
        return null;
      }

      final targetPath = _joinPath(dir.path, fileName);
      final entityType = await FileSystemEntity.type(
        targetPath,
        followLinks: false,
      );
      if (entityType == FileSystemEntityType.notFound) {
        return null;
      }
      if (entityType == FileSystemEntityType.link) {
        throw const StorageIoError(
          'Refusing to read symbolic link at storage target.',
          operation: 'read',
        );
      }
      if (entityType != FileSystemEntityType.file) {
        throw const StorageIoError(
          'Storage target is not a regular file.',
          operation: 'read',
        );
      }

      final bytes = await File(targetPath).readAsBytes();
      return Uint8List.fromList(bytes);
    } on StorageError {
      rethrow;
    } on FileSystemException catch (error) {
      throw _mapFileSystemException(error, operation: 'read');
    } on Object catch (error) {
      throw StorageIoError(
        'Failed to read storage file.',
        operation: 'read',
        cause: error,
      );
    }
  }

  @override
  Future<void> writeRaw(Uint8List bytes) async {
    File? tempFile;
    var committed = false;

    try {
      final dir = await _resolveDirectory();
      if (!await dir.exists()) {
        await dir.create(recursive: true);
      }

      final targetPath = _joinPath(dir.path, fileName);
      final targetType = await FileSystemEntity.type(
        targetPath,
        followLinks: false,
      );
      if (targetType == FileSystemEntityType.link) {
        throw const StorageIoError(
          'Refusing to overwrite symbolic link at storage target.',
          operation: 'write',
        );
      }
      if (targetType == FileSystemEntityType.directory) {
        throw const StorageIoError(
          'Storage target path is a directory.',
          operation: 'write',
        );
      }

      final uniqueSuffix =
          '${DateTime.now().microsecondsSinceEpoch}.${_tempFileSequence++}';
      tempFile = File(_joinPath(dir.path, '.$fileName.$uniqueSuffix.tmp'));

      final raf = await tempFile.open(mode: FileMode.writeOnly);
      try {
        await raf.writeFrom(bytes);
        await raf.flush();
      } finally {
        await raf.close();
      }

      final replacer = _replaceFile;
      if (replacer != null) {
        await replacer(tempFile, targetPath);
      } else {
        await tempFile.rename(targetPath);
      }
      committed = true;
    } on StorageError {
      rethrow;
    } on FileSystemException catch (error) {
      throw _mapFileSystemException(error, operation: 'write');
    } on Object catch (error) {
      throw StorageIoError(
        'Failed to write storage file.',
        operation: 'write',
        cause: error,
      );
    } finally {
      if (!committed && tempFile != null) {
        await _bestEffortDelete(tempFile);
      }
    }
  }

  Future<Directory> _resolveDirectory() async {
    final explicit = _directory;
    if (explicit != null) {
      return explicit;
    }
    return _directoryResolver!();
  }

  String _joinPath(String dirPath, String childName) {
    final sep = Platform.pathSeparator;
    if (dirPath.endsWith(sep) || dirPath.endsWith('/')) {
      return '$dirPath$childName';
    }
    return '$dirPath$sep$childName';
  }

  Future<void> _bestEffortDelete(File file) async {
    try {
      if (await file.exists()) {
        await file.delete();
      }
    } on Object {
      // Preserve the original write failure if temp-file cleanup also fails.
    }
  }

  StorageError _mapFileSystemException(
    FileSystemException error, {
    required String operation,
  }) {
    final osCode = error.osError?.errorCode;
    if (osCode != null && _permissionErrorCodes.contains(osCode)) {
      return StoragePermissionError(
        'Filesystem permission denied during storage $operation.',
        operation: operation,
        cause: error,
      );
    }
    return StorageIoError(
      'Filesystem I/O error during storage $operation.',
      operation: operation,
      cause: error,
    );
  }
}
