import 'package:erwin/core/domain/domain.dart';
import 'package:erwin/core/storage/storage.dart';
import 'package:erwin/features/transactions/data/transaction_repository.dart';
import 'package:erwin/features/transactions/domain/transaction.dart';
import 'package:flutter_test/flutter_test.dart';

import 'fixtures.dart';

void main() {
  const codec = TransactionCodec();
  final original = Transaction(
    id: EntityId.generate(),
    type: TransactionType.transfer,
    amount: Money.fromMinorUnits(1005, CurrencyCode('KWD')),
    date: LocalDate(2024, 2, 29),
    category: ' Travel ',
    title: ' Train ',
    notes: 'Platform 2',
    budgetId: EntityId.generate(),
    goalId: EntityId.generate(),
    createdAt: DateTime.utc(2025),
    updatedAt: DateTime.utc(2025),
  );
  final json = codec.toJson(original);

  for (final operation in ['save', 'delete']) {
    test(
      '$operation refuses malformed, future and miskeyed drafts after successful load',
      () async {
        final backend = InMemoryStorageBackend();
        final storage = AppStorage.inMemory(backend: backend);
        await storage.open();
        addTearDown(storage.close);
        final repo = TransactionRepository(storage);
        await repo.save(original);
        expect((await repo.getAll()).single.id, original.id);
        for (final bad in [
          {...json, 'version': 2},
          {...json, 'title': ''},
          {...json, 'id': EntityId.generate().value},
        ]) {
          for (final key in [original.id.value, EntityId.generate().value]) {
            await storage.store.put('transactions', key, bad);
            final before = backend.rawBytesSnapshot;
            await expectLater(
              operation == 'save'
                  ? repo.save(original)
                  : repo.delete(original.id),
              throwsA(isA<StorageCorruptionError>()),
            );
            expect(backend.rawBytesSnapshot, before);
            await storage.store.delete('transactions', key);
            await repo.save(original);
          }
        }
      },
    );
  }
  test('oversized persisted fields fail before display', () {
    for (final field in ['title', 'category', 'notes']) {
      expect(
        () => codec.fromJson({...json, field: 'x' * 5000}),
        throwsA(isA<StorageCorruptionError>()),
      );
    }
  });

  test('settings-only v1 remains byte-identical until first save; CRUD and exact undo survive reopen', () async {
    final backend = InMemoryStorageBackend();
    var storage = AppStorage.inMemory(backend: backend);
    await storage.open();
    await storage.settings.set('ui', {'theme': 'dark'});
    Future<TransactionRepository> reopen() async {
      await storage.close();
      storage = AppStorage.inMemory(backend: backend);
      await storage.open();
      expect(await storage.settings.get('ui'), {'theme': 'dark'});
      return TransactionRepository(storage);
    }

    final before = backend.rawBytesSnapshot;
    var repo = await reopen();
    expect(await repo.getAll(), isEmpty);
    expect(backend.rawBytesSnapshot, before);
    await repo.save(original);
    repo = await reopen();
    final raw = await storage.store.get('transactions', original.id.value);
    expect(raw, {
      'version': 1,
      'id': original.id.value,
      'type': 'transfer',
      'minorUnits': 1005,
      'currency': 'KWD',
      'date': '2024-02-29',
      'category': 'Travel',
      'title': 'Train',
      'notes': 'Platform 2',
      'budgetId': original.budgetId!.value,
      'goalId': original.goalId!.value,
      'createdAt': '2025-01-01T00:00:00.000Z',
      'updatedAt': '2025-01-01T00:00:00.000Z',
    });
    expect(raw!['minorUnits'], isA<int>());
    final edited = {
      ...json,
      'title': 'Rail',
      'updatedAt': '2025-01-02T00:00:00.000Z',
    };
    await repo.save(codec.fromJson(edited));
    repo = await reopen();
    final saved = (await repo.getAll()).single;
    expect(codec.toJson(saved), edited);
    expect(await repo.delete(saved.id), isTrue);
    repo = await reopen();
    expect(await repo.getAll(), isEmpty);
    expect(
      StorageSnapshot.decode(
        backend.rawBytesSnapshot!,
        maxSupportedSchemaVersion: 1,
      ).collections.containsKey('transactions'),
      isFalse,
    );
    await repo.save(saved);
    repo = await reopen();
    expect(codec.toJson((await repo.getAll()).single), edited);
    await storage.close();
  });

  test(
    'reject future, incomplete, malformed or miskeyed rows without rewriting',
    () async {
      final backend = InMemoryStorageBackend();
      final storage = AppStorage.inMemory(backend: backend);
      await storage.open();
      addTearDown(storage.close);
      for (final bad in [
        {...json, 'version': 2},
        {...json, 'version': '1'},
        {...json, 'extra': null},
        {...json}..remove('notes'),
        {...json, 'minorUnits': 1.5},
        {...json, 'minorUnits': 0},
        {...json, 'minorUnits': 9007199254740992},
        {...json, 'date': '2023-02-29'},
        {...json, 'currency': '???'},
        {...json, 'type': 'sale'},
        {...json, 'title': ' '},
        {...json, 'category': null},
        {...json, 'notes': 1},
        {...json, 'goalId': 'bad'},
        {...json, 'budgetId': 42},
        {...json, 'id': EntityId.generate().value},
        {...json, 'createdAt': '2025-02-31T00:00:00.000Z'},
        {...json, 'updatedAt': '2025-01-01'},
        {...json, 'updatedAt': '2024-01-01T00:00:00.000Z'},
      ]) {
        await storage.store.put('transactions', original.id.value, bad);
        final bytes = backend.rawBytesSnapshot;
        await expectLater(
          TransactionRepository(storage).getAll(),
          throwsA(isA<StorageCorruptionError>()),
        );
        expect(backend.rawBytesSnapshot, bytes);
      }
    },
  );

  test(
    'write failures redact backend errors and keep committed bytes',
    () async {
      final backend = TestBackend();
      final storage = AppStorage(store: LocalStore(backend: backend));
      await storage.open();
      addTearDown(storage.close);
      final repo = TransactionRepository(storage);
      await repo.save(original);
      final before = backend.memory.rawBytesSnapshot;
      backend.failWrite = true;
      final failure = throwsA(
        isA<StorageIoError>().having(
          (e) => e.toString(),
          'message',
          isNot(contains('private')),
        ),
      );
      await expectLater(repo.delete(original.id), failure);
      await expectLater(
        repo.save(codec.fromJson({...json, 'notes': null})),
        failure,
      );
      expect(backend.memory.rawBytesSnapshot, before);
      expect(codec.toJson((await repo.getAll()).single), json);
    },
  );
}
