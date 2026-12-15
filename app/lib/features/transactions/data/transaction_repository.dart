import 'package:erwin/core/domain/domain.dart';
import 'package:erwin/core/storage/storage.dart';

import '../domain/transaction.dart';

final class TransactionRepository {
  TransactionRepository(AppStorage storage)
    : _store = storage.store,
      _entities = storage.entityRepository<Transaction>(
        collection: _collection,
        codec: _codec,
      );
  static const _collection = 'transactions';
  static const _codec = TransactionCodec();
  final LocalStore _store;
  final EntityRepository<Transaction> _entities;

  Future<List<Transaction>> getAll() async {
    // EntityRepository.getAll discards keys, so check identity before exposing edits.
    final records = await _store.getAll(_collection);
    return records.entries.map((entry) {
      final row = _codec.fromJson(entry.value);
      if (entry.key != row.id.value) {
        throw const StorageCorruptionError('Invalid transaction key.');
      }
      return row;
    }).toList();
  }

  Future<void> save(Transaction row) =>
      _commit(() => _entities.save(row.id, row));
  Future<bool> delete(EntityId id) => _commit(() => _entities.delete(id));

  Future<T> _commit<T>(Future<T> Function() write) async {
    try {
      return await write();
    } on Exception {
      throw const StorageIoError('Could not commit transaction.');
    }
  }
}

final class TransactionCodec implements EntityCodec<Transaction> {
  const TransactionCodec();
  @override
  Map<String, Object?> toJson(Transaction row) => {
    'version': 1,
    'id': row.id.value,
    'type': row.type.name,
    'minorUnits': row.amount.minorUnits,
    'currency': row.amount.currency.code,
    'date': row.date.toIsoString(),
    'title': row.title,
    'category': row.category,
    'notes': row.notes,
    'budgetId': row.budgetId?.value,
    'goalId': row.goalId?.value,
    'createdAt': row.createdAt.toIso8601String(),
    'updatedAt': row.updatedAt.toIso8601String(),
  };

  @override
  Transaction fromJson(Map<String, Object?> json) {
    const invalid = StorageCorruptionError('Invalid transaction record.');
    if (json['version'] is! int || json['version'] != 1) throw invalid;
    EntityId? link(String key) =>
        json[key] == null ? null : EntityId.fromJson(json[key]);
    try {
      final row = Transaction(
        id: EntityId.fromJson(json['id']),
        type: TransactionType.values.byName(json['type'] as String),
        amount: Money.fromMinorUnits(
          json['minorUnits'] as int,
          CurrencyCode(json['currency'] as String),
        ),
        date: LocalDate.fromJson(json['date']),
        title: json['title'] as String,
        category: json['category'] as String,
        notes: json['notes'] as String?,
        budgetId: link('budgetId'),
        goalId: link('goalId'),
        createdAt: DateTime.parse(json['createdAt'] as String),
        updatedAt: DateTime.parse(json['updatedAt'] as String),
      );
      final canonical = toJson(row);
      if (json.length != canonical.length ||
          canonical.entries.any(
            (e) => !json.containsKey(e.key) || json[e.key] != e.value,
          )) {
        throw invalid;
      }
      return row;
    } on FormatException {
      throw invalid;
    } on ArgumentError {
      throw invalid;
    } on TypeError {
      throw invalid;
    }
  }
}
