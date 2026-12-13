import 'dart:convert';
import 'dart:ffi';
import 'dart:io';
import 'dart:math';
import 'dart:typed_data';

import '../storage_error.dart';

typedef PosixAliasResolver = Future<String?> Function(String prefix);
typedef NativeFileReplacer = Future<void> Function(
  File tempFile,
  String targetPath,
);
typedef NativeBeforeCommitHook = Future<void> Function(
  String dirPath,
  String tempPath,
  String targetPath,
);

/// Minimal zero-dependency POSIX handle-bound file operations (`openat`,
/// `mkdirat`, `renameat`, `unlinkat` with `O_NOFOLLOW` and `O_CREAT|O_EXCL`).
///
/// Binds every read, exclusive temp-file creation, and atomic replacement to an
/// opened directory file descriptor (`dirfd`) so ancestor path redirection
/// during I/O cannot escape the validated directory boundary.
final class PosixHandleFileOps {
  PosixHandleFileOps._(DynamicLibrary lib)
    : _malloc = lib
          .lookupFunction<
            Pointer<Void> Function(IntPtr),
            Pointer<Void> Function(int)
          >('malloc'),
      _free = lib
          .lookupFunction<
            Void Function(Pointer<Void>),
            void Function(Pointer<Void>)
          >('free'),
      _errnoFn = lib
          .lookupFunction<Pointer<Int32> Function(), Pointer<Int32> Function()>(
            _errnoSymbol(),
          ),
      _open = lib
          .lookupFunction<
            Int32 Function(Pointer<Uint8>, Int32, VarArgs<(Int32,)>),
            int Function(Pointer<Uint8>, int, int)
          >('open'),
      _openat = lib
          .lookupFunction<
            Int32 Function(Int32, Pointer<Uint8>, Int32, VarArgs<(Int32,)>),
            int Function(int, Pointer<Uint8>, int, int)
          >('openat'),
      _mkdirat = lib
          .lookupFunction<
            Int32 Function(Int32, Pointer<Uint8>, Int32),
            int Function(int, Pointer<Uint8>, int)
          >('mkdirat'),
      _read = lib
          .lookupFunction<
            IntPtr Function(Int32, Pointer<Uint8>, IntPtr),
            int Function(int, Pointer<Uint8>, int)
          >('read'),
      _write = lib
          .lookupFunction<
            IntPtr Function(Int32, Pointer<Uint8>, IntPtr),
            int Function(int, Pointer<Uint8>, int)
          >('write'),
      _lseek = lib
          .lookupFunction<
            Int64 Function(Int32, Int64, Int32),
            int Function(int, int, int)
          >('lseek'),
      _fsync = lib.lookupFunction<Int32 Function(Int32), int Function(int)>(
        'fsync',
      ),
      _close = lib.lookupFunction<Int32 Function(Int32), int Function(int)>(
        'close',
      ),
      _renameat = lib
          .lookupFunction<
            Int32 Function(Int32, Pointer<Uint8>, Int32, Pointer<Uint8>),
            int Function(int, Pointer<Uint8>, int, Pointer<Uint8>)
          >('renameat'),
      _unlinkat = lib
          .lookupFunction<
            Int32 Function(Int32, Pointer<Uint8>, Int32),
            int Function(int, Pointer<Uint8>, int)
          >('unlinkat'),
      _flags = _PosixFlags.forCurrentAbi();

  static PosixHandleFileOps? _instance;

  static PosixHandleFileOps get instance =>
      _instance ??= PosixHandleFileOps._(DynamicLibrary.process());

  static final Random _secureRandom = Random.secure();

  static const int _eperm = 1;
  static const int _enoent = 2;
  static const int _eintr = 4;
  static const int _eacces = 13;
  static const int _eexist = 17;
  static const int _enotdir = 20;
  static const int _eisdir = 21;
  static const int _espipe = 29;
  static const int _erofs = 30;
  static const int _seekSet = 0;
  static const int _seekEnd = 2;
  static const int _dirMode = 0x1c0; // 0700
  static const int _fileMode = 0x180; // 0600

  final Pointer<Void> Function(int) _malloc;
  final void Function(Pointer<Void>) _free;
  final Pointer<Int32> Function() _errnoFn;
  final int Function(Pointer<Uint8>, int, int) _open;
  final int Function(int, Pointer<Uint8>, int, int) _openat;
  final int Function(int, Pointer<Uint8>, int) _mkdirat;
  final int Function(int, Pointer<Uint8>, int) _read;
  final int Function(int, Pointer<Uint8>, int) _write;
  final int Function(int, int, int) _lseek;
  final int Function(int) _fsync;
  final int Function(int) _close;
  final int Function(int, Pointer<Uint8>, int, Pointer<Uint8>) _renameat;
  final int Function(int, Pointer<Uint8>, int) _unlinkat;
  final _PosixFlags _flags;

