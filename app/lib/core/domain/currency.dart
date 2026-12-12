/// Validated ISO-4217 currency code value object with minor-unit precision.
final class CurrencyCode implements Comparable<CurrencyCode> {
  const CurrencyCode._(this.code, this.minorUnitDigits);

  /// Creates a validated [CurrencyCode] from an uppercase 3-letter ISO-4217
  /// [code] and optional [minorUnitDigits] (0..4).
  ///
  /// When [minorUnitDigits] is omitted, built-in currencies use their standard
  /// ISO-4217 precision and unknown valid 3-letter codes default to 2.
  factory CurrencyCode(String code, {int? minorUnitDigits}) {
    if (!_strictCodePattern.hasMatch(code)) {
      throw FormatException(
        'Currency code must be exactly 3 uppercase ASCII letters.',
        code,
      );
    }
    if (minorUnitDigits != null) {
      _validateMinorUnitDigits(minorUnitDigits);
      final known = builtInByCode[code];
      if (known != null && known.minorUnitDigits == minorUnitDigits) {
        return known;
      }
      return CurrencyCode._(code, minorUnitDigits);
    }
    return builtInByCode[code] ?? CurrencyCode._(code, defaultMinorUnitDigits);
  }

  /// Parses [input] by trimming whitespace and uppercasing before validating
  /// it as a 3-letter ISO-4217 code.
  factory CurrencyCode.parse(String input, {int? minorUnitDigits}) {
    final normalized = input.trim().toUpperCase();
    if (!_strictCodePattern.hasMatch(normalized)) {
      throw FormatException('Invalid ISO-4217 currency code.', input);
    }
    return CurrencyCode(normalized, minorUnitDigits: minorUnitDigits);
  }

  /// Deserializes a [CurrencyCode] from a JSON string.
  factory CurrencyCode.fromJson(Object? json) {
    if (json is! String) {
      throw FormatException(
        'Expected a String for CurrencyCode, got ${json.runtimeType}.',
      );
    }
    return CurrencyCode.parse(json);
  }

  /// Minimum supported number of minor unit decimal digits.
  static const int minMinorUnitDigits = 0;

  /// Maximum supported number of minor unit decimal digits.
  static const int maxMinorUnitDigits = 4;

  /// Default minor unit digits for currencies not in [builtInByCode].
  static const int defaultMinorUnitDigits = 2;

  static final RegExp _strictCodePattern = RegExp(r'^[A-Z]{3}$');

  static const CurrencyCode rsd = CurrencyCode._('RSD', 2);
  static const CurrencyCode eur = CurrencyCode._('EUR', 2);
  static const CurrencyCode usd = CurrencyCode._('USD', 2);
  static const CurrencyCode bam = CurrencyCode._('BAM', 2);
  static const CurrencyCode mkd = CurrencyCode._('MKD', 2);
  static const CurrencyCode bgn = CurrencyCode._('BGN', 2);
  static const CurrencyCode all = CurrencyCode._('ALL', 2);
  static const CurrencyCode ron = CurrencyCode._('RON', 2);
  static const CurrencyCode chf = CurrencyCode._('CHF', 2);
  static const CurrencyCode gbp = CurrencyCode._('GBP', 2);
  static const CurrencyCode jpy = CurrencyCode._('JPY', 0);
  static const CurrencyCode kwd = CurrencyCode._('KWD', 3);

  /// Built-in currencies indexed by uppercase ISO-4217 code.
  static const Map<String, CurrencyCode> builtInByCode = <String, CurrencyCode>{
    'RSD': rsd,
    'EUR': eur,
    'USD': usd,
    'BAM': bam,
    'MKD': mkd,
    'BGN': bgn,
    'ALL': all,
    'RON': ron,
    'CHF': chf,
    'GBP': gbp,
    'JPY': jpy,
    'KWD': kwd,
  };

  /// All built-in [CurrencyCode] constants.
  static const List<CurrencyCode> builtIn = <CurrencyCode>[
    rsd,
    eur,
    usd,
    bam,
    mkd,
    bgn,
    all,
    ron,
    chf,
    gbp,
    jpy,
    kwd,
  ];

  /// Three-letter uppercase ISO-4217 currency code.
  final String code;

  /// Number of minor unit decimal places (0..4).
  final int minorUnitDigits;

  /// Integer scaling factor (`10^minorUnitDigits`) for major-to-minor
  /// conversion.
  int get minorUnitFactor => switch (minorUnitDigits) {
    0 => 1,
    1 => 10,
    2 => 100,
    3 => 1000,
    4 => 10000,
    _ => throw StateError('Unsupported minorUnitDigits: $minorUnitDigits'),
  };

  /// Looks up a built-in currency by [code] (case-insensitive after trimming).
  static CurrencyCode? lookup(String code) {
    return builtInByCode[code.trim().toUpperCase()];
  }

  /// Attempts to parse [input] into a [CurrencyCode], returning `null` if
  /// invalid.
  static CurrencyCode? tryParse(String input, {int? minorUnitDigits}) {
    try {
      return CurrencyCode.parse(input, minorUnitDigits: minorUnitDigits);
    } on FormatException {
      return null;
    } on ArgumentError {
      return null;
    }
  }

  static void _validateMinorUnitDigits(int digits) {
    if (digits < minMinorUnitDigits || digits > maxMinorUnitDigits) {
      throw RangeError.range(
        digits,
        minMinorUnitDigits,
        maxMinorUnitDigits,
        'minorUnitDigits',
      );
    }
  }

  /// Serializes to the canonical 3-letter ISO-4217 code string.
  String toJson() => code;

  @override
  int compareTo(CurrencyCode other) => code.compareTo(other.code);

  @override
  bool operator ==(Object other) =>
      identical(this, other) ||
      other is CurrencyCode &&
          other.code == code &&
          other.minorUnitDigits == minorUnitDigits;

  @override
  int get hashCode => Object.hash(code, minorUnitDigits);

  @override
  String toString() => code;
}
