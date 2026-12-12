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

  /// Returns `true` if [dateTime]'s supplied wall-clock calendar date fields
  /// (`year`, `month`, `day`) fall within `[start, end]` inclusively.
  ///
  /// Note: This reads the supplied [DateTime]'s wall-clock fields directly and
  /// does not inspect or recover an original UTC offset. Because Dart's
  /// `DateTime.parse` normalizes offset-bearing ISO strings to UTC, callers
  /// should resolve the intended attribution date and call [contains] with a
  /// [LocalDate] when the original local calendar day matters.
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

  /// Returns the [PeriodRange] containing [date], intersected with
  /// `[LocalDate.min, LocalDate.max]` for recurring intervals.
  PeriodRange periodContaining(LocalDate date);

  /// Returns the period immediately following [current].
  ///
  /// Throws a [RangeError] if stepping forward would exceed [LocalDate.max],
  /// or an [UnsupportedError] for non-recurring intervals.
  PeriodRange nextPeriod(PeriodRange current);

  /// Returns the period immediately preceding [current].
  ///
  /// Throws a [RangeError] if stepping backward would precede [LocalDate.min],
  /// or an [UnsupportedError] for non-recurring intervals.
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

  LocalDate? _nextMonthStart(int year, int month) {
    if (month == 12) {
      if (year >= LocalDate.maxYear) {
        return null;
      }
      return _startForMonth(year + 1, 1);
    }
    return _startForMonth(year, month + 1);
  }

  LocalDate? _previousMonthStart(int year, int month) {
    if (month == 1) {
      if (year <= LocalDate.minYear) {
        return null;
      }
      return _startForMonth(year - 1, 12);
    }
    return _startForMonth(year, month - 1);
  }

  @override
  PeriodRange periodContaining(LocalDate date) {
    final currentMonthStart = _startForMonth(date.year, date.month);
    if (date >= currentMonthStart) {
      final nextStart = _nextMonthStart(date.year, date.month);
      return PeriodRange(
        start: currentMonthStart,
        end: nextStart == null ? LocalDate.max : nextStart.addDays(-1),
      );
    }
    final prevStart = _previousMonthStart(date.year, date.month);
    return PeriodRange(
      start: prevStart ?? LocalDate.min,
      end: currentMonthStart.addDays(-1),
    );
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
      final end = date.year >= LocalDate.maxYear
          ? LocalDate.max
          : _startForYear(date.year + 1).addDays(-1);
      return PeriodRange(start: thisYearStart, end: end);
    }
    final start = date.year <= LocalDate.minYear
        ? LocalDate.min
        : _startForYear(date.year - 1);
    return PeriodRange(start: start, end: thisYearStart.addDays(-1));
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

/// Overflow-safe mathematical floor division `floor(dividend / divisor)` for
/// positive [divisor].
BigInt _floorDiv(BigInt dividend, BigInt divisor) {
  assert(divisor > BigInt.zero);
  if (dividend >= BigInt.zero) {
    return dividend ~/ divisor;
  }
  return -((-dividend + divisor - BigInt.one) ~/ divisor);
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
    final minOffset = BigInt.from(anchorStart.daysUntil(LocalDate.min));
    final maxOffset = BigInt.from(anchorStart.daysUntil(LocalDate.max));
    final offsetDays = BigInt.from(anchorStart.daysUntil(date));
    final length = BigInt.from(lengthDays);
    final periodIndex = _floorDiv(offsetDays, length);
    final rawStartOffset = periodIndex * length;
    final rawEndOffset = rawStartOffset + length - BigInt.one;
    final clampedStartOffset = rawStartOffset < minOffset
        ? minOffset
        : rawStartOffset;
    final clampedEndOffset = rawEndOffset > maxOffset
        ? maxOffset
        : rawEndOffset;
    return PeriodRange(
      start: anchorStart.addDays(clampedStartOffset.toInt()),
      end: anchorStart.addDays(clampedEndOffset.toInt()),
    );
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

  static final BigInt _monthsPerYear = BigInt.from(12);
  static final BigInt _gregorianCycleYears = BigInt.from(400);
  static final BigInt _minYear = BigInt.from(LocalDate.minYear);
  static final BigInt _maxYear = BigInt.from(LocalDate.maxYear);

  final LocalDate anchorStart;
  final int lengthMonths;

  ({BigInt year, int month, int day}) _rawStartForIndex(BigInt periodIndex) {
    final anchorMonths = BigInt.from(
      anchorStart.year * 12 + (anchorStart.month - 1),
    );
    final totalMonths = anchorMonths + periodIndex * BigInt.from(lengthMonths);
    final targetYear = _floorDiv(totalMonths, _monthsPerYear);
    final targetMonth = (totalMonths - targetYear * _monthsPerYear).toInt() + 1;
    final maxDay = LocalDate.daysInMonth(
      (targetYear % _gregorianCycleYears).toInt(),
      targetMonth,
    );
    final clampedDay = anchorStart.day > maxDay ? maxDay : anchorStart.day;
    return (year: targetYear, month: targetMonth, day: clampedDay);
  }

  static int _compareDateToRaw(
    LocalDate date,
    ({BigInt year, int month, int day}) raw,
  ) {
    final yearCmp = BigInt.from(date.year).compareTo(raw.year);
    if (yearCmp != 0) {
      return yearCmp;
    }
    final monthCmp = date.month.compareTo(raw.month);
    if (monthCmp != 0) {
      return monthCmp;
    }
    return date.day.compareTo(raw.day);
  }

  @override
  PeriodRange periodContaining(LocalDate date) {
    final monthDiff = BigInt.from(
      (date.year - anchorStart.year) * 12 + (date.month - anchorStart.month),
    );
    var index = _floorDiv(monthDiff, BigInt.from(lengthMonths));

    while (_compareDateToRaw(date, _rawStartForIndex(index)) < 0) {
      index -= BigInt.one;
    }
    while (_compareDateToRaw(date, _rawStartForIndex(index + BigInt.one)) >=
        0) {
      index += BigInt.one;
    }

    final rawStart = _rawStartForIndex(index);
    final rawNext = _rawStartForIndex(index + BigInt.one);
    final start = rawStart.year < _minYear
        ? LocalDate.min
        : LocalDate(rawStart.year.toInt(), rawStart.month, rawStart.day);
    final end = rawNext.year > _maxYear
        ? LocalDate.max
        : LocalDate(
            rawNext.year.toInt(),
            rawNext.month,
            rawNext.day,
          ).addDays(-1);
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