  int get _errno => _errnoFn().value;

  static String _errnoSymbol() {
    if (Platform.isAndroid) {
      return '__errno';
    }
    if (Platform.isMacOS || Platform.isIOS) {
      return '__error';
    }
    return '__errno_location';
  }

  Future<Uint8List?> readFile({
    required String absDirPath,
    required String fileName,
    required int maxPayloadBytes,
    required PosixAliasResolver resolveAllowedAlias,
  }) async {
    final boundDir = await _openBoundDir(
      absDirPath,
      createMissing: false,
      operation: 'read',
      resolveAllowedAlias: resolveAllowedAlias,
    );
    if (boundDir == null) {
      return null;
    }

    try {
      final fd = _openatPath(
        boundDir.fd,
        fileName,
        _flags.oRdonly | _flags.oNofollow | _flags.oNonblock | _flags.oCloexec,
        0,
      );
      if (fd < 0) {
        final err = _errno;
        if (err == _enoent) {
          return null;
        }
        if (err == _flags.eloop) {
          throw const StorageIoError(
            'Refusing to read symbolic link at storage target.',
            operation: 'read',
          );
        }
        if (err == _eisdir) {
          throw const StorageIoError(
            'Storage target is not a regular file.',
            operation: 'read',
          );
        }
        throw _mapErrno(err, operation: 'read', detail: 'Failed to open file.');
      }

      try {
        return _readRegularFd(fd, maxPayloadBytes: maxPayloadBytes);
      } finally {
        _close(fd);
      }
    } finally {
      _close(boundDir.fd);
    }
  }

  Future<void> writeFile({
    required String absDirPath,
    required String fileName,
    required Uint8List bytes,
    required PosixAliasResolver resolveAllowedAlias,
    NativeFileReplacer? replaceFile,
    NativeBeforeCommitHook? onBeforeCommit,
  }) async {
    final boundDir = (await _openBoundDir(
      absDirPath,
      createMissing: true,
      operation: 'write',
      resolveAllowedAlias: resolveAllowedAlias,
    ))!;

    String? tempName;
    var committed = false;

    try {
      await _assertTargetRegularOrAbsent(boundDir.fd, fileName);

      final created = _createExclusiveTempFd(boundDir.fd, fileName);
      tempName = created.name;
      try {
        _writeAllAndSync(created.fd, bytes);
      } finally {
        _close(created.fd);
      }

      if (onBeforeCommit != null) {
        await onBeforeCommit(
          boundDir.canonicalPath,
          _joinPosix(boundDir.canonicalPath, tempName),
          _joinPosix(boundDir.canonicalPath, fileName),
        );
      }

      await _assertTargetRegularOrAbsent(boundDir.fd, fileName);

      if (replaceFile != null) {
        await replaceFile(
          File(_joinPosix(boundDir.canonicalPath, tempName)),
          _joinPosix(boundDir.canonicalPath, fileName),
        );
      } else {
        final rc = _withCString2(
          tempName,
          fileName,
          (Pointer<Uint8> oldPtr, Pointer<Uint8> newPtr) =>
              _renameat(boundDir.fd, oldPtr, boundDir.fd, newPtr),
        );
        if (rc != 0) {
          throw _mapErrno(
            _errno,
            operation: 'write',
            detail: 'Failed to atomically replace storage file.',
          );
        }
      }
      committed = true;
      _fsync(boundDir.fd);
    } finally {
      if (!committed && tempName != null) {
        _withCString(
          tempName,
          (Pointer<Uint8> ptr) => _unlinkat(boundDir.fd, ptr, 0),
        );
      }
      _close(boundDir.fd);
    }
  }

