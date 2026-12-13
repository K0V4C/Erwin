import 'dart:typed_data';

import 'package:erwin/core/domain/domain.dart';
import 'package:erwin/core/storage/storage.dart';
import 'package:flutter_test/flutter_test.dart';

final class _ExpenseRecord {
  const _ExpenseRecord({
    required this.id,
    required this.amount,
    required this.date,
    required this.note,
  });

  final EntityId id;
  final Money amount;
  final LocalDate date;
  final String note;
}

final class _ExpenseCodec implements EntityCodec<_ExpenseRecord> {
  const _ExpenseCodec();

  @override
  Map<String, Object?> toJson(_ExpenseRecord entity) => <String, Object?>{
    'id': entity.id.toJson(),
    'minorUnits': entity.amount.minorUnits,
    'currency': entity.amount.currency.code,
    'date': entity.date.toJson(),
    'note': entity.note,
  };

  @override
  _ExpenseRecord fromJson(Map<String, Object?> json) {
    final currency = CurrencyCode.fromJson(json['currency']);
    final minorUnits = json['minorUnits'];
    if (minorUnits is! int) {
      throw const FormatException('minorUnits must be an int.');
    }
    final note = json['note'];
    if (note is! String) {
      throw const FormatException('note must be a String.');
    }
    return _ExpenseRecord(
      id: EntityId.fromJson(json['id']),
      amount: Money(minorUnits: minorUnits, currency: currency),
      date: LocalDate.fromJson(json['date']),
      note: note,
    );
  }
}

final class _ReusingMapCodec implements EntityCodec<_ExpenseRecord> {
  final Map<String, Object?> _buffer = <String, Object?>{};

  @override
  Map<String, Object?> toJson(_ExpenseRecord entity) {
    _buffer
      ..clear()
      ..['id'] = entity.id.toJson()
      ..['minorUnits'] = entity.amount.minorUnits
      ..['currency'] = entity.amount.currency.code
      ..['date'] = entity.date.toJson()
      ..['note'] = entity.note;
    return _buffer;
  }

  @override
  _ExpenseRecord fromJson(Map<String, Object?> json) =>
      const _ExpenseCodec().fromJson(json);
}

final class _ThrowingOrdinaryExceptionCodec
    implements EntityCodec<_ExpenseRecord> {
  const _ThrowingOrdinaryExceptionCodec();

  @override
  Map<String, Object?> toJson(_ExpenseRecord entity) =>
      const _ExpenseCodec().toJson(entity);

  @override
  _ExpenseRecord fromJson(Map<String, Object?> json) {
    throw Exception('Invalid secretField=${json['secretField']}');
  }
}

final class _FailNextWriteBackend implements StorageBackend {
  _FailNextWriteBackend(this.inner);

  final InMemoryStorageBackend inner;
  bool failNextWrite = false;

  @override
  Future<Uint8List?> readRaw() => inner.readRaw();

  @override
  Future<void> writeRaw(Uint8List bytes) async {
    if (failNextWrite) {
      failNextWrite = false;
      throw const StorageIoError('Simulated batch failure', operation: 'write');
    }
    await inner.writeRaw(bytes);
  }
}

