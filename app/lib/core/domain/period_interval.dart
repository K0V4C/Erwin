import 'local_date.dart';
import 'money.dart';

/// Inclusive calendar period `[start, end]`.
final class PeriodRange {
  PeriodRange({required this.start, required this.end}) {
    if (end < start) {
      throw ArgumentError(
        'PeriodRange end ($end) cannot be before start ($start).',
      );
    }
  }

  /// First inclusive date of the period.
  final LocalDate start;

  /// Last inclusive date of the period.
  final LocalDate end;

  /// Inclusive number of calendar days in this period (`>= 1`).
  int get dayCount => start.daysUntil(end) + 1;

  /// Returns `true` if [date] falls within `[start, end]` inclusively.
  bool contains(LocalDate date) => date.isInInclusiveRange(start, end);

  /// Returns `true` if [dateTime]'s local calendar date component falls within
  /// `[start, end]` inclusively, without applying any timezone shift.
  bool containsDateTime(DateTime dateTime) {
    return contains(LocalDate.fromDateTime(dateTime));
  }

  @override
  bool operator ==(Object other) =>
      identical(this, other) ||
      other is PeriodRange && other.start == start && other.end == end;

  @override
  int get hashCode => Object.hash(start, end);

  @override
  String toString() => '[${start.toIsoString()}..${end.toIsoString()}]';
}

/// Sealed hierarchy defining how calendar periods are partitioned and stepped.
sealed class PeriodInterval {
  const PeriodInterval();

  /// Returns the [PeriodRange] containing [date].
  PeriodRange periodContaining(LocalDate date);

  /// Returns the period immediately following [current].
  PeriodRange nextPeriod(PeriodRange current);

  /// Returns the period immediately preceding [current].
  PeriodRange previousPeriod(PeriodRange current);
}

/// Recurring monthly interval anchored to [anchorDay] (`1..31`), clamping to
/// month-end when a month has fewer days (e.g. Jan 31 -> Feb 28/29 -> Mar 31).
final class MonthlyInterval extends PeriodInterval {
  MonthlyInterval({this.anchorDay = 1}) {
    if (anchorDay < 1 || anchorDay > 31) {
      throw RangeError.range(anchorDay, 1, 31, 'anchorDay');
    }
  }

  final int anchorDay;

  LocalDate _startForMonth(int year, int month) {
    final maxDay = LocalDate.daysInMonth(year, month);
    final day = anchorDay > maxDay ? maxDay : anchorDay;
    return LocalDate(year, month, day);
  }

  LocalDate _nextMonthStart(int year, int month) {
    return month == 12
        ? _startForMonth(year + 1, 1)
        : _startForMonth(year, month + 1);
  }

  LocalDate _previousMonthStart(int year, int month) {
    return month == 1
        ? _startForMonth(year - 1, 12)
        : _startForMonth(year, month - 1);
  }

  @override
  PeriodRange periodContaining(LocalDate date) {
    final currentMonthStart = _startForMonth(date.year, date.month);
    if (date >= currentMonthStart) {
      final nextStart = _nextMonthStart(date.year, date.month);
      return PeriodRange(start: currentMonthStart, end: nextStart.addDays(-1));
    }
    final prevStart = _previousMonthStart(date.year, date.month);
    return PeriodRange(start: prevStart, end: currentMonthStart.addDays(-1));
  }

  @override
  PeriodRange nextPeriod(PeriodRange current) {
    return periodContaining(current.end.addDays(1));
  }

  @override
  PeriodRange previousPeriod(PeriodRange current) {
    return periodContaining(current.start.addDays(-1));
  }

  @override
  bool operator ==(Object other) =>
      identical(this, other) ||
      other is MonthlyInterval && other.anchorDay == anchorDay;

  @override
  int get hashCode => anchorDay.hashCode;

  @override
  String toString() => 'MonthlyInterval(anchorDay: $anchorDay)';
}