  Future<_BoundPosixDir?> _openBoundDir(
    String absDirPath, {
    required bool createMissing,
    required String operation,
    required PosixAliasResolver resolveAllowedAlias,
  }) async {
    final segments = absDirPath
        .split('/')
        .where((String s) => s.isNotEmpty)
        .toList();

    var dirfd = _openPath(
      '/',
      _flags.oRdonly | _flags.oDirectory | _flags.oNofollow | _flags.oCloexec,
      0,
    );
    if (dirfd < 0) {
      throw _mapErrno(
        _errno,
        operation: operation,
        detail: 'Failed to open root directory.',
      );
    }

    var currentPrefix = '';
    var canonicalPath = '';

    try {
      for (final segment in segments) {
        currentPrefix = '$currentPrefix/$segment';
        var nextFd = _openatPath(
          dirfd,
          segment,
          _flags.oRdonly |
              _flags.oDirectory |
              _flags.oNofollow |
              _flags.oCloexec,
          0,
        );
        if (nextFd >= 0) {
          _close(dirfd);
          dirfd = nextFd;
          canonicalPath = '$canonicalPath/$segment';
          continue;
        }

        final err = _errno;
        if (err == _flags.eloop) {
          final aliasTarget = await resolveAllowedAlias(currentPrefix);
          if (aliasTarget == null) {
            throw StorageIoError(
              'Refusing to traverse symbolic link in storage directory path.',
              operation: operation,
            );
          }
          final rebound = _openCanonicalNoFollowDir(
            aliasTarget,
            operation: operation,
          );
          _close(dirfd);
          dirfd = rebound;
          canonicalPath = aliasTarget;
          continue;
        }

        if (err == _enoent) {
          if (!createMissing) {
            _close(dirfd);
            return null;
          }
          final mkRc = _withCString(
            segment,
            (Pointer<Uint8> ptr) => _mkdirat(dirfd, ptr, _dirMode),
          );
          if (mkRc != 0 && _errno != _eexist) {
            throw _mapErrno(
              _errno,
              operation: operation,
              detail: 'Failed to create storage directory component.',
            );
          }
          nextFd = _openatPath(
            dirfd,
            segment,
            _flags.oRdonly |
                _flags.oDirectory |
                _flags.oNofollow |
                _flags.oCloexec,
            0,
          );
          if (nextFd < 0) {
            final retryErr = _errno;
            if (retryErr == _flags.eloop) {
              throw StorageIoError(
                'Refusing to traverse symbolic link in storage directory path.',
                operation: operation,
              );
            }
            if (retryErr == _enotdir) {
              throw StorageIoError(
                'Storage directory path contains a non-directory component.',
                operation: operation,
              );
            }
            throw _mapErrno(
              retryErr,
              operation: operation,
              detail: 'Failed to open created storage directory component.',
            );
          }
          _close(dirfd);
          dirfd = nextFd;
          canonicalPath = '$canonicalPath/$segment';
          continue;
        }

        if (err == _enotdir) {
          throw StorageIoError(
            'Storage directory path contains a non-directory component.',
            operation: operation,
          );
        }
        throw _mapErrno(
          err,
          operation: operation,
          detail: 'Failed to open storage directory component.',
        );
      }

      return _BoundPosixDir(
        fd: dirfd,
        canonicalPath: canonicalPath.isEmpty ? '/' : canonicalPath,
      );
    } on Object {
      _close(dirfd);
      rethrow;
    }
  }

  int _openCanonicalNoFollowDir(String absPath, {required String operation}) {
    var dirfd = _openPath(
      '/',
      _flags.oRdonly | _flags.oDirectory | _flags.oNofollow | _flags.oCloexec,
      0,
    );
    if (dirfd < 0) {
      throw _mapErrno(
        _errno,
        operation: operation,
        detail: 'Failed to open root directory.',
      );
    }
    try {
      for (final seg in absPath.split('/').where((String s) => s.isNotEmpty)) {
        final nextFd = _openatPath(
          dirfd,
          seg,
          _flags.oRdonly |
              _flags.oDirectory |
              _flags.oNofollow |
              _flags.oCloexec,
          0,
        );
        if (nextFd < 0) {
          final err = _errno;
          if (err == _flags.eloop) {
            throw StorageIoError(
              'Refusing to traverse symbolic link in storage directory path.',
              operation: operation,
            );
          }
          throw _mapErrno(
            err,
            operation: operation,
            detail: 'Failed to open canonical alias target directory.',
          );
        }
        _close(dirfd);
        dirfd = nextFd;
      }
      return dirfd;
    } on Object {
      _close(dirfd);
      rethrow;
    }
  }

  Uint8List _readRegularFd(int fd, {required int maxPayloadBytes}) {
    final probeBuf = _malloc(1).cast<Uint8>();
    try {
      // Probe 1 byte first: directories fail immediately with EISDIR before
      // lseek, avoiding misclassifying directory offsets as oversized payloads.
      final probeCount = _retryEintr(() => _read(fd, probeBuf, 1));
      if (probeCount < 0) {
        final err = _errno;
        if (err == _eisdir) {
          throw const StorageIoError(
            'Storage target is not a regular file.',
            operation: 'read',
          );
        }
        throw _mapErrno(err, operation: 'read', detail: 'Failed to read file.');
      }

      final length = _lseek(fd, 0, _seekEnd);
      if (length < 0) {
        final err = _errno;
        if (err == _espipe) {
          throw const StorageIoError(
            'Storage target is not a regular file.',
            operation: 'read',
          );
        }
        throw _mapErrno(err, operation: 'read', detail: 'Failed to seek file.');
      }
      if (length > maxPayloadBytes) {
        throw const StorageCorruptionError(
          'Persisted store exceeds maximum allowed payload size.',
        );
      }
      if (probeCount == 0 && length == 0) {
        return Uint8List(0);
      }
      if (_lseek(fd, 0, _seekSet) < 0) {
        throw _mapErrno(
          _errno,
          operation: 'read',
          detail: 'Failed to rewind file.',
        );
      }
    } finally {
      _free(probeBuf.cast<Void>());
    }

    const chunkSize = 64 * 1024;
    final buf = _malloc(chunkSize).cast<Uint8>();
    try {
      final builder = BytesBuilder(copy: false);
      var totalBytes = 0;
      while (true) {
        final remainingBudget = (maxPayloadBytes + 1) - totalBytes;
        final toRead = remainingBudget < chunkSize
            ? remainingBudget
            : chunkSize;
        final count = _retryEintr(() => _read(fd, buf, toRead));
        if (count < 0) {
          final err = _errno;
          if (err == _eisdir) {
            throw const StorageIoError(
              'Storage target is not a regular file.',
              operation: 'read',
            );
          }
          throw _mapErrno(
            err,
            operation: 'read',
            detail: 'Failed to read file.',
          );
        }
        if (count == 0) {
          break;
        }
        totalBytes += count;
        if (totalBytes > maxPayloadBytes) {
          throw const StorageCorruptionError(
            'Persisted store exceeds maximum allowed payload size.',
          );
        }
        builder.add(Uint8List.fromList(buf.asTypedList(count)));
      }
      return builder.takeBytes();
    } finally {
      _free(buf.cast<Void>());
    }
  }

