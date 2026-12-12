import 'dart:math' as math;

import 'package:erwin/core/domain/currency.dart';
import 'package:erwin/core/domain/local_date.dart';
import 'package:erwin/core/domain/money.dart';
import 'package:erwin/core/domain/period_interval.dart';
import 'package:intl/date_symbol_data_local.dart';
import 'package:intl/intl.dart';
import 'package:intl/number_symbols.dart';

/// Pure, integer-safe locale formatting service for currencies, numbers,
/// percentages, dates, periods, and clock times.
final class FormatService {
  FormatService({required String intlLocale, this.use24HourClockOverride})
    : intlLocale = normalizeIntlLocale(intlLocale);

  static const List<String> _supportedIntlLocales = <String>[
    'en_US',
    'en_GB',
    'sr',
    'sr_Latn',
  ];

  static const String _nbsp = '\u00A0';
  static const String _narrowNbsp = '\u202F';

  static bool _isInitialized = false;
  static Future<void>? _initializationFuture;

  final String intlLocale;
  final bool? use24HourClockOverride;

  bool get _isEnglish => intlLocale == 'en_US' || intlLocale == 'en_GB';

  /// Idempotently initializes `intl` date formatting tables for all shipped
  /// Phase A locales.
  static Future<void> ensureInitialized() {
    if (_isInitialized) {
      return Future<void>.value();
    }
    final Future<void>? existing = _initializationFuture;
    if (existing != null) {
      return existing;
    }
    final Future<void> init =
        Future.wait<void>(<Future<void>>[
          for (final String locale in _supportedIntlLocales)
            initializeDateFormatting(locale),
        ]).then((_) {
          _isInitialized = true;
        });
    _initializationFuture = init.catchError((Object error, StackTrace stack) {
      _initializationFuture = null;
      Error.throwWithStackTrace(error, stack);
    });
    return _initializationFuture!;
  }

  /// Normalizes any BCP-47 or underscore locale string into one of Erwin's
  /// verified Phase A `intl` locale keys (`en_US`, `en_GB`, `sr`, `sr_Latn`).
  static String normalizeIntlLocale(String raw) {
    final String cleaned = raw.trim().replaceAll('-', '_');
    if (cleaned.isEmpty) {
      return 'en_US';
    }
    final List<String> parts = cleaned.split('_');
    final String language = parts.first.toLowerCase();

    if (language == 'sr') {
      final bool isLatin = parts
          .skip(1)
          .any((String subtag) => subtag.toLowerCase() == 'latn');
      return isLatin ? 'sr_Latn' : 'sr';
    }

    if (language == 'en') {
      final bool isGb = parts
          .skip(1)
          .any((String subtag) => subtag.toUpperCase() == 'GB');
      return isGb ? 'en_GB' : 'en_US';
    }

    return 'en_US';
  }

  /// Formats fiat [money] using exact `BigInt` integer minor-unit splitting
  /// (never converting `minorUnits` to `double`).
  String formatMoney(Money money, {bool compactWhole = false}) {
    final NumberSymbols symbols = NumberFormat.decimalPattern(intlLocale)
        .symbols;
    final int digits = money.currency.minorUnitDigits;
    final BigInt absMinor = BigInt.from(money.minorUnits).abs();
    final BigInt factor = BigInt.from(money.currency.minorUnitFactor);
    final BigInt whole = digits == 0 ? absMinor : absMinor ~/ factor;
    final BigInt remainder = digits == 0 ? BigInt.zero : absMinor % factor;
    final bool showFraction =
        digits > 0 && !(compactWhole && remainder == BigInt.zero);

    final String groupedWhole = _groupDigits(
      whole.toString(),
      symbols.GROUP_SEP,
    );
    final String numberPart = showFraction
        ? '$groupedWhole${symbols.DECIMAL_SEP}'
              '${remainder.toString().padLeft(digits, '0')}'
        : groupedWhole;

    final String sign = money.minorUnits < 0 ? symbols.MINUS_SIGN : '';
    final String symbol = _currencySymbol(money.currency);

    if (_isEnglish) {
      if (_isSingleGlyphPrefix(symbol)) {
        return '$sign$symbol$numberPart';
      }
      return '$sign$symbol$_nbsp$numberPart';
    }

    return '$sign$numberPart$_nbsp$symbol';
  }

  String formatInteger(int value) {
    return NumberFormat.decimalPattern(intlLocale).format(value);
  }

  String formatDecimal(
    num value, {
    int minFractionDigits = 0,
    int maxFractionDigits = 2,
  }) {
    if (minFractionDigits < 0) {
      throw ArgumentError.value(
        minFractionDigits,
        'minFractionDigits',
        'Must be non-negative.',
      );
    }
    if (maxFractionDigits < minFractionDigits) {
      throw ArgumentError.value(
        maxFractionDigits,
        'maxFractionDigits',
        'Must be >= minFractionDigits ($minFractionDigits).',
      );
    }
    final num normalized = value == 0 ? 0.0 : value;
    final NumberFormat formatter = NumberFormat.decimalPattern(intlLocale)
      ..minimumFractionDigits = minFractionDigits
      ..maximumFractionDigits = maxFractionDigits;
    return formatter.format(normalized);
  }

