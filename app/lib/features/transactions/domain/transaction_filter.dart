import 'package:erwin/core/domain/domain.dart';

import 'transaction.dart';

enum TransactionSort { date, title, category, type, amount }

enum DateFilter { all, month, year, custom }

final class TransactionFilter {
  const TransactionFilter({
    this.period = DateFilter.all,
    this.range,
    this.category,
    this.type,
  });
  final DateFilter period;
  final PeriodRange? range;
  final String? category;
  final TransactionType? type;

  bool matches(Transaction row) =>
      (range == null || range!.contains(row.date)) &&
      (category == null || row.category == category) &&
      (type == null || row.type == type);
  List<Transaction> apply(
    Iterable<Transaction> rows, {
    TransactionSort sort = TransactionSort.date,
    bool ascending = false,
  }) {
    final result = rows.where(matches).toList();
    result.sort((a, b) {
      final order = switch (sort) {
        TransactionSort.date => a.date.compareTo(b.date),
        TransactionSort.title => a.title.compareTo(b.title),
        TransactionSort.category => a.category.compareTo(b.category),
        TransactionSort.type => a.type.name.compareTo(b.type.name),
        TransactionSort.amount =>
          a.amount.currency == b.amount.currency
              ? a.amount.compareTo(b.amount)
              : a.amount.currency.compareTo(b.amount.currency),
      };
      if (order == 0) return a.id.compareTo(b.id);
      return ascending ? order : -order;
    });
    return result;
  }
}