  Future<void> _assertTargetRegularOrAbsent(int dirfd, String fileName) async {
    final fd = _openatPath(
      dirfd,
      fileName,
      _flags.oRdonly | _flags.oNofollow | _flags.oNonblock | _flags.oCloexec,
      0,
    );
    if (fd < 0) {
      final err = _errno;
      if (err == _enoent) {
        return;
      }
      if (err == _flags.eloop) {
        throw const StorageIoError(
          'Refusing to overwrite symbolic link at storage target.',
          operation: 'write',
        );
      }
      if (err == _eisdir) {
        throw const StorageIoError(
          'Storage target is not a regular file.',
          operation: 'write',
        );
      }
      throw _mapErrno(
        err,
        operation: 'write',
        detail: 'Failed to inspect storage target.',
      );
    }

    final probeBuf = _malloc(1).cast<Uint8>();
    try {
      final probeCount = _retryEintr(() => _read(fd, probeBuf, 1));
      if (probeCount < 0) {
        final err = _errno;
        if (err == _eisdir) {
          throw const StorageIoError(
            'Storage target is not a regular file.',
            operation: 'write',
          );
        }
        throw _mapErrno(
          err,
          operation: 'write',
          detail: 'Failed to inspect storage target.',
        );
      }
      if (_lseek(fd, 0, _seekEnd) < 0) {
        final err = _errno;
        if (err == _espipe) {
          throw const StorageIoError(
            'Storage target is not a regular file.',
            operation: 'write',
          );
        }
        throw _mapErrno(
          err,
          operation: 'write',
          detail: 'Failed to inspect storage target.',
        );
      }
    } finally {
      _free(probeBuf.cast<Void>());
      _close(fd);
    }
  }

  _CreatedTempFd _createExclusiveTempFd(int dirfd, String fileName) {
    const maxAttempts = 4;
    for (var attempt = 0; attempt < maxAttempts; attempt++) {
      final token = _randomHexToken(16);
      final candidateName = '.$fileName.$token.tmp';
      final fd = _openatPath(
        dirfd,
        candidateName,
        _flags.oWronly |
            _flags.oCreat |
            _flags.oExcl |
            _flags.oNofollow |
            _flags.oCloexec,
        _fileMode,
      );
      if (fd >= 0) {
        return _CreatedTempFd(name: candidateName, fd: fd);
      }
      final err = _errno;
      if (attempt + 1 < maxAttempts && err == _eexist) {
        continue;
      }
      throw _mapErrno(
        err,
        operation: 'write',
        detail: 'Failed to create exclusive temporary storage file.',
      );
    }
    throw const StorageIoError(
      'Unable to allocate exclusive temporary storage file.',
      operation: 'write',
    );
  }

  void _writeAllAndSync(int fd, Uint8List bytes) {
    if (bytes.isNotEmpty) {
      final buf = _malloc(bytes.length).cast<Uint8>();
      try {
        buf.asTypedList(bytes.length).setAll(0, bytes);
        var offset = 0;
        while (offset < bytes.length) {
          final written = _retryEintr(
            () => _write(fd, buf + offset, bytes.length - offset),
          );
          if (written < 0) {
            throw _mapErrno(
              _errno,
              operation: 'write',
              detail: 'Failed to write temporary storage file.',
            );
          }
          if (written == 0) {
            throw const StorageIoError(
              'Short write while writing temporary storage file.',
              operation: 'write',
            );
          }
          offset += written;
        }
      } finally {
        _free(buf.cast<Void>());
      }
    }
    final syncRc = _retryEintr(() => _fsync(fd));
    if (syncRc != 0) {
      throw _mapErrno(
        _errno,
        operation: 'write',
        detail: 'Failed to flush temporary storage file.',
      );
    }
  }