/// Recurring yearly interval anchored to ([anchorMonth], [anchorDay]),
/// clamping Feb 29 to Feb 28 on non-leap years.
final class YearlyInterval extends PeriodInterval {
  YearlyInterval({this.anchorMonth = 1, this.anchorDay = 1}) {
    if (anchorMonth < 1 || anchorMonth > 12) {
      throw RangeError.range(anchorMonth, 1, 12, 'anchorMonth');
    }
    // Validate against a leap year so Feb 29 is permitted while Feb 30 / Apr 31
    // are rejected.
    final maxPossibleDay = LocalDate.daysInMonth(2000, anchorMonth);
    if (anchorDay < 1 || anchorDay > maxPossibleDay) {
      throw RangeError.range(anchorDay, 1, maxPossibleDay, 'anchorDay');
    }
  }

  final int anchorMonth;
  final int anchorDay;

  LocalDate _startForYear(int year) {
    final maxDay = LocalDate.daysInMonth(year, anchorMonth);
    final day = anchorDay > maxDay ? maxDay : anchorDay;
    return LocalDate(year, anchorMonth, day);
  }

  @override
  PeriodRange periodContaining(LocalDate date) {
    final thisYearStart = _startForYear(date.year);
    if (date >= thisYearStart) {
      final nextYearStart = _startForYear(date.year + 1);
      return PeriodRange(start: thisYearStart, end: nextYearStart.addDays(-1));
    }
    final prevYearStart = _startForYear(date.year - 1);
    return PeriodRange(start: prevYearStart, end: thisYearStart.addDays(-1));
  }

  @override
  PeriodRange nextPeriod(PeriodRange current) {
    return periodContaining(current.end.addDays(1));
  }

  @override
  PeriodRange previousPeriod(PeriodRange current) {
    return periodContaining(current.start.addDays(-1));
  }

  @override
  bool operator ==(Object other) =>
      identical(this, other) ||
      other is YearlyInterval &&
          other.anchorMonth == anchorMonth &&
          other.anchorDay == anchorDay;

  @override
  int get hashCode => Object.hash(anchorMonth, anchorDay);

  @override
  String toString() =>
      'YearlyInterval(anchorMonth: $anchorMonth, anchorDay: $anchorDay)';
}

/// Non-recurring fixed calendar interval `[start, end]`.
final class CustomFixedInterval extends PeriodInterval {
  CustomFixedInterval(LocalDate start, LocalDate end)
    : range = PeriodRange(start: start, end: end);

  final PeriodRange range;

  LocalDate get start => range.start;
  LocalDate get end => range.end;

  @override
  PeriodRange periodContaining(LocalDate date) {
    if (!range.contains(date)) {
      throw ArgumentError.value(
        date,
        'date',
        'Date $date is outside fixed interval $range.',
      );
    }
    return range;
  }

  @override
  PeriodRange nextPeriod(PeriodRange current) {
    throw UnsupportedError(
      'CustomFixedInterval does not recur and has no next period.',
    );
  }

  @override
  PeriodRange previousPeriod(PeriodRange current) {
    throw UnsupportedError(
      'CustomFixedInterval does not recur and has no previous period.',
    );
  }

  @override
  bool operator ==(Object other) =>
      identical(this, other) ||
      other is CustomFixedInterval && other.range == range;

  @override
  int get hashCode => range.hashCode;

  @override
  String toString() => 'CustomFixedInterval($start..$end)';
}

/// Recurring fixed-day-length interval (covers N-day and N-week periods)
/// anchored to [anchorStart].
final class CustomRecurringDaysInterval extends PeriodInterval {
  CustomRecurringDaysInterval(this.anchorStart, this.lengthDays) {
    if (lengthDays < 1) {
      throw ArgumentError.value(
        lengthDays,
        'lengthDays',
        'Must be at least 1 day.',
      );
    }
  }

  final LocalDate anchorStart;
  final int lengthDays;

  @override
  PeriodRange periodContaining(LocalDate date) {
    final offsetDays = anchorStart.daysUntil(date);
    final periodIndex = offsetDays >= 0
        ? offsetDays ~/ lengthDays
        : -((-offsetDays + lengthDays - 1) ~/ lengthDays);
    final periodStart = anchorStart.addDays(periodIndex * lengthDays);
    final periodEnd = periodStart.addDays(lengthDays - 1);
    return PeriodRange(start: periodStart, end: periodEnd);
  }

  @override
  PeriodRange nextPeriod(PeriodRange current) {
    return periodContaining(current.end.addDays(1));
  }

