/// Timezone-free calendar date (`year`, `month`, `day`) with strict Gregorian
/// calendar validation and pure integer arithmetic.
final class LocalDate implements Comparable<LocalDate> {
  const LocalDate._(this.year, this.month, this.day);

  factory LocalDate(int year, int month, int day) {
    if (year < minYear || year > maxYear) {
      throw RangeError.range(year, minYear, maxYear, 'year');
    }
    final maxDay = daysInMonth(year, month);
    if (day < 1 || day > maxDay) {
      throw RangeError.range(day, 1, maxDay, 'day');
    }
    return LocalDate._(year, month, day);
  }

  /// Extracts the calendar date components from [dateTime] directly without
  /// applying any timezone conversion.
  factory LocalDate.fromDateTime(DateTime dateTime) {
    return LocalDate(dateTime.year, dateTime.month, dateTime.day);
  }

  /// Parses an ISO-8601 `yyyy-MM-dd` calendar date string.
  ///
  /// Throws a [FormatException] if the string does not match `yyyy-MM-dd` or
  /// represents an invalid calendar date (such as `2025-02-29`).
  factory LocalDate.parse(String iso) {
    final match = _isoPattern.firstMatch(iso);
    if (match == null) {
      throw FormatException('Expected ISO-8601 date yyyy-MM-dd.', iso);
    }
    final year = int.parse(match.group(1)!);
    final month = int.parse(match.group(2)!);
    final day = int.parse(match.group(3)!);

    try {
      return LocalDate(year, month, day);
    } on RangeError catch (error) {
      throw FormatException('Invalid calendar date: ${error.message}', iso);
    }
  }

  /// Deserializes a [LocalDate] from an ISO-8601 JSON string.
  factory LocalDate.fromJson(Object? json) {
    if (json is! String) {
      throw FormatException(
        'Expected a String for LocalDate, got ${json.runtimeType}.',
      );
    }
    return LocalDate.parse(json);
  }

  static const int minYear = 1;
  static const int maxYear = 9999;

  /// Earliest representable [LocalDate] (`0001-01-01`).
  static const LocalDate min = LocalDate._(minYear, 1, 1);

  /// Latest representable [LocalDate] (`9999-12-31`).
  static const LocalDate max = LocalDate._(maxYear, 12, 31);

  static final RegExp _isoPattern = RegExp(r'^(\d{4})-(\d{2})-(\d{2})$');

  final int year;
  final int month;
  final int day;

  /// Returns `true` if [year] is a Gregorian leap year.
  static bool isLeapYear(int year) {
    return (year % 4 == 0 && year % 100 != 0) || (year % 400 == 0);
  }

  /// Returns the number of calendar days in [month] (`1..12`) of [year].
  static int daysInMonth(int year, int month) {
    if (month < 1 || month > 12) {
      throw RangeError.range(month, 1, 12, 'month');
    }
    return switch (month) {
      1 || 3 || 5 || 7 || 8 || 10 || 12 => 31,
      4 || 6 || 9 || 11 => 30,
      2 => isLeapYear(year) ? 29 : 28,
      _ => throw RangeError.range(month, 1, 12, 'month'),
    };
  }

  /// Attempts to parse [iso], returning `null` if invalid.
  static LocalDate? tryParse(String iso) {
    try {
      return LocalDate.parse(iso);
    } on FormatException {
      return null;
    }
  }

  int get _epochDay => _daysFromCivil(year, month, day);

  /// Returns a new [LocalDate] shifted by [days] (positive, zero, or negative).
  LocalDate addDays(int days) {
    if (days == 0) {
      return this;
    }
    return _civilFromDays(_epochDay + days);
  }