  int _openPath(String path, int flags, int mode) => _withCString(
    path,
    (Pointer<Uint8> ptr) => _retryEintr(() => _open(ptr, flags, mode)),
  );

  int _openatPath(int dirfd, String name, int flags, int mode) => _withCString(
    name,
    (Pointer<Uint8> ptr) => _retryEintr(() => _openat(dirfd, ptr, flags, mode)),
  );

  int _retryEintr(int Function() fn) {
    while (true) {
      final rc = fn();
      if (rc < 0 && _errno == _eintr) {
        continue;
      }
      return rc;
    }
  }

  T _withCString<T>(String value, T Function(Pointer<Uint8>) fn) {
    final encoded = utf8.encode(value);
    final ptr = _malloc(encoded.length + 1).cast<Uint8>();
    try {
      final list = ptr.asTypedList(encoded.length + 1);
      list.setAll(0, encoded);
      list[encoded.length] = 0;
      return fn(ptr);
    } finally {
      _free(ptr.cast<Void>());
    }
  }

  T _withCString2<T>(
    String a,
    String b,
    T Function(Pointer<Uint8>, Pointer<Uint8>) fn,
  ) => _withCString(a, (Pointer<Uint8> pa) {
    return _withCString(b, (Pointer<Uint8> pb) => fn(pa, pb));
  });

  StorageError _mapErrno(
    int err, {
    required String operation,
    required String detail,
  }) {
    final cause = FileSystemException(detail, '', OSError('POSIX errno', err));
    if (err == _eperm || err == _eacces || err == _erofs) {
      return StoragePermissionError(
        'Permission denied during storage $operation.',
        operation: operation,
        cause: cause,
      );
    }
    return StorageIoError(
      'Filesystem I/O error during storage $operation.',
      operation: operation,
      cause: cause,
    );
  }

  static String _joinPosix(String dir, String child) =>
      dir.endsWith('/') ? '$dir$child' : '$dir/$child';

  static String _randomHexToken(int byteCount) {
    final buffer = StringBuffer();
    for (var i = 0; i < byteCount; i++) {
      buffer.write(
        _secureRandom.nextInt(256).toRadixString(16).padLeft(2, '0'),
      );
    }
    return buffer.toString();
  }
}

final class _BoundPosixDir {
  const _BoundPosixDir({required this.fd, required this.canonicalPath});

  final int fd;
  final String canonicalPath;
}

final class _CreatedTempFd {
  const _CreatedTempFd({required this.name, required this.fd});

  final String name;
  final int fd;
}

final class _PosixFlags {
  const _PosixFlags({
    required this.oRdonly,
    required this.oWronly,
    required this.oCreat,
    required this.oExcl,
    required this.oNonblock,
    required this.oDirectory,
    required this.oNofollow,
    required this.oCloexec,
    required this.eloop,
  });

  factory _PosixFlags.forCurrentAbi() {
    final abi = Abi.current();
    if (abi == Abi.macosArm64 ||
        abi == Abi.macosX64 ||
        abi == Abi.iosArm64 ||
        abi == Abi.iosX64) {
      return const _PosixFlags(
        oRdonly: 0x0000,
        oWronly: 0x0001,
        oCreat: 0x0200,
        oExcl: 0x0800,
        oNonblock: 0x0004,
        oDirectory: 0x100000,
        oNofollow: 0x0100,
        oCloexec: 0x1000000,
        eloop: 62,
      );
    }
    if (abi == Abi.linuxArm64 ||
        abi == Abi.linuxArm ||
        abi == Abi.androidArm64 ||
        abi == Abi.androidArm) {
      return const _PosixFlags(
        oRdonly: 0x0000,
        oWronly: 0x0001,
        oCreat: 0x0040,
        oExcl: 0x0080,
        oNonblock: 0x0800,
        oDirectory: 0x4000,
        oNofollow: 0x8000,
        oCloexec: 0x80000,
        eloop: 40,
      );
    }
    return const _PosixFlags(
      oRdonly: 0x0000,
      oWronly: 0x0001,
      oCreat: 0x0040,
      oExcl: 0x0080,
      oNonblock: 0x0800,
      oDirectory: 0x10000,
      oNofollow: 0x20000,
      oCloexec: 0x80000,
      eloop: 40,
    );
  }

  final int oRdonly;
  final int oWronly;
  final int oCreat;
  final int oExcl;
  final int oNonblock;
  final int oDirectory;
  final int oNofollow;
  final int oCloexec;
  final int eloop;
}

