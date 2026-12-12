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

  /// Authoritative ISO-4217 currency registry indexed by uppercase code.
  ///
  /// Source: ISO-4217 List One (`list-one.xml`, published 2026-09-17 by SIX
  /// Financial Information, ISO-4217 Maintenance Agency) — all 165 active
  /// currencies and funds codes with defined minor-unit scales (`0`, `2`, `3`,
  /// `4`), plus `BGN` retained as a built-in regional currency (scale `2`,
  /// superseded by `EUR` on 2026-01-01). Non-currency/precious-metal/testing
  /// codes with `N.A.` minor units (`XAU`, `XAG`, `XDR`, `XTS`, `XXX`, etc.)
  /// and unknown codes are intentionally excluded without a default fallback.
  static const Map<String, CurrencyCode> supportedByCode =
      <String, CurrencyCode>{
        'AED': CurrencyCode._('AED', 2),
        'AFN': CurrencyCode._('AFN', 2),
        'ALL': all,
        'AMD': CurrencyCode._('AMD', 2),
        'AOA': CurrencyCode._('AOA', 2),
        'ARS': CurrencyCode._('ARS', 2),
        'AUD': CurrencyCode._('AUD', 2),
        'AWG': CurrencyCode._('AWG', 2),
        'AZN': CurrencyCode._('AZN', 2),
        'BAM': bam,
        'BBD': CurrencyCode._('BBD', 2),
        'BDT': CurrencyCode._('BDT', 2),
        'BGN': bgn,
        'BHD': CurrencyCode._('BHD', 3),
        'BIF': CurrencyCode._('BIF', 0),
        'BMD': CurrencyCode._('BMD', 2),
        'BND': CurrencyCode._('BND', 2),
        'BOB': CurrencyCode._('BOB', 2),
        'BOV': CurrencyCode._('BOV', 2),
        'BRL': CurrencyCode._('BRL', 2),
        'BSD': CurrencyCode._('BSD', 2),
        'BTN': CurrencyCode._('BTN', 2),
        'BWP': CurrencyCode._('BWP', 2),
        'BYN': CurrencyCode._('BYN', 2),
        'BZD': CurrencyCode._('BZD', 2),
        'CAD': CurrencyCode._('CAD', 2),
        'CDF': CurrencyCode._('CDF', 2),
        'CHE': CurrencyCode._('CHE', 2),
        'CHF': chf,
        'CHW': CurrencyCode._('CHW', 2),
        'CLF': CurrencyCode._('CLF', 4),
        'CLP': CurrencyCode._('CLP', 0),
        'CNY': CurrencyCode._('CNY', 2),
        'COP': CurrencyCode._('COP', 2),
        'COU': CurrencyCode._('COU', 2),
        'CRC': CurrencyCode._('CRC', 2),
        'CUP': CurrencyCode._('CUP', 2),
        'CVE': CurrencyCode._('CVE', 2),
        'CZK': CurrencyCode._('CZK', 2),
        'DJF': CurrencyCode._('DJF', 0),
        'DKK': CurrencyCode._('DKK', 2),
        'DOP': CurrencyCode._('DOP', 2),
        'DZD': CurrencyCode._('DZD', 2),
        'EGP': CurrencyCode._('EGP', 2),
        'ERN': CurrencyCode._('ERN', 2),
        'ETB': CurrencyCode._('ETB', 2),
        'EUR': eur,
        'FJD': CurrencyCode._('FJD', 2),
        'FKP': CurrencyCode._('FKP', 2),
        'GBP': gbp,
        'GEL': CurrencyCode._('GEL', 2),
        'GHS': CurrencyCode._('GHS', 2),
        'GIP': CurrencyCode._('GIP', 2),
        'GMD': CurrencyCode._('GMD', 2),
        'GNF': CurrencyCode._('GNF', 0),
        'GTQ': CurrencyCode._('GTQ', 2),
        'GYD': CurrencyCode._('GYD', 2),
        'HKD': CurrencyCode._('HKD', 2),
        'HNL': CurrencyCode._('HNL', 2),
        'HTG': CurrencyCode._('HTG', 2),
        'HUF': CurrencyCode._('HUF', 2),
        'IDR': CurrencyCode._('IDR', 2),
        'ILS': CurrencyCode._('ILS', 2),
        'INR': CurrencyCode._('INR', 2),
        'IQD': CurrencyCode._('IQD', 3),
        'IRR': CurrencyCode._('IRR', 2),
        'ISK': CurrencyCode._('ISK', 0),
        'JMD': CurrencyCode._('JMD', 2),
        'JOD': CurrencyCode._('JOD', 3),
        'JPY': jpy,
        'KES': CurrencyCode._('KES', 2),
        'KGS': CurrencyCode._('KGS', 2),
        'KHR': CurrencyCode._('KHR', 2),
        'KMF': CurrencyCode._('KMF', 0),
        'KPW': CurrencyCode._('KPW', 2),
        'KRW': CurrencyCode._('KRW', 0),
        'KWD': kwd,
        'KYD': CurrencyCode._('KYD', 2),
        'KZT': CurrencyCode._('KZT', 2),
        'LAK': CurrencyCode._('LAK', 2),
        'LBP': CurrencyCode._('LBP', 2),
        'LKR': CurrencyCode._('LKR', 2),
        'LRD': CurrencyCode._('LRD', 2),
        'LSL': CurrencyCode._('LSL', 2),
        'LYD': CurrencyCode._('LYD', 3),
        'MAD': CurrencyCode._('MAD', 2),
        'MDL': CurrencyCode._('MDL', 2),
        'MGA': CurrencyCode._('MGA', 2),
        'MKD': mkd,
        'MMK': CurrencyCode._('MMK', 2),
        'MNT': CurrencyCode._('MNT', 2),
        'MOP': CurrencyCode._('MOP', 2),
        'MRU': CurrencyCode._('MRU', 2),
        'MUR': CurrencyCode._('MUR', 2),
        'MVR': CurrencyCode._('MVR', 2),
        'MWK': CurrencyCode._('MWK', 2),
        'MXN': CurrencyCode._('MXN', 2),
        'MXV': CurrencyCode._('MXV', 2),
        'MYR': CurrencyCode._('MYR', 2),
        'MZN': CurrencyCode._('MZN', 2),
        'NAD': CurrencyCode._('NAD', 2),
        'NGN': CurrencyCode._('NGN', 2),
        'NIO': CurrencyCode._('NIO', 2),
        'NOK': CurrencyCode._('NOK', 2),
        'NPR': CurrencyCode._('NPR', 2),
        'NZD': CurrencyCode._('NZD', 2),
        'OMR': CurrencyCode._('OMR', 3),
        'PAB': CurrencyCode._('PAB', 2),
        'PEN': CurrencyCode._('PEN', 2),
        'PGK': CurrencyCode._('PGK', 2),
        'PHP': CurrencyCode._('PHP', 2),
        'PKR': CurrencyCode._('PKR', 2),
        'PLN': CurrencyCode._('PLN', 2),
        'PYG': CurrencyCode._('PYG', 0),
        'QAR': CurrencyCode._('QAR', 2),
        'RON': ron,
        'RSD': rsd,
        'RUB': CurrencyCode._('RUB', 2),
        'RWF': CurrencyCode._('RWF', 0),
        'SAR': CurrencyCode._('SAR', 2),
        'SBD': CurrencyCode._('SBD', 2),
        'SCR': CurrencyCode._('SCR', 2),
        'SDG': CurrencyCode._('SDG', 2),
        'SEK': CurrencyCode._('SEK', 2),
        'SGD': CurrencyCode._('SGD', 2),
        'SHP': CurrencyCode._('SHP', 2),
        'SLE': CurrencyCode._('SLE', 2),
        'SOS': CurrencyCode._('SOS', 2),
        'SRD': CurrencyCode._('SRD', 2),
        'SSP': CurrencyCode._('SSP', 2),
        'STN': CurrencyCode._('STN', 2),
        'SVC': CurrencyCode._('SVC', 2),
        'SYP': CurrencyCode._('SYP', 2),
        'SZL': CurrencyCode._('SZL', 2),
        'THB': CurrencyCode._('THB', 2),
        'TJS': CurrencyCode._('TJS', 2),
        'TMT': CurrencyCode._('TMT', 2),
        'TND': CurrencyCode._('TND', 3),
        'TOP': CurrencyCode._('TOP', 2),
        'TRY': CurrencyCode._('TRY', 2),
        'TTD': CurrencyCode._('TTD', 2),
        'TWD': CurrencyCode._('TWD', 2),
        'TZS': CurrencyCode._('TZS', 2),
        'UAH': CurrencyCode._('UAH', 2),
        'UGX': CurrencyCode._('UGX', 0),
        'USD': usd,
        'USN': CurrencyCode._('USN', 2),
        'UYI': CurrencyCode._('UYI', 0),
        'UYU': CurrencyCode._('UYU', 2),
        'UYW': CurrencyCode._('UYW', 4),
        'UZS': CurrencyCode._('UZS', 2),
        'VED': CurrencyCode._('VED', 2),
        'VES': CurrencyCode._('VES', 2),
        'VND': CurrencyCode._('VND', 0),
        'VUV': CurrencyCode._('VUV', 0),
        'WST': CurrencyCode._('WST', 2),
        'XAD': CurrencyCode._('XAD', 2),
        'XAF': CurrencyCode._('XAF', 0),
        'XCD': CurrencyCode._('XCD', 2),
        'XCG': CurrencyCode._('XCG', 2),
        'XOF': CurrencyCode._('XOF', 0),
        'XPF': CurrencyCode._('XPF', 0),
        'YER': CurrencyCode._('YER', 2),
        'ZAR': CurrencyCode._('ZAR', 2),
        'ZMW': CurrencyCode._('ZMW', 2),
        'ZWG': CurrencyCode._('ZWG', 2),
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
