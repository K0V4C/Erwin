import 'dart:io';
import 'dart:typed_data';

import 'package:erwin/core/storage/backends/file_storage_backend.dart';
import 'package:erwin/core/storage/storage.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  Future<Directory> createTempDir() async {
    final dir = await Directory.systemTemp.createTemp('erwin_storage_test_');
    addTearDown(() async {
      if (await dir.exists()) {
        await dir.delete(recursive: true);
      }
    });
    return dir;
  }

  group('FileStorageBackend', () {
    test('creates parent directories, persists atomically, and reloads across LocalStore instances', () async {
      final root = await createTempDir();
      final nestedDir = Directory(
        '${root.path}${Platform.pathSeparator}nested${Platform.pathSeparator}data',
      );

      final backend1 = FileStorageBackend(directory: nestedDir);
      final store1 = LocalStore(backend: backend1);
      await store1.open();
      await store1.put('accounts', 'checking', <String, Object?>{
        'name': 'Текући рачун',
        'minorUnits': 250000,
      });
      await store1.close();

      final backend2 = FileStorageBackend(directory: nestedDir);
      final store2 = LocalStore(backend: backend2);
      await store2.open();
      expect(store2.schemaVersion, 1);
      expect(await store2.get('accounts', 'checking'), <String, Object?>{
        'name': 'Текући рачун',
        'minorUnits': 250000,
      });
      await store2.close();
    });

    test('atomic rollback on injected replaceFile failure preserves live file, '
        'cleans up temp file, and rolls back in-memory store', () async {
      final dir = await createTempDir();
      var shouldFailReplace = false;

      final backend = FileStorageBackend(
        directory: dir,
        replaceFile: (File tempFile, String targetPath) async {
          if (shouldFailReplace) {
            throw FileSystemException(
              'No space left on device',
              targetPath,
              const OSError('ENOSPC', 28),
            );
          }
          await tempFile.rename(targetPath);
        },
      );

      final store = LocalStore(backend: backend);
      await store.open();
      await store.put('accounts', 'main', <String, Object?>{'balance': 1000});

      final liveFile = File(
        '${dir.path}${Platform.pathSeparator}${FileStorageBackend.defaultFileName}',
      );
      final liveBytesBefore = await liveFile.readAsBytes();

      shouldFailReplace = true;
      await expectLater(
        store.transaction<void>((StorageTransaction tx) {
          tx.put('accounts', 'main', <String, Object?>{'balance': 999999});
        }),
        throwsA(isA<StorageIoError>()),
      );

      // Live file bytes untouched, zero leftover .tmp files, memory rolled back.
      expect(await liveFile.readAsBytes(), equals(liveBytesBefore));
      final entries = await dir.list().toList();
      final tmpFiles = entries.where(
        (FileSystemEntity e) => e.path.endsWith('.tmp'),
      );
      expect(tmpFiles, isEmpty);
      expect((await store.get('accounts', 'main'))!['balance'], 1000);
    });

    test(
      'maps OS-specific permission errno codes accurately on POSIX and Windows',
      () async {
        final dir = await createTempDir();

        // POSIX: EPERM (1), EACCES (13), EROFS (30) -> StoragePermissionError.
        for (final osCode in <int>[1, 13, 30]) {
          final backend = FileStorageBackend(
            directory: dir,
            isWindows: false,
            replaceFile: (File tempFile, String targetPath) async {
              throw FileSystemException(
                'Permission denied',
                targetPath,
                OSError('Denied', osCode),
              );
            },
          );
          await expectLater(
            backend.writeRaw(Uint8List.fromList(<int>[123, 125])),
            throwsA(isA<StoragePermissionError>()),
            reason: 'POSIX code $osCode should map to StoragePermissionError',
          );
        }

        // POSIX: EIO (5), ENODEV (19) -> StorageIoError (not permission).
        for (final osCode in <int>[5, 19]) {
          final backend = FileStorageBackend(
            directory: dir,
            isWindows: false,
            replaceFile: (File tempFile, String targetPath) async {
              throw FileSystemException(
                'I/O error',
                targetPath,
                OSError('I/O', osCode),
              );
            },
          );
          await expectLater(
            backend.writeRaw(Uint8List.fromList(<int>[123, 125])),
            throwsA(isA<StorageIoError>()),
            reason: 'POSIX code $osCode should map to StorageIoError',
          );
        }

        // Windows: ERROR_ACCESS_DENIED (5), ERROR_WRITE_PROTECT (19) -> StoragePermissionError.
        for (final osCode in <int>[5, 19]) {
          final backend = FileStorageBackend(
            directory: dir,
            isWindows: true,
            replaceFile: (File tempFile, String targetPath) async {
              throw FileSystemException(
                'Access denied',
                targetPath,
                OSError('Denied', osCode),
              );
            },
          );
          await expectLater(
            backend.writeRaw(Uint8List.fromList(<int>[123, 125])),
            throwsA(isA<StoragePermissionError>()),
            reason: 'Windows code $osCode should map to StoragePermissionError',
          );
        }

        // Windows: ERROR_INVALID_FUNCTION (1), ERROR_INVALID_DATA (13),
        // ERROR_READ_FAULT (30) -> StorageIoError (not permission).
        for (final osCode in <int>[1, 13, 30]) {
          final backend = FileStorageBackend(
            directory: dir,
            isWindows: true,
            replaceFile: (File tempFile, String targetPath) async {
              throw FileSystemException(
                'Read fault',
                targetPath,
                OSError('Fault', osCode),
              );
            },
          );
          await expectLater(
            backend.writeRaw(Uint8List.fromList(<int>[123, 125])),
            throwsA(isA<StorageIoError>()),
            reason: 'Windows code $osCode should map to StorageIoError',
          );
        }
      },
    );

    test('existing 0-byte or corrupted file raises StorageCorruptionError without wiping', () async {
      final dir = await createTempDir();
      final file = File(
        '${dir.path}${Platform.pathSeparator}${FileStorageBackend.defaultFileName}',
      );
      await file.writeAsBytes(Uint8List(0));

      final store = LocalStore(backend: FileStorageBackend(directory: dir));
      await expectLater(store.open(), throwsA(isA<StorageCorruptionError>()));
      expect(await file.exists(), isTrue);
      expect(await file.length(), 0);
    });

    test('rejects path traversal, separators, colons, control chars, and Windows reserved filenames', () async {
      final dir = await createTempDir();
      const invalidNames = <String>[
        '',
        '.',
        '..',
        '../escape.json',
        'sub/store.json',
        r'sub\store.json',
        'C:store.json',
        'store.json:ads',
        'store\x00.json',
        'CON',
        'nul.json',
        'COM1.txt',
        'trailing.',
        ' leading.json',
      ];

      for (final badName in invalidNames) {
        expect(
          () => FileStorageBackend(directory: dir, fileName: badName),
          throwsArgumentError,
          reason: 'Expected "$badName" to be rejected',
        );
      }
    });

    test('rejects symlink storage target on read and write', () async {
      final dir = await createTempDir();
      final outsideFile = File(
        '${dir.path}${Platform.pathSeparator}other.json',
      );
      await outsideFile.writeAsString('{}');

      final linkPath =
          '${dir.path}${Platform.pathSeparator}${FileStorageBackend.defaultFileName}';
      try {
        await Link(linkPath).create(outsideFile.path);
      } on FileSystemException {
        if (Platform.isWindows) {
          markTestSkipped(
            'Symlink creation requires elevated privileges on Windows.',
          );
          return;
        }
        rethrow;
      }

      final backend = FileStorageBackend(directory: dir);
      await expectLater(backend.readRaw(), throwsA(isA<StorageIoError>()));
      await expectLater(
        backend.writeRaw(Uint8List.fromList(<int>[123, 125])),
        throwsA(isA<StorageIoError>()),
      );
      expect(await outsideFile.readAsString(), '{}');
    });

    test('rejects redirected symlinked parent directory on read and write', () async {
      final root = await createTempDir();
      final outsideDir = Directory(
        '${root.path}${Platform.pathSeparator}outside',
      );
      await outsideDir.create();
      final outsideFile = File(
        '${outsideDir.path}${Platform.pathSeparator}${FileStorageBackend.defaultFileName}',
      );
      await outsideFile.writeAsString('{"outside":true}');

      final symlinkDirPath =
          '${root.path}${Platform.pathSeparator}redirected_parent';
      try {
        await Link(symlinkDirPath).create(outsideDir.path);
      } on FileSystemException {
        if (Platform.isWindows) {
          markTestSkipped(
            'Directory symlink creation requires elevated privileges on Windows.',
          );
          return;
        }
        rethrow;
      }

      final backend = FileStorageBackend(directory: Directory(symlinkDirPath));
      await expectLater(backend.readRaw(), throwsA(isA<StorageIoError>()));
      await expectLater(
        backend.writeRaw(Uint8List.fromList(<int>[123, 125])),
        throwsA(isA<StorageIoError>()),
      );
      expect(await outsideFile.readAsString(), '{"outside":true}');
    });

    test('rejects non-regular directory at storage target path on read and write', () async {
      final dir = await createTempDir();
      final targetDir = Directory(
        '${dir.path}${Platform.pathSeparator}${FileStorageBackend.defaultFileName}',
      );
      await targetDir.create();

      final backend = FileStorageBackend(directory: dir);
      await expectLater(backend.readRaw(), throwsA(isA<StorageIoError>()));
      await expectLater(
        backend.writeRaw(Uint8List.fromList(<int>[123, 125])),
        throwsA(isA<StorageIoError>()),
      );
      expect(await targetDir.exists(), isTrue);
    });

    test('failed directory lookup propagates StoragePermissionError instead of returning null or initializing fresh store', () async {
      if (Platform.isWindows) {
        markTestSkipped('POSIX chmod 000 permission test is POSIX-only.');
        return;
      }
      // Skip if running as root where chmod 000 does not deny access.
      final uidResult = await Process.run('id', <String>['-u']);
      if (uidResult.stdout.toString().trim() == '0') {
        markTestSkipped('Running as root bypasses chmod 000 checks.');
        return;
      }

      final root = await createTempDir();
      final lockedDir = Directory(
        '${root.path}${Platform.pathSeparator}locked',
      );
      await lockedDir.create();
      addTearDown(() async {
        await Process.run('chmod', <String>['700', lockedDir.path]);
      });

      final chmodResult = await Process.run('chmod', <String>[
        '000',
        lockedDir.path,
      ]);
      expect(chmodResult.exitCode, 0);

      final backend = FileStorageBackend(directory: lockedDir);
      await expectLater(
        backend.readRaw(),
        throwsA(isA<StoragePermissionError>()),
      );

      final store = LocalStore(backend: backend);
      await expectLater(store.open(), throwsA(isA<StoragePermissionError>()));
      expect(store.isOpen, isFalse);
    });
  });
}