/// Minimal zero-dependency Win32 handle-bound file operations using
/// `CreateFileW` (`CREATE_NEW` / `OPEN_EXISTING` +
/// `FILE_FLAG_OPEN_REPARSE_POINT`) so exclusive temp creation and opening happen
/// in a single atomic syscall without a separate truncating open.
final class WindowsHandleFileOps {
  WindowsHandleFileOps._(DynamicLibrary kernel32)
    : _getProcessHeap = kernel32
          .lookupFunction<IntPtr Function(), int Function()>('GetProcessHeap'),
      _heapAlloc = kernel32
          .lookupFunction<
            Pointer<Void> Function(IntPtr, Uint32, IntPtr),
            Pointer<Void> Function(int, int, int)
          >('HeapAlloc'),
      _heapFree = kernel32
          .lookupFunction<
            Int32 Function(IntPtr, Uint32, Pointer<Void>),
            int Function(int, int, Pointer<Void>)
          >('HeapFree'),
      _getLastError = kernel32
          .lookupFunction<Uint32 Function(), int Function()>('GetLastError'),
      _createFileW = kernel32
          .lookupFunction<
            IntPtr Function(
              Pointer<Uint16>,
              Uint32,
              Uint32,
              Pointer<Void>,
              Uint32,
              Uint32,
              IntPtr,
            ),
            int Function(
              Pointer<Uint16>,
              int,
              int,
              Pointer<Void>,
              int,
              int,
              int,
            )
          >('CreateFileW'),
      _getFileType = kernel32
          .lookupFunction<Uint32 Function(IntPtr), int Function(int)>(
            'GetFileType',
          ),
      _getFileSizeEx = kernel32
          .lookupFunction<
            Int32 Function(IntPtr, Pointer<Int64>),
            int Function(int, Pointer<Int64>)
          >('GetFileSizeEx'),
      _getFileAttributesW = kernel32
          .lookupFunction<
            Uint32 Function(Pointer<Uint16>),
            int Function(Pointer<Uint16>)
          >('GetFileAttributesW'),
      _readFile = kernel32
          .lookupFunction<
            Int32 Function(
              IntPtr,
              Pointer<Uint8>,
              Uint32,
              Pointer<Uint32>,
              Pointer<Void>,
            ),
            int Function(
              int,
              Pointer<Uint8>,
              int,
              Pointer<Uint32>,
              Pointer<Void>,
            )
          >('ReadFile'),
      _writeFile = kernel32
          .lookupFunction<
            Int32 Function(
              IntPtr,
              Pointer<Uint8>,
              Uint32,
              Pointer<Uint32>,
              Pointer<Void>,
            ),
            int Function(
              int,
              Pointer<Uint8>,
              int,
              Pointer<Uint32>,
              Pointer<Void>,
            )
          >('WriteFile'),
      _flushFileBuffers = kernel32
          .lookupFunction<Int32 Function(IntPtr), int Function(int)>(
            'FlushFileBuffers',
          ),
      _closeHandle = kernel32
          .lookupFunction<Int32 Function(IntPtr), int Function(int)>(
            'CloseHandle',
          ),
      _moveFileExW = kernel32
          .lookupFunction<
            Int32 Function(Pointer<Uint16>, Pointer<Uint16>, Uint32),
            int Function(Pointer<Uint16>, Pointer<Uint16>, int)
          >('MoveFileExW'),
      _deleteFileW = kernel32
          .lookupFunction<
            Int32 Function(Pointer<Uint16>),
            int Function(Pointer<Uint16>)
          >('DeleteFileW');

  static WindowsHandleFileOps? _instance;

  static WindowsHandleFileOps get instance =>
      _instance ??= WindowsHandleFileOps._(DynamicLibrary.open('kernel32.dll'));

  static final Random _secureRandom = Random.secure();

  static const int _invalidHandleValue = -1;
  static const int _invalidFileAttributes = 0xffffffff;
  static const int _genericRead = 0x80000000;
  static const int _genericWrite = 0x40000000;
  static const int _fileShareRead = 0x00000001;
  static const int _createNew = 1;
  static const int _openExisting = 3;
  static const int _fileAttributeDirectory = 0x00000010;
  static const int _fileAttributeNormal = 0x00000080;
  static const int _fileAttributeReparsePoint = 0x00000400;
  static const int _fileFlagOpenReparsePoint = 0x00200000;
  static const int _fileTypeDisk = 1;
  static const int _moveFileReplaceExisting = 0x00000001;
  static const int _moveFileWriteThrough = 0x00000008;
  static const int _errorFileNotFound = 2;
  static const int _errorPathNotFound = 3;
  static const int _errorAccessDenied = 5;
  static const int _errorWriteProtect = 19;
  static const int _errorFileExists = 80;
  static const int _errorAlreadyExists = 183;