  /// Returns a new [LocalDate] shifted by [months], clamping the day of month
  /// to the target month's length.
  ///
  /// When [anchorDay] (`1..31`) is provided, clamping uses [anchorDay] rather
  /// than `this.day`, allowing sequences like Jan 31 -> Feb 28 -> Mar 31.
  LocalDate addMonthsClamped(int months, {int? anchorDay}) {
    if (anchorDay != null && (anchorDay < 1 || anchorDay > 31)) {
      throw RangeError.range(anchorDay, 1, 31, 'anchorDay');
    }
    final totalMonths = year * 12 + (month - 1) + months;
    final targetYear = totalMonths >= 0
        ? totalMonths ~/ 12
        : -((-totalMonths + 11) ~/ 12);
    final targetMonth = totalMonths - targetYear * 12 + 1;
    final desiredDay = anchorDay ?? day;
    final maxDay = daysInMonth(targetYear, targetMonth);
    final clampedDay = desiredDay > maxDay ? maxDay : desiredDay;
    return LocalDate(targetYear, targetMonth, clampedDay);
  }

  /// Returns a new [LocalDate] shifted by [years], clamping Feb 29 to Feb 28
  /// on non-leap target years.
  LocalDate addYearsClamped(int years) {
    final targetYear = year + years;
    final maxDay = daysInMonth(targetYear, month);
    final clampedDay = day > maxDay ? maxDay : day;
    return LocalDate(targetYear, month, clampedDay);
  }

  /// Signed number of calendar days from `this` to [other].
  int daysUntil(LocalDate other) => other._epochDay - _epochDay;

  /// Returns `true` if `this` lies within the inclusive `[start, end]` range.
  bool isInInclusiveRange(LocalDate start, LocalDate end) {
    return compareTo(start) >= 0 && compareTo(end) <= 0;
  }

  /// Formats this date as ISO-8601 `yyyy-MM-dd`.
  String toIsoString() {
    final y = year.toString().padLeft(4, '0');
    final m = month.toString().padLeft(2, '0');
    final d = day.toString().padLeft(2, '0');
    return '$y-$m-$d';
  }

  /// Serializes this date to ISO-8601 `yyyy-MM-dd`.
  String toJson() => toIsoString();

  @override
  int compareTo(LocalDate other) {
    final yearCmp = year.compareTo(other.year);
    if (yearCmp != 0) {
      return yearCmp;
    }
    final monthCmp = month.compareTo(other.month);
    if (monthCmp != 0) {
      return monthCmp;
    }
    return day.compareTo(other.day);
  }

  bool operator <(LocalDate other) => compareTo(other) < 0;
  bool operator <=(LocalDate other) => compareTo(other) <= 0;
  bool operator >(LocalDate other) => compareTo(other) > 0;
  bool operator >=(LocalDate other) => compareTo(other) >= 0;

  @override
  bool operator ==(Object other) =>
      identical(this, other) ||
      other is LocalDate &&
          other.year == year &&
          other.month == month &&
          other.day == day;

  @override
  int get hashCode => Object.hash(year, month, day);

  @override
  String toString() => toIsoString();

  // Howard Hinnant's proleptic Gregorian civil-to-days algorithm.
  static int _daysFromCivil(int y, int m, int d) {
    final yr = m <= 2 ? y - 1 : y;
    final era = yr >= 0 ? yr ~/ 400 : (yr - 399) ~/ 400;
    final yoe = yr - era * 400;
    final doy = (153 * (m + (m > 2 ? -3 : 9)) + 2) ~/ 5 + d - 1;
    final doe = yoe * 365 + yoe ~/ 4 - yoe ~/ 100 + doy;
    return era * 146097 + doe - 719468;
  }

  static LocalDate _civilFromDays(int z) {
    final shifted = z + 719468;
    final era = shifted >= 0 ? shifted ~/ 146097 : (shifted - 146096) ~/ 146097;
    final doe = shifted - era * 146097;
    final yoe = (doe - doe ~/ 1460 + doe ~/ 36524 - doe ~/ 146096) ~/ 365;
    final y = yoe + era * 400;
    final doy = doe - (365 * yoe + yoe ~/ 4 - yoe ~/ 100);
    final mp = (5 * doy + 2) ~/ 153;
    final d = doy - (153 * mp + 2) ~/ 5 + 1;
    final m = mp + (mp < 10 ? 3 : -9);
    return LocalDate(y + (m <= 2 ? 1 : 0), m, d);
  }
}