void main() {
  group('LocalEntityRepository', () {
    test('saves, loads, orders getAll deterministically, and deletes domain entities', () async {
      final store = LocalStore.inMemory();
      await store.open();

      final repo = LocalEntityRepository<_ExpenseRecord>(
        store: store,
        collection: 'expenses',
        codec: const _ExpenseCodec(),
      );

      final idB = EntityId.parse('01J9Z000000000000000000002');
      final idA = EntityId.parse('01J9Z000000000000000000001');

      await repo.save(
        idB,
        _ExpenseRecord(
          id: idB,
          amount: Money.parseDecimal('45.50', CurrencyCode.eur),
          date: LocalDate(2026, 12, 10),
          note: 'Groceries',
        ),
      );
      await repo.save(
        idA,
        _ExpenseRecord(
          id: idA,
          amount: Money.parseDecimal('1200.00', CurrencyCode.rsd),
          date: LocalDate(2026, 12, 11),
          note: 'Coffee',
        ),
      );

      final loaded = await repo.getById(idB);
      expect(loaded, isNotNull);
      expect(loaded!.amount, Money.parseDecimal('45.50', CurrencyCode.eur));
      expect(loaded.date, LocalDate(2026, 12, 10));

      final all = await repo.getAll();
      expect(all.map((_ExpenseRecord e) => e.id).toList(), <EntityId>[
        idA,
        idB,
      ]);

      expect(await repo.delete(idA), isTrue);
      expect(await repo.getById(idA), isNull);
    });

    test(
      'saveAll commits atomically and rolls back on write failure',
      () async {
        final inner = InMemoryStorageBackend();
        final backend = _FailNextWriteBackend(inner);
        final store = LocalStore(backend: backend);
        await store.open();

        final repo = LocalEntityRepository<_ExpenseRecord>(
          store: store,
          collection: 'expenses',
          codec: const _ExpenseCodec(),
        );

        final id1 = EntityId.generate();
        final id2 = EntityId.generate();
        final batch = <EntityId, _ExpenseRecord>{
          id1: _ExpenseRecord(
            id: id1,
            amount: const Money.fromMinorUnits(500, CurrencyCode.eur),
            date: LocalDate(2026, 12, 1),
            note: 'One',
          ),
          id2: _ExpenseRecord(
            id: id2,
            amount: const Money.fromMinorUnits(750, CurrencyCode.eur),
            date: LocalDate(2026, 12, 2),
            note: 'Two',
          ),
        };

        backend.failNextWrite = true;
        await expectLater(repo.saveAll(batch), throwsA(isA<StorageIoError>()));
        expect(await repo.getAll(), isEmpty);

        await repo.saveAll(batch);
        expect((await repo.getAll()).length, 2);
      },
    );

    test('saveAll defensively snapshots each encoded record when codec reuses a mutable map', () async {
      final store = LocalStore.inMemory();
      await store.open();

      final repo = LocalEntityRepository<_ExpenseRecord>(
        store: store,
        collection: 'expenses',
        codec: _ReusingMapCodec(),
      );

      final id1 = EntityId.parse('01J9Z000000000000000000011');
      final id2 = EntityId.parse('01J9Z000000000000000000012');
      await repo.saveAll(<EntityId, _ExpenseRecord>{
        id1: _ExpenseRecord(
          id: id1,
          amount: const Money.fromMinorUnits(100, CurrencyCode.eur),
          date: LocalDate(2026, 12, 1),
          note: 'First',
        ),
        id2: _ExpenseRecord(
          id: id2,
          amount: const Money.fromMinorUnits(250, CurrencyCode.rsd),
          date: LocalDate(2026, 12, 2),
          note: 'Second',
        ),
      });

      final first = await repo.getById(id1);
      final second = await repo.getById(id2);
      expect(first!.note, 'First');
      expect(first.amount, const Money.fromMinorUnits(100, CurrencyCode.eur));
      expect(second!.note, 'Second');
      expect(second.amount, const Money.fromMinorUnits(250, CurrencyCode.rsd));
    });

    test(
      'saveAll({}) enforces store lifecycle state without writing',
      () async {
        final inner = InMemoryStorageBackend();
        final backend = _FailNextWriteBackend(inner);
        final store = LocalStore(backend: backend);
        final repo = LocalEntityRepository<_ExpenseRecord>(
          store: store,
          collection: 'expenses',
          codec: const _ExpenseCodec(),
        );

        // Unopened store must throw StorageStateError even for empty map.
        await expectLater(
          repo.saveAll(<EntityId, _ExpenseRecord>{}),
          throwsA(isA<StorageStateError>()),
        );

        await store.open();
        backend.failNextWrite = true;
        // Open store performs zero writes for empty map.
        await repo.saveAll(<EntityId, _ExpenseRecord>{});

        await store.close();
        await expectLater(
          repo.saveAll(<EntityId, _ExpenseRecord>{}),
          throwsA(isA<StorageStateError>()),
        );
      },
    );

    test('record-level corruption throws StorageCorruptionError without deleting record', () async {
      final store = LocalStore.inMemory();
      await store.open();

      final id = EntityId.generate();
      await store.put('expenses', id.value, <String, Object?>{
        'id': id.value,
        'minorUnits': 'corrupted_not_int',
        'currency': 'EUR',
        'date': '2026-12-12',
        'note': 'SENSITIVE_NOTE_98765',
      });

      final repo = LocalEntityRepository<_ExpenseRecord>(
        store: store,
        collection: 'expenses',
        codec: const _ExpenseCodec(),
      );

      await expectLater(
        repo.getById(id),
        throwsA(
          isA<StorageCorruptionError>()
              .having(
                (StorageCorruptionError e) => e.collection,
                'collection',
                'expenses',
              )
              .having(
                (StorageCorruptionError e) => e.recordId,
                'recordId',
                id.value,
              )
              .having(
                (StorageCorruptionError e) => e.toString(),
                'toString',
                isNot(contains('SENSITIVE_NOTE_98765')),
              ),
        ),
      );

      // Corrupted record must still exist in the underlying store.
      expect(await store.get('expenses', id.value), isNotNull);
    });

    test('wraps ordinary Exception thrown by EntityCodec.fromJson as sanitized StorageCorruptionError in getById and getAll without mutating bytes', () async {
      final backend = InMemoryStorageBackend();
      final store = LocalStore(backend: backend);
      await store.open();

      final id = EntityId.generate();
      const rawSecretValue = 'SECRET_SALARY_555444_EUR';
      await store.put('expenses', id.value, <String, Object?>{
        'id': id.value,
        'secretField': rawSecretValue,
      });
      final bytesBefore = backend.rawBytesSnapshot!;

      final repo = LocalEntityRepository<_ExpenseRecord>(
        store: store,
        collection: 'expenses',
        codec: const _ThrowingOrdinaryExceptionCodec(),
      );

      for (final readCall in <Future<Object?> Function()>[
        () => repo.getById(id),
        () => repo.getAll(),
      ]) {
        await expectLater(
          readCall(),
          throwsA(
            isA<StorageCorruptionError>()
                .having(
                  (StorageCorruptionError e) => e.collection,
                  'collection',
                  'expenses',
                )
                .having(
                  (StorageCorruptionError e) => e.recordId,
                  'recordId',
                  id.value,
                )
                .having(
                  (StorageCorruptionError e) => e.message,
                  'message',
                  isNot(contains(rawSecretValue)),
                )
                .having(
                  (StorageCorruptionError e) => e.toString(),
                  'toString',
                  isNot(contains(rawSecretValue)),
                ),
          ),
        );
      }

      expect(backend.rawBytesSnapshot, equals(bytesBefore));
    });
  });

  group('LocalKeyValueRepository', () {
    test(
      'supports set, get, getAll, delete, and defensive copy isolation',
      () async {
        final store = LocalStore.inMemory();
        await store.open();

        final repo = LocalKeyValueRepository(
          store: store,
          collection: 'settings',
        );

        await repo.set('preferences', <String, Object?>{'currency': 'RSD'});
        final loaded = await repo.get('preferences');
        expect(loaded, <String, Object?>{'currency': 'RSD'});

        loaded!['currency'] = 'USD';
        expect((await repo.get('preferences'))!['currency'], 'RSD');

        expect((await repo.getAll()).keys, <String>['preferences']);
        expect(await repo.delete('preferences'), isTrue);
        expect(await repo.get('preferences'), isNull);
      },
    );
  });
}