  final int Function() _getProcessHeap;
  final Pointer<Void> Function(int, int, int) _heapAlloc;
  final int Function(int, int, Pointer<Void>) _heapFree;
  final int Function() _getLastError;
  final int Function(Pointer<Uint16>, int, int, Pointer<Void>, int, int, int)
  _createFileW;
  final int Function(int) _getFileType;
  final int Function(int, Pointer<Int64>) _getFileSizeEx;
  final int Function(Pointer<Uint16>) _getFileAttributesW;
  final int Function(int, Pointer<Uint8>, int, Pointer<Uint32>, Pointer<Void>)
  _readFile;
  final int Function(int, Pointer<Uint8>, int, Pointer<Uint32>, Pointer<Void>)
  _writeFile;
  final int Function(int) _flushFileBuffers;
  final int Function(int) _closeHandle;
  final int Function(Pointer<Uint16>, Pointer<Uint16>, int) _moveFileExW;
  final int Function(Pointer<Uint16>) _deleteFileW;

  Uint8List? readFile({
    required String targetPath,
    required int maxPayloadBytes,
  }) {
    final attrs = _withUtf16(targetPath, _getFileAttributesW);
    if (attrs == _invalidFileAttributes) {
      final err = _getLastError();
      if (err == _errorFileNotFound || err == _errorPathNotFound) {
        return null;
      }
      throw _mapWin32Error(err, operation: 'read');
    }
    if ((attrs & _fileAttributeReparsePoint) != 0) {
      throw const StorageIoError(
        'Refusing to read symbolic link at storage target.',
        operation: 'read',
      );
    }
    if ((attrs & _fileAttributeDirectory) != 0) {
      throw const StorageIoError(
        'Storage target is not a regular file.',
        operation: 'read',
      );
    }

    final handle = _withUtf16(
      targetPath,
      (Pointer<Uint16> ptr) => _createFileW(
        ptr,
        _genericRead,
        _fileShareRead,
        nullptr,
        _openExisting,
        _fileFlagOpenReparsePoint,
        0,
      ),
    );
    if (handle == _invalidHandleValue) {
      final err = _getLastError();
      if (err == _errorFileNotFound || err == _errorPathNotFound) {
        return null;
      }
      throw _mapWin32Error(err, operation: 'read');
    }

    try {
      if (_getFileType(handle) != _fileTypeDisk) {
        throw const StorageIoError(
          'Storage target is not a regular file.',
          operation: 'read',
        );
      }

      final sizePtr = _alloc(8).cast<Int64>();
      try {
        if (_getFileSizeEx(handle, sizePtr) == 0) {
          throw _mapWin32Error(_getLastError(), operation: 'read');
        }
        if (sizePtr.value > maxPayloadBytes) {
          throw const StorageCorruptionError(
            'Persisted store exceeds maximum allowed payload size.',
          );
        }
      } finally {
        _free(sizePtr.cast<Void>());
      }

      const chunkSize = 64 * 1024;
      final buf = _alloc(chunkSize).cast<Uint8>();
      final readCountPtr = _alloc(4).cast<Uint32>();
      try {
        final builder = BytesBuilder(copy: false);
        var totalBytes = 0;
        while (true) {
          final remainingBudget = (maxPayloadBytes + 1) - totalBytes;
          final toRead = remainingBudget < chunkSize
              ? remainingBudget
              : chunkSize;
          if (_readFile(handle, buf, toRead, readCountPtr, nullptr) == 0) {
            throw _mapWin32Error(_getLastError(), operation: 'read');
          }
          final count = readCountPtr.value;
          if (count == 0) {
            break;
          }
          totalBytes += count;
          if (totalBytes > maxPayloadBytes) {
            throw const StorageCorruptionError(
              'Persisted store exceeds maximum allowed payload size.',
            );
          }
          builder.add(Uint8List.fromList(buf.asTypedList(count)));
        }
        return builder.takeBytes();
      } finally {
        _free(buf.cast<Void>());
        _free(readCountPtr.cast<Void>());
      }
    } finally {
      _closeHandle(handle);
    }
  }

  Future<void> writeFile({
    required String canonicalDir,
    required String fileName,
    required Uint8List bytes,
    NativeFileReplacer? replaceFile,
  }) async {
    final targetPath = _joinWin(canonicalDir, fileName);
    _assertTargetRegularOrAbsent(targetPath);

    String? tempPath;
    var committed = false;

    try {
      final created = _createExclusiveTempHandle(canonicalDir, fileName);
      tempPath = created.path;
      try {
        _writeAllAndFlush(created.handle, bytes);
      } finally {
        _closeHandle(created.handle);
      }

      _assertTargetRegularOrAbsent(targetPath);

      if (replaceFile != null) {
        await replaceFile(File(tempPath), targetPath);
      } else {
        final ok = _withUtf16(
          tempPath,
          (Pointer<Uint16> src) => _withUtf16(
            targetPath,
            (Pointer<Uint16> dst) => _moveFileExW(
              src,
              dst,
              _moveFileReplaceExisting | _moveFileWriteThrough,
            ),
          ),
        );
        if (ok == 0) {
          throw _mapWin32Error(_getLastError(), operation: 'write');
        }
      }
      committed = true;
    } finally {
      if (!committed && tempPath != null) {
        _withUtf16(tempPath, _deleteFileW);
      }
    }
  }

