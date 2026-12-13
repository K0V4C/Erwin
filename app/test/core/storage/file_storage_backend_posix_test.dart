@TestOn('posix')
library;

import 'dart:io';
import 'dart:typed_data';

import 'package:erwin/core/storage/backends/file_storage_backend.dart';
import 'package:erwin/core/storage/storage.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  Future<Directory> createTempDir() async {
    final dir = await Directory.systemTemp.createTemp(
      'erwin_storage_posix_test_',
    );
    addTearDown(() async {
      if (await dir.exists()) {
        await dir.delete(recursive: true);
      }
    });
    return dir;
  }

  group('FileStorageBackend (POSIX filesystem security)', () {
    test('rejects symlink storage target on read and write', () async {
      final dir = await createTempDir();
      final outsideFile = File('${dir.path}/other.json');
      await outsideFile.writeAsString('{}');

      final linkPath = '${dir.path}/${FileStorageBackend.defaultFileName}';
      await Link(linkPath).create(outsideFile.path);

      final backend = FileStorageBackend(directory: dir);
      await expectLater(backend.readRaw(), throwsA(isA<StorageIoError>()));
      await expectLater(
        backend.writeRaw(Uint8List.fromList(<int>[123, 125])),
        throwsA(isA<StorageIoError>()),
      );
      expect(await outsideFile.readAsString(), '{}');
    });

    test(
      'rejects redirected symlinked parent directory on read and write',
      () async {
        final root = await createTempDir();
        final outsideDir = Directory('${root.path}/outside');
        await outsideDir.create();
        final outsideFile = File(
          '${outsideDir.path}/${FileStorageBackend.defaultFileName}',
        );
        await outsideFile.writeAsString('{"outside":true}');

        final symlinkDirPath = '${root.path}/redirected_parent';
        await Link(symlinkDirPath).create(outsideDir.path);

        final backend = FileStorageBackend(
          directory: Directory(symlinkDirPath),
        );
        await expectLater(backend.readRaw(), throwsA(isA<StorageIoError>()));
        await expectLater(
          backend.writeRaw(Uint8List.fromList(<int>[123, 125])),
          throwsA(isA<StorageIoError>()),
        );
        expect(await outsideFile.readAsString(), '{"outside":true}');
      },
    );

    test('rejects missing/../symlink_to_outside/sub traversal without creating directories in outside/', () async {
      final root = await createTempDir();
      final outsideDir = Directory('${root.path}/outside');
      await outsideDir.create();

      final symlinkPath = '${root.path}/symlink_to_outside';
      await Link(symlinkPath).create(outsideDir.path);

      final bypassDir = Directory(
        '${root.path}/missing/../symlink_to_outside/sub',
      );
      final backend = FileStorageBackend(directory: bypassDir);

      await expectLater(backend.readRaw(), throwsA(isA<StorageIoError>()));
      await expectLater(
        backend.writeRaw(Uint8List.fromList(<int>[123, 125])),
        throwsA(isA<StorageIoError>()),
      );

      expect(await Directory('${root.path}/missing').exists(), isFalse);
      expect(await outsideDir.list().toList(), isEmpty);
    });

    test('chmod 000 directory lookup propagates StoragePermissionError instead of returning null or initializing fresh store', () async {
      final uidResult = await Process.run('id', <String>['-u']);
      expect(
        uidResult.stdout.toString().trim(),
        isNot('0'),
        reason: 'POSIX chmod 000 test requires a non-root runner.',
      );

      final root = await createTempDir();
      final lockedDir = Directory('${root.path}/locked');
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

    test('handle-bound renameat ignores concurrent parent-directory symlink swap and preserves external file', () async {
      final root = await createTempDir();
      final storeDir = Directory('${root.path}/store_dir');
      await storeDir.create();
      final outsideDir = Directory('${root.path}/outside_dir');
      await outsideDir.create();

      final outsideFile = File(
        '${outsideDir.path}/${FileStorageBackend.defaultFileName}',
      );
      await outsideFile.writeAsString('{"external":true}');

      final movedDirPath = '${root.path}/store_dir_moved';
      final backend = FileStorageBackend(
        directory: storeDir,
        onBeforeCommit: (_, _, _) async {
          // Simulate concurrent attacker swapping store_dir to a symlink
          // pointing at outside_dir right before commit.
          await storeDir.rename(movedDirPath);
          await Link(storeDir.path).create(outsideDir.path);
        },
      );

      await backend.writeRaw(Uint8List.fromList(<int>[123, 125]));

      // External file must remain completely untouched; commit stayed bound to
      // the original directory inode (now at movedDirPath).
      expect(await outsideFile.readAsString(), '{"external":true}');
      final committedInOriginalInode = File(
        '$movedDirPath/${FileStorageBackend.defaultFileName}',
      );
      expect(await committedInOriginalInode.readAsString(), '{}');
    });

    test('failed target containment before commit cleans up temp file and preserves external file', () async {
      final root = await createTempDir();
      final storeDir = Directory('${root.path}/store_dir');
      await storeDir.create();
      final externalFile = File('${root.path}/external_secret.json');
      await externalFile.writeAsString('{"secret":123}');

      final liveFile = File(
        '${storeDir.path}/${FileStorageBackend.defaultFileName}',
      );
      await liveFile.writeAsString('{"live":1}');

      final backend = FileStorageBackend(
        directory: storeDir,
        onBeforeCommit: (_, _, targetPath) async {
          await File(targetPath).delete();
          await Link(targetPath).create(externalFile.path);
        },
      );

      await expectLater(
        backend.writeRaw(Uint8List.fromList(<int>[123, 125])),
        throwsA(isA<StorageIoError>()),
      );

      // External file is untouched and no leftover .tmp files remain.
      expect(await externalFile.readAsString(), '{"secret":123}');
      final tmpFiles = (await storeDir.list().toList()).where(
        (FileSystemEntity e) => e.path.endsWith('.tmp'),
      );
      expect(tmpFiles, isEmpty);
    });
  });
}
