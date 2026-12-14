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

        for (final windows in [false, true]) {
          for (final code in [1, 5, 13, 19, 30]) {
            final error = FileSystemException(
              'Write failed',
              dir.path,
              OSError('OS error', code),
            );
            final permission = windows
                ? [5, 19].contains(code)
                : [1, 13, 30].contains(code);
            // Exercise replacement on the real host, without opening native files using foreign path semantics.
            final backend = FileStorageBackend(
              isWindows: windows,
              directoryResolver: () async {
                if (windows != Platform.isWindows) throw error;
                return dir;
              },
              replaceFile: (_, _) async => throw error,
            );
            await expectLater(
              backend.writeRaw(Uint8List.fromList(<int>[123, 125])),
              throwsA(
                permission
                    ? isA<StoragePermissionError>().having(
                        (e) => e.cause,
                        'cause',
                        same(error),
                      )
                    : isA<StorageIoError>().having(
                        (e) => e.cause,
                        'cause',
                        same(error),
                      ),
              ),
              reason: 'isWindows=$windows, OS code $code',
            );
          }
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

    test('failed directory lookup propagates StoragePermissionError across POSIX and Windows without initializing fresh store', () async {
      final cases = <({bool isWindows, int osCode, String label})>[
        (isWindows: false, osCode: 13, label: 'POSIX EACCES'),
        (isWindows: true, osCode: 5, label: 'Windows ERROR_ACCESS_DENIED'),
      ];

      for (final testCase in cases) {
        final backend = FileStorageBackend(
          isWindows: testCase.isWindows,
          directoryResolver: () async {
            throw FileSystemException(
              'Permission denied',
              '/restricted/erwin',
              OSError('Denied', testCase.osCode),
            );
          },
        );

        await expectLater(
          backend.readRaw(),
          throwsA(isA<StoragePermissionError>()),
          reason:
              '${testCase.label} must throw StoragePermissionError, not return null',
        );

        final store = LocalStore(backend: backend);
        await expectLater(
          store.open(),
          throwsA(isA<StoragePermissionError>()),
          reason:
              '${testCase.label} must fail LocalStore.open without fresh init',
        );
        expect(store.isOpen, isFalse);
      }
    });

    test('verifies Darwin (macOS/iOS) and Android system-root alias rules while rejecting user symlinks', () async {
      Future<Uint8List?> runAliasCheck({
        required String dirPath,
        required bool isDarwin,
        required bool isAndroid,
        required Map<String, FileSystemEntityType> types,
        required Map<String, String> linkTargets,
      }) {
        final backend = FileStorageBackend(
          directory: Directory(dirPath),
          isWindows: false,
          isDarwin: isDarwin,
          isAndroid: isAndroid,
          entityTypeResolver: (String path, {required bool followLinks}) async {
            return types[path] ?? FileSystemEntityType.notFound;
          },
          linkTargetResolver: (String path) async {
            final resolved = linkTargets[path];
            if (resolved != null) {
              return resolved;
            }
            throw FileSystemException(
              'No such file or directory',
              path,
              const OSError('ENOENT', 2),
            );
          },
        );
        return backend.readRaw();
      }

      // Darwin (macOS/iOS): /var -> /private/var, /tmp -> /private/tmp, /etc -> /private/etc allowed.
      for (final rootAlias in <String>['/var', '/tmp', '/etc']) {
        final result = await runAliasCheck(
          dirPath: '$rootAlias/mobile/Containers/app',
          isDarwin: true,
          isAndroid: false,
          types: <String, FileSystemEntityType>{
            rootAlias: FileSystemEntityType.link,
            '$rootAlias/mobile': FileSystemEntityType.directory,
            '$rootAlias/mobile/Containers': FileSystemEntityType.directory,
          },
          linkTargets: <String, String>{rootAlias: '/private$rootAlias'},
        );
        expect(result, isNull);
      }

      // Darwin: /var resolving to an unexpected target is rejected.
      await expectLater(
        runAliasCheck(
          dirPath: '/var/mobile/app',
          isDarwin: true,
          isAndroid: false,
          types: <String, FileSystemEntityType>{
            '/var': FileSystemEntityType.link,
          },
          linkTargets: <String, String>{'/var': '/attacker/var'},
        ),
        throwsA(isA<StorageIoError>()),
      );

      // Darwin: user-controlled symlinked child under /var/mobile is rejected.
      await expectLater(
        runAliasCheck(
          dirPath: '/var/mobile/user_link/app',
          isDarwin: true,
          isAndroid: false,
          types: <String, FileSystemEntityType>{
            '/var': FileSystemEntityType.link,
            '/var/mobile': FileSystemEntityType.directory,
            '/var/mobile/user_link': FileSystemEntityType.link,
          },
          linkTargets: <String, String>{
            '/var': '/private/var',
            '/var/mobile/user_link': '/outside',
          },
        ),
        throwsA(isA<StorageIoError>()),
      );

      // Android: /data/data -> /data/user/0 and /data/data -> /data/data allowed.
      for (final target in <String>['/data/user/0', '/data/data']) {
        final result = await runAliasCheck(
          dirPath: '/data/data/com.erwin.app/files',
          isDarwin: false,
          isAndroid: true,
          types: <String, FileSystemEntityType>{
            '/data': FileSystemEntityType.directory,
            '/data/data': FileSystemEntityType.link,
            '/data/data/com.erwin.app': FileSystemEntityType.directory,
          },
          linkTargets: <String, String>{'/data/data': target},
        );
        expect(result, isNull);
      }

      // Android default path shape: /data/user/0/<pkg>/files with /data/user/0 -> /data/data allowed.
      for (final target in <String>['/data/data', '/data/user/0']) {
        final result = await runAliasCheck(
          dirPath: '/data/user/0/com.erwin.app/files',
          isDarwin: false,
          isAndroid: true,
          types: <String, FileSystemEntityType>{
            '/data': FileSystemEntityType.directory,
            '/data/user': FileSystemEntityType.directory,
            '/data/user/0': FileSystemEntityType.link,
            '/data/user/0/com.erwin.app': FileSystemEntityType.directory,
          },
          linkTargets: <String, String>{'/data/user/0': target},
        );
        expect(result, isNull);
      }

      // Android: /data/user/0 resolving to an unexpected target is rejected.
      await expectLater(
        runAliasCheck(
          dirPath: '/data/user/0/com.erwin.app/files',
          isDarwin: false,
          isAndroid: true,
          types: <String, FileSystemEntityType>{
            '/data': FileSystemEntityType.directory,
            '/data/user': FileSystemEntityType.directory,
            '/data/user/0': FileSystemEntityType.link,
          },
          linkTargets: <String, String>{'/data/user/0': '/data/user/10'},
        ),
        throwsA(isA<StorageIoError>()),
      );

      // Android: user symlink under /data/user/0/<pkg>/ is rejected.
      await expectLater(
        runAliasCheck(
          dirPath: '/data/user/0/com.erwin.app/evil_link',
          isDarwin: false,
          isAndroid: true,
          types: <String, FileSystemEntityType>{
            '/data': FileSystemEntityType.directory,
            '/data/user': FileSystemEntityType.directory,
            '/data/user/0': FileSystemEntityType.link,
            '/data/user/0/com.erwin.app': FileSystemEntityType.directory,
            '/data/user/0/com.erwin.app/evil_link': FileSystemEntityType.link,
          },
          linkTargets: <String, String>{
            '/data/user/0': '/data/data',
            '/data/user/0/com.erwin.app/evil_link': '/sdcard/evil',
          },
        ),
        throwsA(isA<StorageIoError>()),
      );

      // Non-Android: /data/user/0 -> /data/data is rejected.
      await expectLater(
        runAliasCheck(
          dirPath: '/data/user/0/com.erwin.app/files',
          isDarwin: false,
          isAndroid: false,
          types: <String, FileSystemEntityType>{
            '/data': FileSystemEntityType.directory,
            '/data/user': FileSystemEntityType.directory,
            '/data/user/0': FileSystemEntityType.link,
          },
          linkTargets: <String, String>{'/data/user/0': '/data/data'},
        ),
        throwsA(isA<StorageIoError>()),
      );

      // Android: /data/data -> /evil and user symlink under /data/data are rejected.
      await expectLater(
        runAliasCheck(
          dirPath: '/data/data/com.erwin.app/files',
          isDarwin: false,
          isAndroid: true,
          types: <String, FileSystemEntityType>{
            '/data': FileSystemEntityType.directory,
            '/data/data': FileSystemEntityType.link,
          },
          linkTargets: <String, String>{'/data/data': '/mnt/evil'},
        ),
        throwsA(isA<StorageIoError>()),
      );
      await expectLater(
        runAliasCheck(
          dirPath: '/data/data/com.erwin.app/evil_link',
          isDarwin: false,
          isAndroid: true,
          types: <String, FileSystemEntityType>{
            '/data': FileSystemEntityType.directory,
            '/data/data': FileSystemEntityType.link,
            '/data/data/com.erwin.app': FileSystemEntityType.directory,
            '/data/data/com.erwin.app/evil_link': FileSystemEntityType.link,
          },
          linkTargets: <String, String>{
            '/data/data': '/data/user/0',
            '/data/data/com.erwin.app/evil_link': '/sdcard/evil',
          },
        ),
        throwsA(isA<StorageIoError>()),
      );

      // Non-Darwin/non-Android (Linux): neither /var nor /data/data symlinks are exempted.
      await expectLater(
        runAliasCheck(
          dirPath: '/var/app',
          isDarwin: false,
          isAndroid: false,
          types: <String, FileSystemEntityType>{
            '/var': FileSystemEntityType.link,
          },
          linkTargets: <String, String>{'/var': '/private/var'},
        ),
        throwsA(isA<StorageIoError>()),
      );
      await expectLater(
        runAliasCheck(
          dirPath: '/data/data/com.erwin.app',
          isDarwin: false,
          isAndroid: false,
          types: <String, FileSystemEntityType>{
            '/data': FileSystemEntityType.directory,
            '/data/data': FileSystemEntityType.link,
          },
          linkTargets: <String, String>{'/data/data': '/data/user/0'},
        ),
        throwsA(isA<StorageIoError>()),
      );
    });

    test('rejects dot and parent-traversal directory segments before creating directories', () async {
      final root = await createTempDir();
      final traversalPaths = <String>[
        '${root.path}${Platform.pathSeparator}missing${Platform.pathSeparator}..${Platform.pathSeparator}escaped',
        '${root.path}${Platform.pathSeparator}.${Platform.pathSeparator}sub',
      ];

      for (final badPath in traversalPaths) {
        final backend = FileStorageBackend(directory: Directory(badPath));
        await expectLater(backend.readRaw(), throwsA(isA<StorageIoError>()));
        await expectLater(
          backend.writeRaw(Uint8List.fromList(<int>[123, 125])),
          throwsA(isA<StorageIoError>()),
        );
      }

      expect(await root.list().toList(), isEmpty);
    });

    test('enforces maxPayloadBytes on disk reads without modifying file and rejects oversized writes', () async {
      final dir = await createTempDir();

      expect(
        () => FileStorageBackend(directory: dir, maxPayloadBytes: 0),
        throwsArgumentError,
      );
      expect(
        () => FileStorageBackend(directory: dir, maxPayloadBytes: -1),
        throwsArgumentError,
      );

      final backend = FileStorageBackend(directory: dir, maxPayloadBytes: 64);

      // Oversized write fails before creating or mutating any file.
      await expectLater(
        backend.writeRaw(Uint8List(65)),
        throwsA(isA<StorageIoError>()),
      );
      final file = File(
        '${dir.path}${Platform.pathSeparator}${FileStorageBackend.defaultFileName}',
      );
      expect(await file.exists(), isFalse);

      // Oversized real file on disk fails with StorageCorruptionError and remains untouched.
      final oversizedBytes = Uint8List.fromList(List<int>.filled(128, 0x41));
      await file.writeAsBytes(oversizedBytes);

      await expectLater(
        backend.readRaw(),
        throwsA(isA<StorageCorruptionError>()),
      );
      final store = LocalStore(backend: backend);
      await expectLater(store.open(), throwsA(isA<StorageCorruptionError>()));
      expect(await file.readAsBytes(), equals(oversizedBytes));
    });

    test('rejects storage target that appears concurrently during notFound validation', () async {
      final dir = await createTempDir();
      final canonicalDir = await dir.resolveSymbolicLinks();
      final targetPath =
          '$canonicalDir${Platform.pathSeparator}${FileStorageBackend.defaultFileName}';

      final backend = FileStorageBackend(
        directory: dir,
        entityTypeResolver: (String path, {required bool followLinks}) async {
          if (path == targetPath) {
            return FileSystemEntityType.notFound;
          }
          return FileSystemEntity.type(path, followLinks: followLinks);
        },
        linkTargetResolver: (String path) async {
          if (path == targetPath) {
            // Simulate a file/link appearing concurrently after notFound.
            return targetPath;
          }
          return Directory(path).resolveSymbolicLinks();
        },
      );

      await expectLater(
        backend.writeRaw(Uint8List.fromList(<int>[123, 125])),
        throwsA(isA<StorageIoError>()),
      );
    });
  });
}
