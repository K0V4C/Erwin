import 'dart:io';
import 'dart:math';
import 'dart:typed_data';

import '../storage_backend.dart';
import '../storage_error.dart';
import '../storage_snapshot.dart';
import 'native_file_ops.dart';

typedef StorageDirectoryResolver = Future<Directory> Function();
typedef StorageFileReplacer = Future<void> Function(
  File tempFile,
  String targetPath,
);
typedef StorageEntityTypeResolver = Future<FileSystemEntityType> Function(
  String path, {
  required bool followLinks,
});
typedef StorageLinkTargetResolver = Future<String> Function(String path);

/// Native filesystem [StorageBackend] using atomic temp-file + flush + rename.
final class FileStorageBackend implements StorageBackend {
  FileStorageBackend({
    Directory? directory,
    StorageDirectoryResolver? directoryResolver,
    this.fileName = defaultFileName,
    this.maxPayloadBytes = kMaxStoragePayloadBytes,
    this._replaceFile,
    this._onBeforeCommit,
    bool? isWindows,
    bool? isDarwin,
    bool? isAndroid,
    StorageEntityTypeResolver? entityTypeResolver,
    StorageLinkTargetResolver? linkTargetResolver,
  }) : _directory = directory,
       _directoryResolver = directoryResolver,
       _isWindows = isWindows ?? Platform.isWindows,
       _isDarwin = isDarwin ?? (Platform.isMacOS || Platform.isIOS),
       _isAndroid = isAndroid ?? Platform.isAndroid,
       _hasCustomResolvers =
           entityTypeResolver != null || linkTargetResolver != null,
       _entityType = entityTypeResolver ?? FileSystemEntity.type,
       _resolveSymlinks =
           linkTargetResolver ??
           ((String path) => Directory(path).resolveSymbolicLinks()) {
    if (directory == null && directoryResolver == null) {
      throw ArgumentError(
        'Either directory or directoryResolver must be provided.',
      );
    }
    if (maxPayloadBytes <= 0) {
      throw ArgumentError.value(
        maxPayloadBytes,
        'maxPayloadBytes',
        'Maximum payload size must be greater than zero.',
      );
    }
    validateStorageFileName(fileName);
  }

  static const String defaultFileName = 'erwin_store.json';

  static final Random _secureRandom = Random.secure();

  // POSIX: EPERM (1), EACCES (13), EROFS (30).
  static const Set<int> _posixPermissionErrorCodes = <int>{1, 13, 30};

  // Windows: ERROR_ACCESS_DENIED (5), ERROR_WRITE_PROTECT (19).
  static const Set<int> _windowsPermissionErrorCodes = <int>{5, 19};

  // POSIX: ENOENT (2).
  static const Set<int> _posixNotFoundErrorCodes = <int>{2};

  // Windows: ERROR_FILE_NOT_FOUND (2), ERROR_PATH_NOT_FOUND (3).
  static const Set<int> _windowsNotFoundErrorCodes = <int>{2, 3};

  // Standard macOS/iOS root symlinks (/var -> /private/var, etc.).
  static const Set<String> _darwinSystemRootAliases = <String>{
    '/var',
    '/tmp',
    '/etc',
  };

  // Standard Android OS alias pair (/data/data <-> /data/user/0).
  static const Set<String> _androidDataAliasPair = <String>{
    '/data/user/0',
    '/data/data',
  };

  final Directory? _directory;
  final StorageDirectoryResolver? _directoryResolver;
  final String fileName;
  final int maxPayloadBytes;
  final StorageFileReplacer? _replaceFile;
  final NativeBeforeCommitHook? _onBeforeCommit;
  final bool _isWindows;
  final bool _isDarwin;
  final bool _isAndroid;
  final bool _hasCustomResolvers;
  final StorageEntityTypeResolver _entityType;
  final StorageLinkTargetResolver _resolveSymlinks;

  bool get _usePosixHandleOps =>
      !_hasCustomResolvers && !_isWindows && !Platform.isWindows;

  bool get _useWindowsHandleOps =>
      !_hasCustomResolvers && _isWindows && Platform.isWindows;

