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
    bool? isWindows,
  }) : _directory = directory,
       _directoryResolver = directoryResolver,
       _isWindows = isWindows ?? Platform.isWindows {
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
  static const Set<int> _posixPermissionErrorCodes = <int>{1, 13, 30};

  // Windows: ERROR_ACCESS_DENIED (5), ERROR_WRITE_PROTECT (19).
  static const Set<int> _windowsPermissionErrorCodes = <int>{5, 19};

  // POSIX: ENOENT (2).
  static const Set<int> _posixNotFoundErrorCodes = <int>{2};

  // Windows: ERROR_FILE_NOT_FOUND (2), ERROR_PATH_NOT_FOUND (3).
  static const Set<int> _windowsNotFoundErrorCodes = <int>{2, 3};

  // Standard macOS root symlinks (/var -> /private/var, etc.) used by system temp.
  static const Set<String> _macOsSystemRootAliases = <String>{
    '/var',
    '/tmp',
    '/etc',
  };

  final Directory? _directory;
  final StorageDirectoryResolver? _directoryResolver;
  final String fileName;
  final StorageFileReplacer? _replaceFile;
  final bool _isWindows;

  @override
  Future<Uint8List?> readRaw() async {
    try {
      final dir = await _resolveDirectory();
      await _assertNoSymlinkedPathComponents(dir.path, operation: 'read');

      final String canonicalDir;
      try {
        canonicalDir = await dir.resolveSymbolicLinks();
      } on FileSystemException catch (error) {
        if (_isNotFoundError(error)) {
          return null;
        }
        throw _mapFileSystemException(error, operation: 'read');
      }

      final dirType = await FileSystemEntity.type(
        canonicalDir,
        followLinks: false,
      );
      if (dirType != FileSystemEntityType.directory) {
        throw const StorageIoError(
          'Storage directory path is not a directory.',
          operation: 'read',
        );
      }

      final targetPath = _joinPath(canonicalDir, fileName);
      final entityType = await FileSystemEntity.type(
        targetPath,
        followLinks: false,
      );
      if (entityType == FileSystemEntityType.link) {
        throw const StorageIoError(
          'Refusing to read symbolic link at storage target.',
          operation: 'read',
        );
      }
      if (entityType != FileSystemEntityType.file &&
          entityType != FileSystemEntityType.notFound) {
        throw const StorageIoError(
          'Storage target is not a regular file.',
          operation: 'read',
        );
      }

      final RandomAccessFile raf;
      try {
        raf = await File(targetPath).open(mode: FileMode.read);
      } on FileSystemException catch (error) {
        if (_isNotFoundError(error)) {
          return null;
        }
        throw _mapFileSystemException(error, operation: 'read');
      }

      try {
        final resolvedTarget = await File(targetPath).resolveSymbolicLinks();
        if (resolvedTarget != targetPath) {
          throw const StorageIoError(
            'Refusing to read redirected storage target.',
            operation: 'read',
          );
        }
        final length = await raf.length();
        final bytes = await raf.read(length);
        return Uint8List.fromList(bytes);
      } finally {
        await raf.close();
      }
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
      await _assertNoSymlinkedPathComponents(dir.path, operation: 'write');

      String canonicalDir;
      try {
        canonicalDir = await dir.resolveSymbolicLinks();
      } on FileSystemException catch (error) {
        if (!_isNotFoundError(error)) {
          throw _mapFileSystemException(error, operation: 'write');
        }
        await dir.create(recursive: true);
        await _assertNoSymlinkedPathComponents(dir.path, operation: 'write');
        canonicalDir = await dir.resolveSymbolicLinks();
      }

      final dirType = await FileSystemEntity.type(
        canonicalDir,
        followLinks: false,
      );
      if (dirType != FileSystemEntityType.directory) {
        throw const StorageIoError(
          'Storage directory path is not a directory.',
          operation: 'write',
        );
      }

      final targetPath = _joinPath(canonicalDir, fileName);
      await _assertRegularFileOrAbsent(targetPath, operation: 'write');

      tempFile = await _createExclusiveTempFile(canonicalDir);
      final raf = await tempFile.open(mode: FileMode.writeOnly);
      try {
        await raf.writeFrom(bytes);
        await raf.flush();
      } finally {
        await raf.close();
      }

      await _assertRegularFileOrAbsent(targetPath, operation: 'write');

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

  Future<void> _assertNoSymlinkedPathComponents(
    String dirPath, {
    required String operation,
  }) async {
    final absPath = Directory(dirPath).absolute.path;
    final prefixes = _pathPrefixes(absPath);
    for (final prefix in prefixes) {
      if (Platform.isMacOS && _macOsSystemRootAliases.contains(prefix)) {
        continue;
      }
      final type = await FileSystemEntity.type(prefix, followLinks: false);
      if (type == FileSystemEntityType.link) {
        throw StorageIoError(
          'Refusing to traverse symbolic link in storage directory path.',
          operation: operation,
        );
      }
      if (type == FileSystemEntityType.notFound) {
        break;
      }
      if (type != FileSystemEntityType.directory) {
        throw StorageIoError(
          'Storage directory path contains a non-directory component.',
          operation: operation,
        );
      }
    }
  }

  List<String> _pathPrefixes(String absPath) {
    final prefixes = <String>[];
    if (Platform.isWindows) {
      final normalized = absPath.replaceAll('/', r'\');
      final segments = normalized.split(r'\');
      if (segments.isEmpty) {
        return prefixes;
      }
      var current = segments.first;
      for (var i = 1; i < segments.length; i++) {
        final seg = segments[i];
        if (seg.isEmpty) {
          continue;
        }
        current = current.endsWith(r'\') ? '$current$seg' : '$current\\$seg';
        prefixes.add(current);
      }
      return prefixes;
    }

    final segments = absPath.split('/');
    var current = '';
    for (final seg in segments) {
      if (seg.isEmpty) {
        continue;
      }
      current = '$current/$seg';
      prefixes.add(current);
    }
    return prefixes;
  }

  Future<void> _assertRegularFileOrAbsent(
    String targetPath, {
    required String operation,
  }) async {
    final targetType = await FileSystemEntity.type(
      targetPath,
      followLinks: false,
    );
    if (targetType == FileSystemEntityType.link) {
      throw StorageIoError(
        'Refusing to overwrite symbolic link at storage target.',
        operation: operation,
      );
    }
    if (targetType != FileSystemEntityType.file &&
        targetType != FileSystemEntityType.notFound) {
      throw StorageIoError(
        'Storage target is not a regular file.',
        operation: operation,
      );
    }
    if (targetType == FileSystemEntityType.file) {
      final resolvedTarget = await File(targetPath).resolveSymbolicLinks();
      if (resolvedTarget != targetPath) {
        throw StorageIoError(
          'Refusing to overwrite redirected storage target.',
          operation: operation,
        );
      }
      return;
    }

    // Confirm genuine absence rather than a masked permission/lookup failure.
    try {
      await File(targetPath).resolveSymbolicLinks();
    } on FileSystemException catch (error) {
      if (_isNotFoundError(error)) {
        return;
      }
      throw _mapFileSystemException(error, operation: operation);
    }
  }

  Future<File> _createExclusiveTempFile(String canonicalDir) async {
    const maxAttempts = 4;
    for (var attempt = 0; attempt < maxAttempts; attempt++) {
      final uniqueSuffix =
          '$pid.${DateTime.now().microsecondsSinceEpoch}.${_tempFileSequence++}';
      final candidate = File(
        _joinPath(canonicalDir, '.$fileName.$uniqueSuffix.tmp'),
      );
      try {
        await candidate.create(exclusive: true);
        final createdType = await FileSystemEntity.type(
          candidate.path,
          followLinks: false,
        );
        if (createdType != FileSystemEntityType.file) {
          throw const StorageIoError(
            'Created temporary storage file is not a regular file.',
            operation: 'write',
          );
        }
        return candidate;
      } on FileSystemException catch (error) {
        if (attempt + 1 < maxAttempts && _isAlreadyExistsError(error)) {
          continue;
        }
        rethrow;
      }
    }
    throw const StorageIoError(
      'Unable to allocate exclusive temporary storage file.',
      operation: 'write',
    );
  }

  bool _isNotFoundError(FileSystemException error) {
    final osCode = error.osError?.errorCode;
    if (osCode == null) {
      return false;
    }
    final notFoundCodes = _isWindows
        ? _windowsNotFoundErrorCodes
        : _posixNotFoundErrorCodes;
    return notFoundCodes.contains(osCode);
  }

  bool _isAlreadyExistsError(FileSystemException error) {
    final osCode = error.osError?.errorCode;
    if (osCode == null) {
      return false;
    }
    // POSIX: EEXIST (17). Windows: ERROR_FILE_EXISTS (80), ERROR_ALREADY_EXISTS (183).
    return _isWindows ? (osCode == 80 || osCode == 183) : osCode == 17;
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
    final permissionCodes = _isWindows
        ? _windowsPermissionErrorCodes
        : _posixPermissionErrorCodes;
    if (osCode != null && permissionCodes.contains(osCode)) {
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