  String formatPercentage(
    double ratio, {
    int decimalDigits = 1,
    bool includeSign = false,
  }) {
    if (decimalDigits < 0) {
      throw ArgumentError.value(
        decimalDigits,
        'decimalDigits',
        'Must be non-negative.',
      );
    }
    double percent = ratio * 100.0;
    final double roundingThreshold = 0.5 * math.pow(10, -decimalDigits);
    if (percent == 0.0 || percent.abs() < roundingThreshold) {
      percent = 0.0;
    }
    final String formatted = formatDecimal(
      percent,
      minFractionDigits: decimalDigits,
      maxFractionDigits: decimalDigits,
    );
    final String plusPrefix = includeSign && ratio > 0 ? '+' : '';
    return '$plusPrefix$formatted%';
  }

  /// Compact tabular date: `MM/dd/yyyy` (`en_US`), `dd/MM/yyyy` (`en_GB`),
  /// `dd.MM.yyyy.` (`sr`, `sr_Latn`).
  String formatDate(LocalDate date) {
    final String y = date.year.toString().padLeft(4, '0');
    final String m = date.month.toString().padLeft(2, '0');
    final String d = date.day.toString().padLeft(2, '0');
    return switch (intlLocale) {
      'en_US' => '$m/$d/$y',
      'en_GB' => '$d/$m/$y',
      _ => '$d.$m.$y.',
    };
  }

  String formatMediumDate(LocalDate date) {
    try {
      return DateFormat.yMMMd(intlLocale)
          .format(DateTime.utc(date.year, date.month, date.day));
    } catch (_) {
      return formatDate(date);
    }
  }

  String formatMonthYear(LocalDate date) {
    try {
      return DateFormat.yMMMM(intlLocale)
          .format(DateTime.utc(date.year, date.month, date.day));
    } catch (_) {
      return formatDate(date);
    }
  }

  String formatPeriod(PeriodRange range) {
    if (range.start == range.end) {
      return formatDate(range.start);
    }
    final bool isFullMonth =
        range.start.year == range.end.year &&
        range.start.month == range.end.month &&
        range.start.day == 1 &&
        range.end.day ==
            LocalDate.daysInMonth(range.start.year, range.start.month);
    if (isFullMonth) {
      return formatMonthYear(range.start);
    }
    final bool isFullYear =
        range.start.year == range.end.year &&
        range.start.month == 1 &&
        range.start.day == 1 &&
        range.end.month == 12 &&
        range.end.day == 31;
    if (isFullYear) {
      return '${range.start.year}';
    }
    return '${formatDate(range.start)} – ${formatDate(range.end)}';
  }

  /// Formats clock time honoring precedence:
  /// `use24HourClockOverride` > OS `alwaysUse24HourFormat == true` > locale default.
  String formatTime(DateTime dateTime, {bool? alwaysUse24HourFormat}) {
    final bool use24h =
        use24HourClockOverride ??
        (alwaysUse24HourFormat == true || intlLocale != 'en_US');
    if (use24h) {
      final String hour = dateTime.hour.toString().padLeft(2, '0');
      final String minute = dateTime.minute.toString().padLeft(2, '0');
      return '$hour:$minute';
    }
    try {
      return DateFormat.jm('en_US').format(dateTime);
    } catch (_) {
      final int hour12 = dateTime.hour % 12 == 0 ? 12 : dateTime.hour % 12;
      final String minute = dateTime.minute.toString().padLeft(2, '0');
      final String period = dateTime.hour < 12 ? 'AM' : 'PM';
      return '$hour12:$minute$_narrowNbsp$period';
    }
  }

  String formatDateTime(DateTime dateTime, {bool? alwaysUse24HourFormat}) {
    final String datePart = formatDate(LocalDate.fromDateTime(dateTime));
    final String timePart = formatTime(
      dateTime,
      alwaysUse24HourFormat: alwaysUse24HourFormat,
    );
    return '$datePart, $timePart';
  }

  String _currencySymbol(CurrencyCode currency) {
    return switch (currency.code) {
      'EUR' => '€',
      'RSD' => intlLocale == 'sr' ? 'РСД' : 'RSD',
      'USD' => _isEnglish ? r'$' : 'USD',
      'GBP' => _isEnglish ? '£' : 'GBP',
      _ => currency.code,
    };
  }

  static bool _isSingleGlyphPrefix(String symbol) {
    return symbol == '€' || symbol == r'$' || symbol == '£';
  }

  static String _groupDigits(String digits, String groupSeparator) {
    if (digits.length <= 3 || groupSeparator.isEmpty) {
      return digits;
    }
    final StringBuffer buffer = StringBuffer();
    final int firstGroupLength = digits.length % 3;
    int index = 0;
    if (firstGroupLength > 0) {
      buffer.write(digits.substring(0, firstGroupLength));
      index = firstGroupLength;
    }
    while (index < digits.length) {
      if (buffer.isNotEmpty) {
        buffer.write(groupSeparator);
      }
      buffer.write(digits.substring(index, index + 3));
      index += 3;
    }
    return buffer.toString();
  }
}