  @override
  Future<Uint8List?> readRaw() async {
    try {
      final dir = await _resolveDirectory();
      _assertNoRelativeSegments(dir.path, operation: 'read');
      final absPath = _absolutePath(dir.path);
      _assertNoRelativeSegments(absPath, operation: 'read');

      if (_usePosixHandleOps) {
        return await PosixHandleFileOps.instance.readFile(
          absDirPath: absPath,
          fileName: fileName,
          maxPayloadBytes: maxPayloadBytes,
          resolveAllowedAlias: _resolveAllowedSystemRootAlias,
        );
      }

      await _assertNoSymlinkedPathComponents(dir.path, operation: 'read');

      final String canonicalDir;
      try {
        canonicalDir = await _resolveSymlinks(dir.path);
      } on FileSystemException catch (error) {
        if (_isNotFoundError(error)) {
          return null;
        }
        throw _mapFileSystemException(error, operation: 'read');
      }

      final dirType = await _entityType(canonicalDir, followLinks: false);
      if (dirType != FileSystemEntityType.directory) {
        throw const StorageIoError(
          'Storage directory path is not a directory.',
          operation: 'read',
        );
      }

      final targetPath = _joinPath(canonicalDir, fileName);
      if (_useWindowsHandleOps) {
        return WindowsHandleFileOps.instance.readFile(
          targetPath: targetPath,
          maxPayloadBytes: maxPayloadBytes,
        );
      }

      final entityType = await _entityType(targetPath, followLinks: false);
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
        final postOpenType = await _entityType(targetPath, followLinks: false);
        if (postOpenType != FileSystemEntityType.file) {
          throw const StorageIoError(
            'Storage target is not a regular file.',
            operation: 'read',
          );
        }
        final resolvedTarget = await _resolveSymlinks(targetPath);
        if (resolvedTarget != targetPath) {
          throw const StorageIoError(
            'Refusing to read redirected storage target.',
            operation: 'read',
          );
        }

        final length = await raf.length();
        if (length > maxPayloadBytes) {
          throw const StorageCorruptionError(
            'Persisted store exceeds maximum allowed payload size.',
          );
        }

        final builder = BytesBuilder(copy: false);
        var totalBytes = 0;
        const chunkSize = 64 * 1024;
        while (true) {
          final remainingBudget = (maxPayloadBytes + 1) - totalBytes;
          final toRead = remainingBudget < chunkSize
              ? remainingBudget
              : chunkSize;
          final chunk = await raf.read(toRead);
          if (chunk.isEmpty) {
            break;
          }
          totalBytes += chunk.length;
          if (totalBytes > maxPayloadBytes) {
            throw const StorageCorruptionError(
              'Persisted store exceeds maximum allowed payload size.',
            );
          }
          builder.add(chunk);
        }
        return builder.takeBytes();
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
    if (bytes.length > maxPayloadBytes) {
      throw const StorageIoError(
        'Storage payload exceeds maximum allowed payload size.',
        operation: 'write',
      );
    }

    File? tempFile;
    var committed = false;

    try {
      final dir = await _resolveDirectory();
      _assertNoRelativeSegments(dir.path, operation: 'write');
      final absPath = _absolutePath(dir.path);
      _assertNoRelativeSegments(absPath, operation: 'write');

      if (_usePosixHandleOps) {
        await PosixHandleFileOps.instance.writeFile(
          absDirPath: absPath,
          fileName: fileName,
          bytes: bytes,
          resolveAllowedAlias: _resolveAllowedSystemRootAlias,
          replaceFile: _replaceFile,
          onBeforeCommit: _onBeforeCommit,
        );
        return;
      }

      await _assertNoSymlinkedPathComponents(dir.path, operation: 'write');

      String canonicalDir;
      try {
        canonicalDir = await _resolveSymlinks(dir.path);
      } on FileSystemException catch (error) {
        if (!_isNotFoundError(error)) {
          throw _mapFileSystemException(error, operation: 'write');
        }
        await _createDirectoryStepByStep(dir.path);
        await _assertNoSymlinkedPathComponents(dir.path, operation: 'write');
        canonicalDir = await _resolveSymlinks(dir.path);
      }

      final dirType = await _entityType(canonicalDir, followLinks: false);
      if (dirType != FileSystemEntityType.directory) {
        throw const StorageIoError(
          'Storage directory path is not a directory.',
          operation: 'write',
        );
      }

      if (_useWindowsHandleOps) {
        await WindowsHandleFileOps.instance.writeFile(
          canonicalDir: canonicalDir,
          fileName: fileName,
          bytes: bytes,
          replaceFile: _replaceFile,
        );
        return;
      }

      final targetPath = _joinPath(canonicalDir, fileName);
      await _assertRegularFileOrAbsent(targetPath, operation: 'write');

      tempFile = await _createExclusiveTempFile(canonicalDir);
      await _assertContainedRegularTempFile(
        tempFile.path,
        canonicalDir: canonicalDir,
      );
      final raf = await tempFile.open(mode: FileMode.writeOnlyAppend);
      try {
        await _assertContainedRegularTempFile(
          tempFile.path,
          canonicalDir: canonicalDir,
        );
        await raf.writeFrom(bytes);
        await raf.flush();
      } finally {
        await raf.close();
      }

      await _assertContainedRegularTempFile(
        tempFile.path,
        canonicalDir: canonicalDir,
      );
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

  void _assertNoRelativeSegments(String dirPath, {required String operation}) {
    final segments = _isWindows
        ? dirPath.split(RegExp(r'[/\\]'))
        : dirPath.split('/');
    for (final segment in segments) {
      if (segment == '.' || segment == '..') {
        throw StorageIoError(
          'Storage directory path must not contain relative traversal segments.',
          operation: operation,
        );
      }
    }
  }

  String _absolutePath(String dirPath) {
    if (!_isWindows && dirPath.startsWith('/')) {
      return dirPath;
    }
    return Directory(dirPath).absolute.path;
  }

  Future<String?> _resolveAllowedSystemRootAlias(String prefix) async {
    if (_isDarwin && _darwinSystemRootAliases.contains(prefix)) {
      final resolved = await _resolveSymlinks(prefix);
      return resolved == '/private$prefix' ? resolved : null;
    }
    if (_isAndroid && _androidDataAliasPair.contains(prefix)) {
      final resolved = await _resolveSymlinks(prefix);
      return _androidDataAliasPair.contains(resolved) ? resolved : null;
    }
    return null;
  }

  Future<bool> _isAllowedSystemRootAlias(String prefix) async =>
      (await _resolveAllowedSystemRootAlias(prefix)) != null;

  Future<void> _assertNoSymlinkedPathComponents(
    String dirPath, {
    required String operation,
  }) async {
    _assertNoRelativeSegments(dirPath, operation: operation);
    final absPath = _absolutePath(dirPath);
    _assertNoRelativeSegments(absPath, operation: operation);

    final prefixes = _pathPrefixes(absPath);
    for (final prefix in prefixes) {
      final type = await _entityType(prefix, followLinks: false);
      if (type == FileSystemEntityType.link) {
        if (await _isAllowedSystemRootAlias(prefix)) {
          continue;
        }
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

  Future<void> _createDirectoryStepByStep(String dirPath) async {
    _assertNoRelativeSegments(dirPath, operation: 'write');
    final absPath = _absolutePath(dirPath);
    _assertNoRelativeSegments(absPath, operation: 'write');

    final prefixes = _pathPrefixes(absPath);
    for (final prefix in prefixes) {
      final type = await _entityType(prefix, followLinks: false);
      if (type == FileSystemEntityType.directory) {
        continue;
      }
      if (type == FileSystemEntityType.link) {
        if (await _isAllowedSystemRootAlias(prefix)) {
          continue;
        }
        throw const StorageIoError(
          'Refusing to traverse symbolic link in storage directory path.',
          operation: 'write',
        );
      }
      if (type == FileSystemEntityType.notFound) {
        await Directory(prefix).create(recursive: false);
        final createdType = await _entityType(prefix, followLinks: false);
        if (createdType != FileSystemEntityType.directory) {
          throw const StorageIoError(
            'Created storage directory component is not a directory.',
            operation: 'write',
          );
        }
        continue;
      }
      throw const StorageIoError(
        'Storage directory path contains a non-directory component.',
        operation: 'write',
      );
    }
  }

  List<String> _pathPrefixes(String absPath) {
    final prefixes = <String>[];
    if (_isWindows) {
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

  Future<void> _assertContainedRegularTempFile(
    String tempPath, {
    required String canonicalDir,
  }) async {
    final resolvedDir = await _resolveSymlinks(canonicalDir);
    if (resolvedDir != canonicalDir) {
      throw const StorageIoError(
        'Storage directory was redirected during write.',
        operation: 'write',
      );
    }
    final type = await _entityType(tempPath, followLinks: false);
    if (type != FileSystemEntityType.file) {
      throw const StorageIoError(
        'Temporary storage file is no longer a regular file.',
        operation: 'write',
      );
    }
    final resolvedTemp = await _resolveSymlinks(tempPath);
    if (resolvedTemp != tempPath) {
      throw const StorageIoError(
        'Refusing to write to redirected temporary storage file.',
        operation: 'write',
      );
    }
  }

  Future<void> _assertRegularFileOrAbsent(
    String targetPath, {
    required String operation,
  }) async {
    final targetType = await _entityType(targetPath, followLinks: false);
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
      final resolvedTarget = await _resolveSymlinks(targetPath);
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
      await _resolveSymlinks(targetPath);
    } on FileSystemException catch (error) {
      if (_isNotFoundError(error)) {
        return;
      }
      throw _mapFileSystemException(error, operation: operation);
    }
    throw StorageIoError(
      'Storage target appeared concurrently during validation.',
      operation: operation,
    );
  }

  Future<File> _createExclusiveTempFile(String canonicalDir) async {
    const maxAttempts = 4;
    for (var attempt = 0; attempt < maxAttempts; attempt++) {
      final token = _randomHexToken(16);
      final candidate = File(_joinPath(canonicalDir, '.$fileName.$token.tmp'));
      try {
        await candidate.create(exclusive: true);
        await _assertContainedRegularTempFile(
          candidate.path,
          canonicalDir: canonicalDir,
        );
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

  static String _randomHexToken(int byteCount) {
    final buffer = StringBuffer();
    for (var i = 0; i < byteCount; i++) {
      buffer.write(
        _secureRandom.nextInt(256).toRadixString(16).padLeft(2, '0'),
      );
    }
    return buffer.toString();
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
    final sep = _isWindows ? r'\' : '/';
    if (dirPath.endsWith(sep) || dirPath.endsWith('/')) {
      return '$dirPath$childName';
    }
    return '$dirPath$sep$childName';
  }

  Future<void> _bestEffortDelete(File file) async {
    try {
      final type = await _entityType(file.path, followLinks: false);
      if (type == FileSystemEntityType.file) {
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
