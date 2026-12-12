/// Validated ISO-4217 currency code value object with authoritative minor-unit
/// precision.
final class CurrencyCode implements Comparable<CurrencyCode> {
  const CurrencyCode._(this.code, this.minorUnitDigits);

  /// Creates a validated [CurrencyCode] from an uppercase 3-letter ISO-4217
  /// [code].
  ///
  /// Every supported ISO-4217 code resolves to a single authoritative minor-unit
  /// scale. Throws a [FormatException] if [code] is malformed or not a supported
  /// ISO-4217 currency code. If [minorUnitDigits] is supplied, it must lie in
  /// `0..4` (otherwise throws [RangeError]) and must match the authoritative
  /// ISO-4217 scale for [code] (otherwise throws [ArgumentError]).
  factory CurrencyCode(String code, {int? minorUnitDigits}) {
    if (!_strictCodePattern.hasMatch(code)) {
      throw FormatException(
        'Currency code must be exactly 3 uppercase ASCII letters.',
        code,
      );
    }
    final known = supportedByCode[code];
    if (known == null) {
      throw FormatException(
        'Unsupported or unknown ISO-4217 currency code.',
        code,
      );
    }
    if (minorUnitDigits != null) {
      _validateMinorUnitDigits(minorUnitDigits);
      if (minorUnitDigits != known.minorUnitDigits) {
        throw ArgumentError.value(
          minorUnitDigits,
          'minorUnitDigits',
          'Conflicting minorUnitDigits for ${known.code}: '
              'expected ${known.minorUnitDigits}, got $minorUnitDigits.',
        );
      }
    }
    return known;
  }

  /// Parses [input] by trimming whitespace and uppercasing before resolving it
  /// against the authoritative ISO-4217 currency registry.
  ///
  /// Throws [FormatException] for malformed or unknown codes, [RangeError] if
  /// [minorUnitDigits] is outside `0..4`, and [ArgumentError] if
  /// [minorUnitDigits] conflicts with the authoritative ISO-4217 scale.
  factory CurrencyCode.parse(String input, {int? minorUnitDigits}) {
    final normalized = input.trim().toUpperCase();
    if (!_strictCodePattern.hasMatch(normalized)) {
      throw FormatException('Invalid ISO-4217 currency code.', input);
    }
    return CurrencyCode(normalized, minorUnitDigits: minorUnitDigits);
  }

  /// Deserializes a [CurrencyCode] from a JSON string, restoring its
  /// authoritative ISO-4217 minor-unit scale.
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

  static final RegExp _strictCodePattern = RegExp(r'^[A-Z]{3}$');

  // Core built-in constants.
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