  @override
  PeriodRange previousPeriod(PeriodRange current) {
    return periodContaining(current.start.addDays(-1));
  }

  @override
  bool operator ==(Object other) =>
      identical(this, other) ||
      other is CustomRecurringDaysInterval &&
          other.anchorStart == anchorStart &&
          other.lengthDays == lengthDays;

  @override
  int get hashCode => Object.hash(anchorStart, lengthDays);

  @override
  String toString() =>
      'CustomRecurringDaysInterval(anchorStart: $anchorStart, '
      'lengthDays: $lengthDays)';
}

/// Recurring N-month interval anchored to [anchorStart] with anchor-day
/// month-end clamping.
final class CustomRecurringMonthsInterval extends PeriodInterval {
  CustomRecurringMonthsInterval(this.anchorStart, this.lengthMonths) {
    if (lengthMonths < 1) {
      throw ArgumentError.value(
        lengthMonths,
        'lengthMonths',
        'Must be at least 1 month.',
      );
    }
  }

  final LocalDate anchorStart;
  final int lengthMonths;

  LocalDate _startForIndex(int periodIndex) {
    return anchorStart.addMonthsClamped(
      periodIndex * lengthMonths,
      anchorDay: anchorStart.day,
    );
  }

  @override
  PeriodRange periodContaining(LocalDate date) {
    final monthDiff =
        (date.year - anchorStart.year) * 12 + (date.month - anchorStart.month);
    var index = monthDiff >= 0
        ? monthDiff ~/ lengthMonths
        : -((-monthDiff + lengthMonths - 1) ~/ lengthMonths);

    while (date < _startForIndex(index)) {
      index -= 1;
    }
    while (date >= _startForIndex(index + 1)) {
      index += 1;
    }

    final start = _startForIndex(index);
    final end = _startForIndex(index + 1).addDays(-1);
    return PeriodRange(start: start, end: end);
  }

  @override
  PeriodRange nextPeriod(PeriodRange current) {
    return periodContaining(current.end.addDays(1));
  }

  @override
  PeriodRange previousPeriod(PeriodRange current) {
    return periodContaining(current.start.addDays(-1));
  }

  @override
  bool operator ==(Object other) =>
      identical(this, other) ||
      other is CustomRecurringMonthsInterval &&
          other.anchorStart == anchorStart &&
          other.lengthMonths == lengthMonths;

  @override
  int get hashCode => Object.hash(anchorStart, lengthMonths);

  @override
  String toString() =>
      'CustomRecurringMonthsInterval(anchorStart: $anchorStart, '
      'lengthMonths: $lengthMonths)';
}

/// Policy controlling how unspent surplus or overspent deficit from a previous
/// budget period affects the next period's effective budget.
enum CarryOverPolicy { none, carrySurplusOnly, carrySurplusAndDeficit }

/// Computes the effective budget for a period after applying a
/// [CarryOverPolicy].
final class CarryOverCalculator {
  const CarryOverCalculator._();

  /// Computes `{effectiveBudget, carriedAmount}` from [baseBudget] and
  /// [previousPeriodNet] under [policy].
  ///
  /// Throws [CurrencyMismatchException] if [baseBudget] and
  /// [previousPeriodNet] do not share the same [CurrencyCode].
  static ({Money effectiveBudget, Money carriedAmount}) computeEffectiveBudget({
    required Money baseBudget,
    required Money previousPeriodNet,
    required CarryOverPolicy policy,
  }) {
    if (baseBudget.currency != previousPeriodNet.currency) {
      throw CurrencyMismatchException(
        expected: baseBudget.currency,
        actual: previousPeriodNet.currency,
        operation: 'computeEffectiveBudget',
      );
    }

    final zero = Money.zero(baseBudget.currency);
    final carriedAmount = switch (policy) {
      CarryOverPolicy.none => zero,
      CarryOverPolicy.carrySurplusOnly =>
        previousPeriodNet.isPositive ? previousPeriodNet : zero,
      CarryOverPolicy.carrySurplusAndDeficit => previousPeriodNet,
    };

    return (
      effectiveBudget: baseBudget + carriedAmount,
      carriedAmount: carriedAmount,
    );
  }
}
