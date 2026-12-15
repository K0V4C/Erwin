import 'package:erwin/core/domain/domain.dart';

enum TransactionType {
  expense('Expense'),
  income('Income'),
  transfer('Transfer');

  const TransactionType(this.label);
  final String label;
}

final class Transaction {
  Transaction({
    required this.id,
    required this.type,
    required this.amount,
    required this.date,
    required String category,
    required String title,
    required this.createdAt,
    required this.updatedAt,
    this.notes,
    this.budgetId,
    this.goalId,
  }) : category = category.trim(),
       title = title.trim() {
    if (this.category.isEmpty ||
        this.title.isEmpty ||
        !validAmount(amount) ||
        !createdAt.isUtc ||
        !updatedAt.isUtc ||
        updatedAt.isBefore(createdAt)) {
      throw const FormatException('Invalid transaction.');
    }
  }

  final EntityId id;
  final TransactionType type;
  final Money amount;
  final LocalDate date;
  final String category;
  final String title;
  final String? notes;
  final EntityId? budgetId;
  final EntityId? goalId;
  final DateTime createdAt;
  final DateTime updatedAt;

  static bool validAmount(Money amount) =>
      amount.isPositive && amount.minorUnits <= 9007199254740991;

  static Money? parseAmount(String input, CurrencyCode currency) {
    try {
      final amount = Money.parseDecimal(input, currency);
      return validAmount(amount) ? amount : null;
    } on FormatException {
      return null;
    }
  }
}
