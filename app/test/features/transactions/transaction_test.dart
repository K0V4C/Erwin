import 'package:erwin/core/domain/domain.dart';
import 'package:erwin/features/transactions/domain/transaction.dart';
import 'package:erwin/features/transactions/domain/transaction_filter.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  test('exact positive amounts within the web integer boundary', () {
    expect(
      Transaction.parseAmount('12.34', CurrencyCode.eur)?.minorUnits,
      1234,
    );
    expect(
      Transaction.parseAmount('1.005', CurrencyCode('KWD'))?.minorUnits,
      1005,
    );
    expect(
      Transaction.parseAmount(
        '90071992547409.91',
        CurrencyCode.eur,
      )?.minorUnits,
      9007199254740991,
    );
    expect(Transaction.parseAmount('1.0', CurrencyCode('JPY')), isNull);
    for (final text in [
      '',
      '-1',
      '0',
      '1e2',
      '1.',
      '1.001',
      '90071992547409.92',
      '9999999999999999999999',
      '${'0' * 100}1',
    ]) {
      expect(
        Transaction.parseAmount(text, CurrencyCode.eur),
        isNull,
        reason: text,
      );
    }
  });
  final dates = [
    '2023-12-31',
    '2024-01-01',
    '2024-01-31',
    '2024-02-28',
    '2024-02-29',
    '2024-03-01',
    '2024-12-31',
    '2025-01-01',
  ];
  final rows = [
    for (final (i, date) in dates.indexed)
      Transaction(
        id: EntityId.generate(),
        type: i == 3 ? TransactionType.income : TransactionType.expense,
        amount: Money.fromMinorUnits(
          10 - i,
          i.isEven ? CurrencyCode.eur : CurrencyCode('JPY'),
        ),
        date: LocalDate.parse(date),
        category: i == 2 ? 'Travel' : 'Food',
        title: 'Item $i',
        createdAt: DateTime.utc(2026),
        updatedAt: DateTime.utc(2026),
      ),
  ];
  void check(
    TransactionFilter filter,
    List<int> indexes, {
    TransactionSort sort = TransactionSort.date,
    bool ascending = false,
  }) {
    expect(
      filter.apply(rows, sort: sort, ascending: ascending).map((r) => r.id),
      indexes.map((i) => rows[i].id),
    );
  }

  test('calendar boundaries, intersections and inclusive ranges', () {
    final leap = rows[4].date;
    check(
      TransactionFilter(
        period: DateFilter.month,
        range: MonthlyInterval().periodContaining(leap),
      ),
      [4, 3],
    );
    check(
      TransactionFilter(
        period: DateFilter.year,
        range: YearlyInterval().periodContaining(leap),
      ),
      [6, 5, 4, 3, 2, 1],
    );
    check(
      TransactionFilter(
        period: DateFilter.custom,
        range: CustomFixedInterval(leap, leap).range,
      ),
      [4],
    );
    check(
      TransactionFilter(
        period: DateFilter.custom,
        range: CustomFixedInterval(rows[2].date, rows[5].date).range,
        category: 'Food',
        type: TransactionType.expense,
      ),
      [5, 4],
    );
    expect(() => CustomFixedInterval(leap, rows[2].date), throwsArgumentError);
  });
  test('amount sorts currency first then exact units', () {
    check(
      const TransactionFilter(),
      [6, 4, 2, 0, 7, 5, 3, 1],
      sort: TransactionSort.amount,
      ascending: true,
    );
    check(const TransactionFilter(), [
      1,
      3,
      5,
      7,
      0,
      2,
      4,
      6,
    ], sort: TransactionSort.amount);
  });
}