  /// Authoritative ISO-4217 fiat currency registry indexed by uppercase code.
  static const Map<String, CurrencyCode> supportedByCode =
      <String, CurrencyCode>{
        // Core built-in currencies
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
        // Zero-decimal ISO-4217 currencies
        'BIF': CurrencyCode._('BIF', 0),
        'CLP': CurrencyCode._('CLP', 0),
        'DJF': CurrencyCode._('DJF', 0),
        'GNF': CurrencyCode._('GNF', 0),
        'ISK': CurrencyCode._('ISK', 0),
        'KMF': CurrencyCode._('KMF', 0),
        'KRW': CurrencyCode._('KRW', 0),
        'PYG': CurrencyCode._('PYG', 0),
        'RWF': CurrencyCode._('RWF', 0),
        'UGX': CurrencyCode._('UGX', 0),
        'VND': CurrencyCode._('VND', 0),
        'VUV': CurrencyCode._('VUV', 0),
        'XAF': CurrencyCode._('XAF', 0),
        'XOF': CurrencyCode._('XOF', 0),
        'XPF': CurrencyCode._('XPF', 0),
        // Three-decimal ISO-4217 currencies
        'BHD': CurrencyCode._('BHD', 3),
        'IQD': CurrencyCode._('IQD', 3),
        'JOD': CurrencyCode._('JOD', 3),
        'LYD': CurrencyCode._('LYD', 3),
        'OMR': CurrencyCode._('OMR', 3),
        'TND': CurrencyCode._('TND', 3),
        // Four-decimal ISO-4217 currency
        'CLF': CurrencyCode._('CLF', 4),
        // Additional standard two-decimal ISO-4217 currencies
        'AED': CurrencyCode._('AED', 2),
        'AMD': CurrencyCode._('AMD', 2),
        'ARS': CurrencyCode._('ARS', 2),
        'AUD': CurrencyCode._('AUD', 2),
        'AZN': CurrencyCode._('AZN', 2),
        'BBD': CurrencyCode._('BBD', 2),
        'BDT': CurrencyCode._('BDT', 2),
        'BRL': CurrencyCode._('BRL', 2),
        'BSD': CurrencyCode._('BSD', 2),
        'BYN': CurrencyCode._('BYN', 2),
        'BZD': CurrencyCode._('BZD', 2),
        'CAD': CurrencyCode._('CAD', 2),
        'CNY': CurrencyCode._('CNY', 2),
        'COP': CurrencyCode._('COP', 2),
        'CRC': CurrencyCode._('CRC', 2),
        'CZK': CurrencyCode._('CZK', 2),
        'DKK': CurrencyCode._('DKK', 2),
        'DOP': CurrencyCode._('DOP', 2),
        'EGP': CurrencyCode._('EGP', 2),
        'GEL': CurrencyCode._('GEL', 2),
        'GHS': CurrencyCode._('GHS', 2),
        'GTQ': CurrencyCode._('GTQ', 2),
        'HKD': CurrencyCode._('HKD', 2),
        'HNL': CurrencyCode._('HNL', 2),
        'HUF': CurrencyCode._('HUF', 2),
        'IDR': CurrencyCode._('IDR', 2),
        'ILS': CurrencyCode._('ILS', 2),
        'INR': CurrencyCode._('INR', 2),
        'JMD': CurrencyCode._('JMD', 2),
        'KES': CurrencyCode._('KES', 2),
        'KZT': CurrencyCode._('KZT', 2),
        'LKR': CurrencyCode._('LKR', 2),
        'MAD': CurrencyCode._('MAD', 2),
        'MDL': CurrencyCode._('MDL', 2),
        'MXN': CurrencyCode._('MXN', 2),
        'MYR': CurrencyCode._('MYR', 2),
        'NGN': CurrencyCode._('NGN', 2),
        'NIO': CurrencyCode._('NIO', 2),
        'NOK': CurrencyCode._('NOK', 2),
        'NPR': CurrencyCode._('NPR', 2),
        'NZD': CurrencyCode._('NZD', 2),
        'PAB': CurrencyCode._('PAB', 2),
        'PEN': CurrencyCode._('PEN', 2),
        'PHP': CurrencyCode._('PHP', 2),
        'PKR': CurrencyCode._('PKR', 2),
        'PLN': CurrencyCode._('PLN', 2),
        'QAR': CurrencyCode._('QAR', 2),
        'RUB': CurrencyCode._('RUB', 2),
        'SAR': CurrencyCode._('SAR', 2),
        'SEK': CurrencyCode._('SEK', 2),
        'SGD': CurrencyCode._('SGD', 2),
        'THB': CurrencyCode._('THB', 2),
        'TRY': CurrencyCode._('TRY', 2),
        'TTD': CurrencyCode._('TTD', 2),
        'TWD': CurrencyCode._('TWD', 2),
        'UAH': CurrencyCode._('UAH', 2),
        'UYU': CurrencyCode._('UYU', 2),
        'XCD': CurrencyCode._('XCD', 2),
        'ZAR': CurrencyCode._('ZAR', 2),
      };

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

  /// All core built-in [CurrencyCode] constants.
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

  /// Looks up a supported ISO-4217 currency by [code] (case-insensitive after
  /// trimming), returning `null` if not supported.
  static CurrencyCode? lookup(String code) {
    return supportedByCode[code.trim().toUpperCase()];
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
