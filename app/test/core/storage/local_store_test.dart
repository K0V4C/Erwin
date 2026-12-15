import 'dart:async';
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

    test('async migration steps are awaited strictly in order', () async {
      final backend = InMemoryStorageBackend();
      final v1Store = LocalStore(backend: backend, targetSchemaVersion: 1);
      await v1Store.open();
      await v1Store.put('accounts', 'a1', <String, Object?>{'v': 1});
      await v1Store.close();

      final step1Gate = Completer<void>();
      final events = <String>[];

      final v3Store = LocalStore(
        backend: backend,
        targetSchemaVersion: 3,
        migrations: <StorageMigration>[
          StorageMigration(
            fromVersion: 1,
            toVersion: 2,
            migrate: (StorageTransaction tx) async {
              events.add('1->2:start');
              await step1Gate.future;
              tx.put('accounts', 'a1', <String, Object?>{'v': 2});
              events.add('1->2:end');
            },
          ),
          StorageMigration(
            fromVersion: 2,
            toVersion: 3,
            migrate: (StorageTransaction tx) {
              events.add('2->3');
              final current = tx.get('accounts', 'a1')!['v']! as int;
              expect(current, 2);
              tx.put('accounts', 'a1', <String, Object?>{'v': 3});
            },
          ),
        ],
      );

      final openFuture = v3Store.open();
      await Future<void>.delayed(Duration.zero);
      expect(events, <String>['1->2:start']);
      step1Gate.complete();

      await openFuture;
      expect(events, <String>['1->2:start', '1->2:end', '2->3']);
      expect(v3Store.schemaVersion, 3);
      expect((await v3Store.get('accounts', 'a1'))!['v'], 3);
    });

    test('async migration failure after suspension preserves original bytes '
        'and leaves store unopened', () async {
      final backend = InMemoryStorageBackend();
      final v1Store = LocalStore(backend: backend, targetSchemaVersion: 1);
      await v1Store.open();
      await v1Store.put('accounts', 'a1', <String, Object?>{'v': 1});
      await v1Store.close();
      final beforeBytes = backend.rawBytesSnapshot!;

      final v2Store = LocalStore(
        backend: backend,
        targetSchemaVersion: 2,
        migrations: <StorageMigration>[
          StorageMigration(
            fromVersion: 1,
            toVersion: 2,
            migrate: (StorageTransaction tx) async {
              tx.put('accounts', 'a1', <String, Object?>{'v': 99});
              await Future<void>.delayed(Duration.zero);
              throw StateError('async failure after suspension');
            },
          ),
        ],
      );

      await expectLater(
        v2Store.open(),
        throwsA(
          isA<StorageMigrationError>()
              .having((StorageMigrationError e) => e.fromVersion, 'from', 1)
              .having((StorageMigrationError e) => e.toVersion, 'to', 2),
        ),
      );
      expect(v2Store.isOpen, isFalse);
      expect(backend.rawBytesSnapshot, equals(beforeBytes));
    });

    test(
      're-entrant call into LocalStore during migration fails safely',
      () async {
        final backend = InMemoryStorageBackend();
        final v1Store = LocalStore(backend: backend, targetSchemaVersion: 1);
        await v1Store.open();
        await v1Store.close();
        final beforeBytes = backend.rawBytesSnapshot!;

        late final LocalStore v2Store;
        v2Store = LocalStore(
          backend: backend,
          targetSchemaVersion: 2,
          migrations: <StorageMigration>[
            StorageMigration(
              fromVersion: 1,
              toVersion: 2,
              migrate: (StorageTransaction tx) async {
                await v2Store.get('accounts', 'a1');
              },
            ),
          ],
        );

        await expectLater(
          v2Store.open(),
          throwsA(
            isA<StorageMigrationError>().having(
              (StorageMigrationError e) => e.cause,
              'cause',
              isA<StorageStateError>(),
            ),
          ),
        );
        expect(v2Store.isOpen, isFalse);
        expect(backend.rawBytesSnapshot, equals(beforeBytes));
      },
    );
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

    test('concurrent async transactions serialize in exact FIFO enqueue order '
        'without lost updates', () async {
      final store = LocalStore.inMemory();
      await store.open();
      await store.put('log', 'seq', <String, Object?>{'entries': <Object?>[]});

      final futures = List<Future<void>>.generate(10, (int index) {
        return store.transaction<void>((StorageTransaction tx) async {
          final entries = List<Object?>.from(
            tx.get('log', 'seq')!['entries']! as List<Object?>,
          );
          // Give earlier tasks longer delays so out-of-order execution would fail.
          await Future<void>.delayed(Duration(milliseconds: (10 - index) % 4));
          entries.add('op$index');
          tx.put('log', 'seq', <String, Object?>{'entries': entries});
        });
      });

      await Future.wait<void>(futures);
      final stored = await store.get('log', 'seq');
      expect(stored!['entries'], List<String>.generate(10, (int i) => 'op$i'));
    });

    test(
      'queued close() runs after prior writes and rejects subsequent writes',
      () async {
        final backend = InMemoryStorageBackend();
        final store = LocalStore(backend: backend);
        await store.open();

        final writeGate = Completer<void>();
        final beforeClose = store.transaction<void>((
          StorageTransaction tx,
        ) async {
          await writeGate.future;
          tx.put('accounts', 'a1', <String, Object?>{'balance': 42});
        });
        final closeFuture = store.close();
        final afterClose = store.put('accounts', 'a2', <String, Object?>{
          'balance': 99,
        });

        writeGate.complete();
        await beforeClose;
        await closeFuture;
        await expectLater(afterClose, throwsA(isA<StorageStateError>()));
        expect(store.isClosed, isTrue);

        final reopened = LocalStore(backend: backend);
        await reopened.open();
        expect((await reopened.get('accounts', 'a1'))!['balance'], 42);
        expect(await reopened.get('accounts', 'a2'), isNull);
      },
    );

    test(
      'symmetric payload cap accepts writes at the boundary and rejects '
      'oversized commits without mutating persisted or in-memory state',
      () async {
        final inner = InMemoryStorageBackend();
        final backend = _FailingStorageBackend(inner);
        final fixedNow = DateTime.utc(2026, 12, 12, 18, 0);

        // Compute exact serialized byte length for an accepted payload.
        final baselineSnapshot = StorageSnapshot(
          schemaVersion: 1,
          updatedAtUtc: fixedNow,
          collections: <String, Map<String, Map<String, Object?>>>{
            'notes': <String, Map<String, Object?>>{
              'n1': <String, Object?>{'text': 'exact-fit-payload'},
            },
          },
        );
        final exactLimit = baselineSnapshot.encode().length;

        final store = LocalStore(
          backend: backend,
          now: () => fixedNow,
          maxPayloadBytes: exactLimit,
        );
        await store.open();
        await store.put('notes', 'n1', <String, Object?>{
          'text': 'exact-fit-payload',
        });

        final bytesAtBoundary = inner.rawBytesSnapshot!;
        expect(bytesAtBoundary.length, exactLimit);
        final writesBeforeOverflow = backend.writeCount;

        // 1 byte over the limit must fail before calling writeRaw.
        await expectLater(
          store.put('notes', 'n1', <String, Object?>{
            'text': 'exact-fit-payload!',
          }),
          throwsA(
            isA<StorageIoError>().having(
              (StorageIoError e) => e.toString(),
              'toString',
              isNot(contains('exact-fit-payload!')),
            ),
          ),
        );
        expect(backend.writeCount, writesBeforeOverflow);
        expect(inner.rawBytesSnapshot, equals(bytesAtBoundary));
        expect((await store.get('notes', 'n1'))!['text'], 'exact-fit-payload');
        await store.close();

        // Reopening with the same limit succeeds and preserves boundary data.
        final reopened = LocalStore(
          backend: inner,
          now: () => fixedNow,
          maxPayloadBytes: exactLimit,
        );
        await reopened.open();
        expect(
          (await reopened.get('notes', 'n1'))!['text'],
          'exact-fit-payload',
        );
      },
    );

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
      'decimal schemaVersion (1.0)': Uint8List.fromList(
        utf8.encode(
          '{"format":"erwin.local_store","schemaVersion":1.0,'
          '"updatedAtUtc":"2026-12-12T18:00:00.000Z","collections":{}}',
        ),
      ),
      'exponent schemaVersion (1e0)': Uint8List.fromList(
        utf8.encode(
          '{"format":"erwin.local_store","schemaVersion":1e0,'
          '"updatedAtUtc":"2026-12-12T18:00:00.000Z","collections":{}}',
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

    test('nested record containing decimal schemaVersion field opens cleanly '
        'when top-level schemaVersion is an integer token', () async {
      final rawBytes = Uint8List.fromList(
        utf8.encode(
          '{"collections":{"notes":{"n1":{"schemaVersion":1.0,"note":"ok"}}},'
          '"format":"erwin.local_store","schemaVersion":1,'
          '"updatedAtUtc":"2026-12-12T18:00:00.000Z"}',
        ),
      );
      final backend = InMemoryStorageBackend(initialBytes: rawBytes);
      final store = LocalStore(backend: backend);

      await store.open();
      expect(store.schemaVersion, 1);
      expect((await store.get('notes', 'n1'))!['note'], 'ok');
    });

    test('rejects deeply nested JSON payloads (> kMaxJsonNestingDepth and 5000 containers) with StorageCorruptionError without wiping bytes', () async {
      String nestedArrays(int depth) => '${'[' * depth}0${']' * depth}';
      String nestedObjects(int depth) => '${'{"a":' * depth}0${'}' * depth}';

      final moderateOverflow = Uint8List.fromList(
        utf8.encode(
          '{"format":"erwin.local_store","schemaVersion":1,'
          '"updatedAtUtc":"2026-12-12T18:00:00.000Z",'
          '"collections":{"notes":{"n1":{"deep":${nestedArrays(kMaxJsonNestingDepth + 8)}}}}}',
        ),
      );
      final extremeArrayDepth = Uint8List.fromList(
        utf8.encode(nestedArrays(5000)),
      );
      final extremeObjectDepth = Uint8List.fromList(
        utf8.encode(nestedObjects(5000)),
      );

      for (final payload in <Uint8List>[
        moderateOverflow,
        extremeArrayDepth,
        extremeObjectDepth,
      ]) {
        final backend = InMemoryStorageBackend(initialBytes: payload);
        final store = LocalStore(backend: backend);
        await expectLater(store.open(), throwsA(isA<StorageCorruptionError>()));
        expect(store.isOpen, isFalse);
        expect(backend.rawBytesSnapshot, equals(payload));
      }

      // Control: bracket/brace characters inside JSON strings do not count toward nesting depth.
      final bracketString = '${'[' * 500}\\"${'{' * 500}';
      final controlPayload = Uint8List.fromList(
        utf8.encode(
          '{"format":"erwin.local_store","schemaVersion":1,'
          '"updatedAtUtc":"2026-12-12T18:00:00.000Z",'
          '"collections":{"notes":{"n1":{"text":"$bracketString"}}}}',
        ),
      );
      final controlStore = LocalStore(
        backend: InMemoryStorageBackend(initialBytes: controlPayload),
      );
      await controlStore.open();
      expect(
        (await controlStore.get('notes', 'n1'))!['text'],
        '${'[' * 500}"${'{' * 500}',
      );
    });

    test('deep newer-schema envelope within byte cap raises UnsupportedSchemaVersionError with bytes unchanged', () async {
      String nestedArrays(int depth) => '${'[' * depth}0${']' * depth}';

      final newerBeforeDeep = Uint8List.fromList(
        utf8.encode(
          '{"format":"erwin.local_store","schemaVersion":2,'
          '"updatedAtUtc":"2026-12-12T18:00:00.000Z",'
          '"collections":{"future":${nestedArrays(5000)}}}',
        ),
      );
      final newerAfterDeep = Uint8List.fromList(
        utf8.encode(
          '{"collections":{"future":${nestedArrays(5000)}},'
          '"format":"erwin.local_store","schemaVersion":3,'
          '"updatedAtUtc":"2026-12-12T18:00:00.000Z"}',
        ),
      );

      for (final (payload, expectedVersion) in <(Uint8List, int)>[
        (newerBeforeDeep, 2),
        (newerAfterDeep, 3),
      ]) {
        final backend = InMemoryStorageBackend(initialBytes: payload);
        final store = LocalStore(backend: backend);
        await expectLater(
          store.open(),
          throwsA(
            isA<UnsupportedSchemaVersionError>()
                .having(
                  (UnsupportedSchemaVersionError e) => e.storedVersion,
                  'storedVersion',
                  expectedVersion,
                )
                .having(
                  (UnsupportedSchemaVersionError e) => e.supportedVersion,
                  'supportedVersion',
                  1,
                ),
          ),
        );
        expect(store.isOpen, isFalse);
        expect(backend.rawBytesSnapshot, equals(payload));
      }

      // Malformed/unbalanced deep newer-schema envelope must still be StorageCorruptionError.
      final malformedDeepNewer = Uint8List.fromList(
        utf8.encode(
          '{"format":"erwin.local_store","schemaVersion":2,'
          '"collections":${'[' * 5000}0${'}' * 5000}}',
        ),
      );
      final malformedBackend = InMemoryStorageBackend(
        initialBytes: malformedDeepNewer,
      );
      final malformedStore = LocalStore(backend: malformedBackend);
      await expectLater(
        malformedStore.open(),
        throwsA(isA<StorageCorruptionError>()),
      );
      expect(malformedStore.isOpen, isFalse);
      expect(malformedBackend.rawBytesSnapshot, equals(malformedDeepNewer));
    });

    test('rejects invalid normalized calendar timestamps and missing explicit timezone while accepting valid leap day', () async {
      const invalidTimestamps = <String>[
        '2026-02-30T12:00:00.000Z',
        '2026-02-29T12:00:00.000Z',
        '2026-04-31T12:00:00.000Z',
        '2026-13-01T12:00:00.000Z',
        '2026-02-28T24:00:00.000Z',
        '2026-02-28T12:00:00.000',
        '2026-02-28T12:00:00.000+25:00',
      ];

      for (final ts in invalidTimestamps) {
        final rawBytes = Uint8List.fromList(
          utf8.encode(
            jsonEncode(<String, Object?>{
              'format': kStorageEnvelopeFormat,
              'schemaVersion': 1,
              'updatedAtUtc': ts,
              'collections': <String, Object?>{},
            }),
          ),
        );
        final backend = InMemoryStorageBackend(initialBytes: rawBytes);
        final store = LocalStore(backend: backend);
        await expectLater(
          store.open(),
          throwsA(isA<StorageCorruptionError>()),
          reason: 'timestamp "$ts" must be rejected as StorageCorruptionError',
        );
        expect(store.isOpen, isFalse);
        expect(backend.rawBytesSnapshot, equals(rawBytes));
      }

      // Valid leap-day controls (UTC and explicit offset).
      for (final validTs in <String>[
        '2024-02-29T12:00:00.000Z',
        '2024-02-29T14:00:00.000+02:00',
      ]) {
        final rawBytes = Uint8List.fromList(
          utf8.encode(
            jsonEncode(<String, Object?>{
              'format': kStorageEnvelopeFormat,
              'schemaVersion': 1,
              'updatedAtUtc': validTs,
              'collections': <String, Object?>{},
            }),
          ),
        );
        final store = LocalStore(
          backend: InMemoryStorageBackend(initialBytes: rawBytes),
        );
        await store.open();
        expect(store.isOpen, isTrue);
        expect(store.schemaVersion, 1);
        await store.close();
      }
    });
  });
}
