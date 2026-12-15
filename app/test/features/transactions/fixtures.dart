import 'dart:async';
import 'dart:typed_data';

import 'package:erwin/core/domain/domain.dart';
import 'package:erwin/core/storage/storage.dart';
import 'package:erwin/features/transactions/data/transaction_repository.dart';
import 'package:erwin/features/transactions/domain/transaction.dart';

final class TestBackend implements StorageBackend {
  final memory = InMemoryStorageBackend();
  bool failRead = false;
  bool failWrite = false;
  Completer<void>? readGate;
  Completer<void>? writeGate;
  int writes = 0;
  @override
  Future<Uint8List?> readRaw() async {
    await readGate?.future;
    if (failRead) throw const StorageIoError('private/data');
    return memory.readRaw();
  }

  @override
  Future<void> writeRaw(Uint8List bytes) async {
    writes++;
    await writeGate?.future;
    if (failWrite) throw const StorageIoError('private/data');
    await memory.writeRaw(bytes);
  }
}

Future<AppStorage> sampleStorage() async {
  final storage = AppStorage.inMemory();
  await storage.open();
  final repository = TransactionRepository(storage);
  const samples = [
    ('Market basket', 'Groceries', TransactionType.expense, 4280, '2024-03-02'),
    ('Studio invoice', 'Work', TransactionType.income, 85000, '2024-03-02'),
    (
      'Rainy day fund',
      'Savings',
      TransactionType.transfer,
      15000,
      '2024-03-01',
    ),
    ('City rail', 'Transport', TransactionType.expense, 620, '2024-02-29'),
    ('Corner café', 'Dining', TransactionType.expense, 1240, '2024-02-29'),
    ('Bookshop', 'Leisure', TransactionType.expense, 1890, '2024-01-31'),
    ('Farm stand', 'Groceries', TransactionType.expense, 2430, '2023-12-31'),
  ];
  for (final (i, (title, category, type, amount, date)) in samples.indexed) {
    await repository.save(
      Transaction(
        id: EntityId.parse('00000000-0000-4000-8000-00000000000$i'),
        type: type,
        amount: Money.fromMinorUnits(amount, CurrencyCode.eur),
        date: LocalDate.parse(date),
        category: category,
        title: title,
        notes: i == 0 ? 'Fresh produce for the weekend.' : null,
        createdAt: DateTime.utc(2024, 3, 4),
        updatedAt: DateTime.utc(2024, 3, 4),
      ),
    );
  }
  return storage;
}