  void _assertTargetRegularOrAbsent(String targetPath) {
    final attrs = _withUtf16(targetPath, _getFileAttributesW);
    if (attrs == _invalidFileAttributes) {
      final err = _getLastError();
      if (err == _errorFileNotFound || err == _errorPathNotFound) {
        return;
      }
      throw _mapWin32Error(err, operation: 'write');
    }
    if ((attrs & _fileAttributeReparsePoint) != 0) {
      throw const StorageIoError(
        'Refusing to overwrite symbolic link at storage target.',
        operation: 'write',
      );
    }
    if ((attrs & _fileAttributeDirectory) != 0) {
      throw const StorageIoError(
        'Storage target is not a regular file.',
        operation: 'write',
      );
    }
  }

  _CreatedWinHandle _createExclusiveTempHandle(
    String canonicalDir,
    String fileName,
  ) {
    const maxAttempts = 4;
    for (var attempt = 0; attempt < maxAttempts; attempt++) {
      final token = _randomHexToken(16);
      final candidatePath = _joinWin(canonicalDir, '.$fileName.$token.tmp');
      final handle = _withUtf16(
        candidatePath,
        (Pointer<Uint16> ptr) => _createFileW(
          ptr,
          _genericWrite,
          0,
          nullptr,
          _createNew,
          _fileAttributeNormal | _fileFlagOpenReparsePoint,
          0,
        ),
      );
      if (handle != _invalidHandleValue) {
        return _CreatedWinHandle(path: candidatePath, handle: handle);
      }
      final err = _getLastError();
      if (attempt + 1 < maxAttempts &&
          (err == _errorFileExists || err == _errorAlreadyExists)) {
        continue;
      }
      throw _mapWin32Error(err, operation: 'write');
    }
    throw const StorageIoError(
      'Unable to allocate exclusive temporary storage file.',
      operation: 'write',
    );
  }

  void _writeAllAndFlush(int handle, Uint8List bytes) {
    if (bytes.isNotEmpty) {
      final buf = _alloc(bytes.length).cast<Uint8>();
      final writtenPtr = _alloc(4).cast<Uint32>();
      try {
        buf.asTypedList(bytes.length).setAll(0, bytes);
        var offset = 0;
        while (offset < bytes.length) {
          if (_writeFile(
                handle,
                buf + offset,
                bytes.length - offset,
                writtenPtr,
                nullptr,
              ) ==
              0) {
            throw _mapWin32Error(_getLastError(), operation: 'write');
          }
          final written = writtenPtr.value;
          if (written == 0) {
            throw const StorageIoError(
              'Short write while writing temporary storage file.',
              operation: 'write',
            );
          }
          offset += written;
        }
      } finally {
        _free(buf.cast<Void>());
        _free(writtenPtr.cast<Void>());
      }
    }
    if (_flushFileBuffers(handle) == 0) {
      throw _mapWin32Error(_getLastError(), operation: 'write');
    }
  }

  Pointer<Void> _alloc(int byteCount) {
    final ptr = _heapAlloc(_getProcessHeap(), 0, byteCount);
    if (ptr == nullptr) {
      throw const StorageIoError('Native heap allocation failed.');
    }
    return ptr;
  }

  void _free(Pointer<Void> ptr) {
    _heapFree(_getProcessHeap(), 0, ptr);
  }

  T _withUtf16<T>(String value, T Function(Pointer<Uint16>) fn) {
    final units = value.codeUnits;
    final ptr = _alloc((units.length + 1) * 2).cast<Uint16>();
    try {
      final list = ptr.asTypedList(units.length + 1);
      list.setAll(0, units);
      list[units.length] = 0;
      return fn(ptr);
    } finally {
      _free(ptr.cast<Void>());
    }
  }

  StorageError _mapWin32Error(int err, {required String operation}) {
    final cause = FileSystemException(
      'Win32 storage $operation failed.',
      '',
      OSError('Win32 error', err),
    );
    if (err == _errorAccessDenied || err == _errorWriteProtect) {
      return StoragePermissionError(
        'Permission denied during storage $operation.',
        operation: operation,
        cause: cause,
      );
    }
    return StorageIoError(
      'Filesystem I/O error during storage $operation.',
      operation: operation,
      cause: cause,
    );
  }

  static String _joinWin(String dir, String child) =>
      (dir.endsWith(r'\') || dir.endsWith('/')) ? '$dir$child' : '$dir\\$child';

  static String _randomHexToken(int byteCount) {
    final buffer = StringBuffer();
    for (var i = 0; i < byteCount; i++) {
      buffer.write(
        _secureRandom.nextInt(256).toRadixString(16).padLeft(2, '0'),
      );
    }
    return buffer.toString();
  }
}

final class _CreatedWinHandle {
  const _CreatedWinHandle({required this.path, required this.handle});

  final String path;
  final int handle;
}
