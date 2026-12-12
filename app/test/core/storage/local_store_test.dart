import 'dart:convert';
import 'dart:typed_data';

import 'package:erwin/core/storage/storage.dart';
import 'package:flutter_test/flutter_test.dart';

final class _FailingStorageBackend implements StorageBackend {
  _FailingStorageBackend(this.inner);

  final InMemoryStorageBackend inner;
  StorageError? nextReadError;
  StorageError? nextWriteError;
  int writeCount = 0;

  @override
  Future<Uint8List?> readRaw() async {
    final err = nextReadError;
    if (err != null) {
      nextReadError = null;
      throw err;
    }
    return inner.readRaw();
  }

  @override
  Future<void> writeRaw(Uint8List bytes) async {
    writeCount++;
    final err = nextWriteError;
    if (err != null) {
      nextWriteError = null;
      throw err;
    }
    await inner.writeRaw(bytes);
  }
}

void main() {
  group('LocalStore initialization & CRUD', () {
    test(
      'first open persists schemaVersion 1 and reloads across fresh instances',
      () async {
        final backend = InMemoryStorageBackend();
        final fixedNow = DateTime.utc(2026, 12, 12, 18, 0);
        final store = LocalStore(backend: backend, now: () => fixedNow);

        expect(store.isOpen, isFalse);
        expect(store.schemaVersion, isNull);

        await store.open();
        expect(store.isOpen, isTrue);
        expect(store.schemaVersion, kCurrentStorageSchemaVersion);
        expect(backend.rawBytesSnapshot, isNotNull);

        // Idempotent open does not throw or overwrite.
        await store.open();

        await store.put('accounts', 'main', <String, Object?>{
          'name': 'Račun EUR',
          'balanceMinor': 150000,
          'tags': <String>['primary'],
        });

        final reloaded = LocalStore(backend: backend);
        await reloaded.open();
        expect(reloaded.schemaVersion, 1);
        final record = await reloaded.get('accounts', 'main');
        expect(record, <String, Object?>{
          'name': 'Račun EUR',
          'balanceMinor': 150000,
          'tags': <String>['primary'],
        });

        // Defensive deep-copy isolation on returned data.
        record!['name'] = 'mutated';
        (record['tags']! as List<Object?>).add('extra');
        final freshRead = await reloaded.get('accounts', 'main');
        expect(freshRead!['name'], 'Račun EUR');
        expect(freshRead['tags'], <String>['primary']);

        expect(await reloaded.delete('accounts', 'main'), isTrue);
        expect(await reloaded.delete('accounts', 'main'), isFalse);
        expect(await reloaded.get('accounts', 'main'), isNull);
      },
    );

    test('defensive deep-copy isolates caller map mutations on put', () async {
      final store = LocalStore.inMemory();
      await store.open();

      final input = <String, Object?>{
        'nested': <String, Object?>{'amount': 42},
      };
      await store.put('settings', 'prefs', input);
      (input['nested']! as Map<String, Object?>)['amount'] = 999;

      final stored = await store.get('settings', 'prefs');
      expect((stored!['nested']! as Map<String, Object?>)['amount'], 42);
    });
  });

  group('LocalStore migrations', () {
    test('multi-step migration v1 -> v2 -> v3 runs deterministically in order '
        'and re-open at v3 is idempotent', () async {
      final backend = InMemoryStorageBackend();
      final v1Store = LocalStore(backend: backend, targetSchemaVersion: 1);
      await v1Store.open();
      await v1Store.put('transactions', 'tx_1', <String, Object?>{
        'amount': 1000,
      });
      await v1Store.close();

      final order = <String>[];
      final migrations = <StorageMigration>[
        StorageMigration(
          fromVersion: 1,
          toVersion: 2,
          migrate: (StorageTransaction tx) {
            order.add('1->2');
            final rec = tx.get('transactions', 'tx_1')!;
            rec['currency'] = 'EUR';
            tx.put('transactions', 'tx_1', rec);
          },
        ),
        StorageMigration(
          fromVersion: 2,
          toVersion: 3,
          migrate: (StorageTransaction tx) {
            order.add('2->3');
            final rec = tx.get('transactions', 'tx_1')!;
            rec['label'] = '${rec['currency']}:${rec['amount']}';
            tx.put('transactions', 'tx_1', rec);
          },
        ),
      ];

      final v3Store = LocalStore(
        backend: backend,
        targetSchemaVersion: 3,
        migrations: migrations,
      );
      await v3Store.open();

      expect(order, <String>['1->2', '2->3']);
      expect(v3Store.schemaVersion, 3);
      expect(await v3Store.get('transactions', 'tx_1'), <String, Object?>{
        'amount': 1000,
        'currency': 'EUR',
        'label': 'EUR:1000',
      });
      await v3Store.close();

      // Re-opening at v3 runs zero migrations.
      order.clear();
      final reopened = LocalStore(
        backend: backend,
        targetSchemaVersion: 3,
        migrations: migrations,
      );
      await reopened.open();
      expect(order, isEmpty);
      expect(reopened.schemaVersion, 3);
    });

    test('failed intermediate migration rolls back and leaves v1 bytes '
        'completely untouched', () async {
      final backend = InMemoryStorageBackend();
      final v1Store = LocalStore(backend: backend, targetSchemaVersion: 1);
      await v1Store.open();
      await v1Store.put('accounts', 'a1', <String, Object?>{'name': 'Cash'});
      await v1Store.close();

      final beforeBytes = backend.rawBytesSnapshot!;

      final failingStore = LocalStore(
        backend: backend,
        targetSchemaVersion: 3,
        migrations: <StorageMigration>[
          StorageMigration(
            fromVersion: 1,
            toVersion: 2,
            migrate: (StorageTransaction tx) {
              tx.put('accounts', 'a1', <String, Object?>{'name': 'Modified'});
            },
          ),
          StorageMigration(
            fromVersion: 2,
            toVersion: 3,
            migrate: (StorageTransaction tx) {
              throw StateError('boom in v2->v3');
            },
          ),
        ],
      );

      await expectLater(
        failingStore.open(),
        throwsA(
          isA<StorageMigrationError>()
              .having((StorageMigrationError e) => e.fromVersion, 'from', 2)
              .having((StorageMigrationError e) => e.toVersion, 'to', 3),
        ),
      );
      expect(failingStore.isOpen, isFalse);
      expect(backend.rawBytesSnapshot, equals(beforeBytes));

      // Original v1 store still opens cleanly.
      final verifyV1 = LocalStore(backend: backend, targetSchemaVersion: 1);
      await verifyV1.open();
      expect((await verifyV1.get('accounts', 'a1'))!['name'], 'Cash');
    });

    test('missing migration step gap throws StorageMigrationError without '
        'modifying persisted bytes', () async {
      final backend = InMemoryStorageBackend();
      final v1Store = LocalStore(backend: backend, targetSchemaVersion: 1);
      await v1Store.open();
      await v1Store.close();
      final beforeBytes = backend.rawBytesSnapshot!;

      final gapStore = LocalStore(
        backend: backend,
        targetSchemaVersion: 3,
        migrations: <StorageMigration>[
          StorageMigration(fromVersion: 1, toVersion: 2, migrate: (_) {}),
        ],
      );

      await expectLater(
        gapStore.open(),
        throwsA(
          isA<StorageMigrationError>()
              .having((StorageMigrationError e) => e.fromVersion, 'from', 2)
              .having((StorageMigrationError e) => e.toVersion, 'to', 3),
        ),
      );
      expect(gapStore.isOpen, isFalse);
      expect(backend.rawBytesSnapshot, equals(beforeBytes));
    });

    test('commit write failure during migration rolls back and throws '
        'StorageMigrationError', () async {
      final inner = InMemoryStorageBackend();
      final v1Store = LocalStore(backend: inner, targetSchemaVersion: 1);
      await v1Store.open();
      await v1Store.close();
      final beforeBytes = inner.rawBytesSnapshot!;

      final failingBackend = _FailingStorageBackend(
        inner,
      )..nextWriteError = const StorageIoError('Disk full', operation: 'write');

      final v2Store = LocalStore(
        backend: failingBackend,
        targetSchemaVersion: 2,
        migrations: <StorageMigration>[
          StorageMigration(
            fromVersion: 1,
            toVersion: 2,
            migrate: (StorageTransaction tx) {
              tx.put('settings', 'migrated', <String, Object?>{'ok': true});
            },
          ),
        ],
      );

      await expectLater(v2Store.open(), throwsA(isA<StorageMigrationError>()));
      expect(v2Store.isOpen, isFalse);
      expect(inner.rawBytesSnapshot, equals(beforeBytes));
    });

    test('invalid or duplicate migration definitions are rejected eagerly', () {
      expect(
        () => StorageMigration(fromVersion: 0, toVersion: 1, migrate: (_) {}),
        throwsArgumentError,
      );
      expect(
        () => StorageMigration(fromVersion: 1, toVersion: 3, migrate: (_) {}),
        throwsArgumentError,
      );
      expect(
        () => LocalStore.inMemory(
          targetSchemaVersion: 2,
          migrations: <StorageMigration>[
            StorageMigration(fromVersion: 1, toVersion: 2, migrate: (_) {}),
            StorageMigration(fromVersion: 1, toVersion: 2, migrate: (_) {}),
          ],
        ),
        throwsArgumentError,
      );
    });
  });

  group('LocalStore transactions & concurrency', () {
    test(
      'atomic transaction commits multiple writes and skips write on read-only',
      () async {
        final inner = InMemoryStorageBackend();
        final backend = _FailingStorageBackend(inner);
        final store = LocalStore(backend: backend);
        await store.open();
        final writesAfterOpen = backend.writeCount;

        final readOnlyResult = await store.transaction<int>((
          StorageTransaction tx,
        ) {
          expect(tx.collectionNames, isEmpty);
          return 7;
        });
        expect(readOnlyResult, 7);
        expect(backend.writeCount, writesAfterOpen);

        await store.transaction<void>((StorageTransaction tx) {
          tx.put('accounts', 'a1', <String, Object?>{'balance': 500});
          tx.put('accounts', 'a2', <String, Object?>{'balance': 1500});
        });
        expect(backend.writeCount, writesAfterOpen + 1);
        expect((await store.get('accounts', 'a1'))!['balance'], 500);
        expect((await store.get('accounts', 'a2'))!['balance'], 1500);
      },
    );

    test('transaction rolls back completely on callback throw or injected write failure', () async {
      final inner = InMemoryStorageBackend();
      final backend = _FailingStorageBackend(inner);
      final store = LocalStore(backend: backend);
      await store.open();
      await store.put('accounts', 'a1', <String, Object?>{'balance': 100});
      final committedBytes = inner.rawBytesSnapshot!;

      // 1. Callback throws mid-transaction.
      await expectLater(
        store.transaction<void>((StorageTransaction tx) {
          tx.put('accounts', 'a1', <String, Object?>{'balance': 0});
          tx.put('accounts', 'a2', <String, Object?>{'balance': 100});
          throw StateError('abort');
        }),
        throwsStateError,
      );
      expect((await store.get('accounts', 'a1'))!['balance'], 100);
      expect(await store.get('accounts', 'a2'), isNull);
      expect(inner.rawBytesSnapshot, equals(committedBytes));

      // 2. Backend write fails during commit.
      backend.nextWriteError = const StorageIoError(
        'Injected I/O failure',
        operation: 'write',
      );
      await expectLater(
        store.transaction<void>((StorageTransaction tx) {
          tx.put('accounts', 'a1', <String, Object?>{'balance': 999});
        }),
        throwsA(isA<StorageIoError>()),
      );
      expect((await store.get('accounts', 'a1'))!['balance'], 100);
      expect(inner.rawBytesSnapshot, equals(committedBytes));
    });

    test('concurrent async transactions serialize in FIFO order without lost updates', () async {
      final store = LocalStore.inMemory();
      await store.open();
      await store.put('counters', 'c1', <String, Object?>{'value': 0});

      final futures = List<Future<void>>.generate(10, (int index) {
        return store.transaction<void>((StorageTransaction tx) async {
          final current = (tx.get('counters', 'c1')!['value']! as int);
          await Future<void>.delayed(
            Duration(milliseconds: index.isEven ? 2 : 0),
          );
          tx.put('counters', 'c1', <String, Object?>{'value': current + 1});
        });
      });

      await Future.wait<void>(futures);
      expect((await store.get('counters', 'c1'))!['value'], 10);
    });

    test('nested transaction fails fast with StorageStateError', () async {
      final store = LocalStore.inMemory();
      await store.open();

      await expectLater(
        store.transaction<void>((StorageTransaction tx) async {
          await store.transaction<void>((_) {});
        }),
        throwsA(isA<StorageStateError>()),
      );
    });
  });

  group('LocalStore corruption, schema version, lifecycle & security', () {
    final corruptPayloads = <String, Uint8List>{
      '0-byte store': Uint8List(0),
      'invalid UTF-8': Uint8List.fromList(<int>[0xff, 0xfe, 0xfd]),
      'truncated JSON': Uint8List.fromList(utf8.encode('{"format":')),
      'non-map JSON root': Uint8List.fromList(utf8.encode('[1, 2, 3]')),
      'wrong format marker': Uint8List.fromList(
        utf8.encode(
          jsonEncode(<String, Object?>{
            'format': 'other.store',
            'schemaVersion': 1,
            'updatedAtUtc': '2026-12-12T18:00:00.000Z',
            'collections': <String, Object?>{},
          }),
        ),
      ),
      'invalid schemaVersion (0)': Uint8List.fromList(
        utf8.encode(
          jsonEncode(<String, Object?>{
            'format': kStorageEnvelopeFormat,
            'schemaVersion': 0,
            'updatedAtUtc': '2026-12-12T18:00:00.000Z',
            'collections': <String, Object?>{},
          }),
        ),
      ),
      'invalid updatedAtUtc': Uint8List.fromList(
        utf8.encode(
          jsonEncode(<String, Object?>{
            'format': kStorageEnvelopeFormat,
            'schemaVersion': 1,
            'updatedAtUtc': 'not-a-date',
            'collections': <String, Object?>{},
          }),
        ),
      ),
      'invalid collection name': Uint8List.fromList(
        utf8.encode(
          jsonEncode(<String, Object?>{
            'format': kStorageEnvelopeFormat,
            'schemaVersion': 1,
            'updatedAtUtc': '2026-12-12T18:00:00.000Z',
            'collections': <String, Object?>{'../evil': <String, Object?>{}},
          }),
        ),
      ),
      'invalid record key (control char)': Uint8List.fromList(
        utf8.encode(
          jsonEncode(<String, Object?>{
            'format': kStorageEnvelopeFormat,
            'schemaVersion': 1,
            'updatedAtUtc': '2026-12-12T18:00:00.000Z',
            'collections': <String, Object?>{
              'accounts': <String, Object?>{
                'bad\x00key': <String, Object?>{'v': 1},
              },
            },
          }),
        ),
      ),
      'non-object record payload': Uint8List.fromList(
        utf8.encode(
          jsonEncode(<String, Object?>{
            'format': kStorageEnvelopeFormat,
            'schemaVersion': 1,
            'updatedAtUtc': '2026-12-12T18:00:00.000Z',
            'collections': <String, Object?>{
              'accounts': <String, Object?>{'k1': 'not-an-object'},
            },
          }),
        ),
      ),
    };

    for (final entry in corruptPayloads.entries) {
      test(
        'corrupted input (${entry.key}) throws StorageCorruptionError without wiping bytes',
        () async {
          final backend = InMemoryStorageBackend(initialBytes: entry.value);
          final store = LocalStore(backend: backend);

          await expectLater(
            store.open(),
            throwsA(isA<StorageCorruptionError>()),
          );
          expect(store.isOpen, isFalse);
          expect(backend.rawBytesSnapshot, equals(entry.value));
        },
      );
    }

    test('newer schemaVersion throws UnsupportedSchemaVersionError before '
        'strict payload validation and preserves bytes', () async {
      final newerPayload = Uint8List.fromList(
        utf8.encode(
          jsonEncode(<String, Object?>{
            'format': kStorageEnvelopeFormat,
            'schemaVersion': 99,
            // Intentionally omit updatedAtUtc & collections to verify version
            // check runs first.
          }),
        ),
      );
      final backend = InMemoryStorageBackend(initialBytes: newerPayload);
      final store = LocalStore(backend: backend, targetSchemaVersion: 1);

      await expectLater(
        store.open(),
        throwsA(
          isA<UnsupportedSchemaVersionError>()
              .having(
                (UnsupportedSchemaVersionError e) => e.storedVersion,
                'stored',
                99,
              )
              .having(
                (UnsupportedSchemaVersionError e) => e.supportedVersion,
                'supported',
                1,
              ),
        ),
      );
      expect(store.isOpen, isFalse);
      expect(backend.rawBytesSnapshot, equals(newerPayload));
    });

    test(
      'lifecycle guards reject operations before open and after close',
      () async {
        final store = LocalStore.inMemory();

        await expectLater(
          store.get('settings', 'k'),
          throwsA(isA<StorageStateError>()),
        );
        await expectLater(
          store.put('settings', 'k', <String, Object?>{'a': 1}),
          throwsA(isA<StorageStateError>()),
        );

        await store.open();
        await store.close();
        await store.close(); // Idempotent.
        expect(store.isClosed, isTrue);

        await expectLater(store.open(), throwsA(isA<StorageStateError>()));
        await expectLater(
          store.get('settings', 'k'),
          throwsA(isA<StorageStateError>()),
        );
      },
    );

    test('rejects invalid collection names, control-char keys, NaN, Infinity, '
        'and non-JSON values before mutating state', () async {
      final store = LocalStore.inMemory();
      await store.open();

      expect(
        () => store.put('Bad-Name', 'k1', <String, Object?>{}),
        throwsArgumentError,
      );
      expect(
        () => store.put('settings', 'bad\nkey', <String, Object?>{}),
        throwsArgumentError,
      );
      expect(
        () => store.put('settings', 'k1', <String, Object?>{'x': double.nan}),
        throwsArgumentError,
      );
      expect(
        () => store.put('settings', 'k1', <String, Object?>{
          'x': double.infinity,
        }),
        throwsArgumentError,
      );
      expect(
        () =>
            store.put('settings', 'k1', <String, Object?>{'x': DateTime.now()}),
        throwsArgumentError,
      );
      expect(await store.getAll('settings'), isEmpty);
    });

    test(
      'StorageError.toString() never leaks sensitive payload values',
      () async {
        const secretPayload = 'SECRET_SALARY_999999_EUR';
        final rawBytes = Uint8List.fromList(
          utf8.encode('{"bad_json": "$secretPayload"'),
        );
        final backend = InMemoryStorageBackend(initialBytes: rawBytes);
        final store = LocalStore(backend: backend);

        try {
          await store.open();
          fail('Expected StorageCorruptionError');
        } on StorageCorruptionError catch (error) {
          expect(error.toString(), isNot(contains(secretPayload)));
          expect(error.message, isNot(contains(secretPayload)));
        }
      },
    );
  });
}
