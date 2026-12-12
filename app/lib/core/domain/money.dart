import 'currency.dart';

/// Thrown when an operation attempts to combine or compare [Money] values with
/// different [CurrencyCode]s.
final class CurrencyMismatchException implements Exception {
  const CurrencyMismatchException({
    required this.expected,
    required this.actual,
    this.operation,
  });

  final CurrencyCode expected;
  final CurrencyCode actual;
  final String? operation;

  @override
  String toString() {
    final op = operation == null ? '' : ' during $operation';
    return 'CurrencyMismatchException$op: expected ${expected.code}, '
        'got ${actual.code}.';
  }
}

/// Immutable, currency-safe fiat monetary amount stored in integer minor units.
///
/// Floating-point arithmetic is intentionally forbidden throughout this class.
final class Money implements Comparable<Money> {
  const Money({required this.minorUnits, required this.currency});

  const Money.fromMinorUnits(this.minorUnits, this.currency);

  const Money.zero(this.currency) : minorUnits = 0;

  /// Creates a [Money] value from whole [majorUnits] scaled by
  /// `currency.minorUnitFactor`.
  ///
  /// Throws a [RangeError] if the scaled minor-unit value overflows the
  /// representable integer range.
  factory Money.fromMajorUnits(int majorUnits, CurrencyCode currency) {
    final scaled =
        BigInt.from(majorUnits) * BigInt.from(currency.minorUnitFactor);
    return Money(
      minorUnits: _checkedBigIntToInt(scaled, 'fromMajorUnits'),
      currency: currency,
    );
  }

  static final RegExp _strictDecimalPattern = RegExp(
    r'^([+-])?(\d+)(?:\.(\d+))?$',
  );

  static int _checkedBigIntToInt(BigInt value, String operation) {
    if (!value.isValidInt) {
      throw RangeError(
        'Monetary $operation overflowed representable int range: $value.',
      );
    }
    return value.toInt();
  }

  /// Integer amount in the currency's smallest unit (e.g. cents, paras, yen).
  final int minorUnits;

  /// Currency of this monetary amount.
  final CurrencyCode currency;

  /// Strictly parses a plain decimal string (no currency symbols, thousands
  /// separators, or scientific notation) into exact minor units for [currency].
  ///
  /// Throws a [FormatException] if the syntax is invalid, if fractional digits
  /// exceed `currency.minorUnitDigits`, or if a decimal point is present for a
  /// zero-decimal currency.
  static Money parseDecimal(String input, CurrencyCode currency) {
    final trimmed = input.trim();
    final match = _strictDecimalPattern.firstMatch(trimmed);
    if (match == null) {
      throw FormatException('Invalid decimal money format.', input);
    }

    final signStr = match.group(1);
    final wholeStr = match.group(2)!;
    final fracStr = match.group(3);
    final digits = currency.minorUnitDigits;

    if (fracStr != null) {
      if (digits == 0) {
        throw FormatException(
          'Currency ${currency.code} does not allow fractional digits.',
          input,
        );
      }
      if (fracStr.length > digits) {
        throw FormatException(
          'Too many fractional digits for ${currency.code} '
          '(max $digits, got ${fracStr.length}).',
          input,
        );
      }
    }

    final paddedFrac = digits == 0 ? '' : (fracStr ?? '').padRight(digits, '0');
    final combined = BigInt.parse('$wholeStr$paddedFrac');
    final signed = signStr == '-' ? -combined : combined;

    if (!signed.isValidInt) {
      throw FormatException(
        'Monetary amount exceeds integer minor-unit range.',
        input,
      );
    }

    return Money(minorUnits: signed.toInt(), currency: currency);
  }

  bool get isZero => minorUnits == 0;
  bool get isPositive => minorUnits > 0;
  bool get isNegative => minorUnits < 0;

  /// Returns the absolute value of this amount.
  ///
  /// Throws a [RangeError] if the result overflows the representable integer
  /// range (for example, `abs()` of the minimum signed 64-bit integer).
  Money abs() => Money(
    minorUnits: _checkedBigIntToInt(BigInt.from(minorUnits).abs(), 'abs'),
    currency: currency,
  );

  /// Returns the negated amount.
  ///
  /// Throws a [RangeError] if the result overflows the representable integer
  /// range (for example, negating the minimum signed 64-bit integer).
  Money operator -() => Money(
    minorUnits: _checkedBigIntToInt(-BigInt.from(minorUnits), 'negation'),
    currency: currency,
  );

  /// Adds [other] to `this`.
  ///
  /// Throws [CurrencyMismatchException] if currencies differ, or [RangeError]
  /// if the sum overflows the representable integer range.
  Money operator +(Money other) {
    _requireSameCurrency(other, 'addition');
    final sum = BigInt.from(minorUnits) + BigInt.from(other.minorUnits);
    return Money(
      minorUnits: _checkedBigIntToInt(sum, 'addition'),
      currency: currency,
    );
  }

  /// Subtracts [other] from `this`.
  ///
  /// Throws [CurrencyMismatchException] if currencies differ, or [RangeError]
  /// if the difference overflows the representable integer range.
  Money operator -(Money other) {
    _requireSameCurrency(other, 'subtraction');
    final diff = BigInt.from(minorUnits) - BigInt.from(other.minorUnits);
    return Money(
      minorUnits: _checkedBigIntToInt(diff, 'subtraction'),
      currency: currency,
    );
  }

  /// Multiplies `this` by an integer [factor].
  ///
  /// Throws a [RangeError] if the product overflows the representable integer
  /// range.
  Money operator *(int factor) {
    final product = BigInt.from(minorUnits) * BigInt.from(factor);
    return Money(
      minorUnits: _checkedBigIntToInt(product, 'multiplication'),
      currency: currency,
    );
  }

  @override
  int compareTo(Money other) {
    _requireSameCurrency(other, 'comparison');
    return minorUnits.compareTo(other.minorUnits);
  }

  bool operator <(Money other) => compareTo(other) < 0;
  bool operator <=(Money other) => compareTo(other) <= 0;
  bool operator >(Money other) => compareTo(other) > 0;
  bool operator >=(Money other) => compareTo(other) >= 0;

  /// Formats this amount as an exact plain decimal string (e.g. `12.34`,
  /// `-0.05`, `1000` for JPY) without floating-point conversion.
  String formatPlain() {
    final digits = currency.minorUnitDigits;
    final absValue = BigInt.from(minorUnits).abs();
    final signPrefix = minorUnits < 0 ? '-' : '';

    if (digits == 0) {
      return '$signPrefix$absValue';
    }

    final factor = BigInt.from(currency.minorUnitFactor);
    final whole = absValue ~/ factor;
    final frac = (absValue % factor).toString().padLeft(digits, '0');
    return '$signPrefix$whole.$frac';
  }

  /// Splits this amount into [parts] equal shares using deterministic
  /// largest-remainder distribution, guaranteeing that the sum of returned
  /// shares equals `this`.
  ///
  /// Throws an [ArgumentError] if [parts] is not positive.
  List<Money> allocateEqual(int parts) {
    if (parts <= 0) {
      throw ArgumentError.value(parts, 'parts', 'Must be greater than zero.');
    }
    return allocateByWeights(List<int>.filled(parts, 1));
  }

  /// Splits this amount proportionally according to non-negative integer
  /// [weights] using deterministic largest-remainder (Hamilton) distribution,
  /// guaranteeing that the sum of returned shares equals `this`.
  ///
  /// Ties in remainders are broken deterministically by lower index first.
  /// Throws an [ArgumentError] if [weights] is empty, contains a negative
  /// value, or sums to zero.
  List<Money> allocateByWeights(List<int> weights) {
    if (weights.isEmpty) {
      throw ArgumentError.value(
        weights,
        'weights',
        'Weights must not be empty.',
      );
    }

    var totalWeight = BigInt.zero;
    for (var i = 0; i < weights.length; i++) {
      final w = weights[i];
      if (w < 0) {
        throw ArgumentError.value(
          weights,
          'weights',
          'Weight at index $i must be non-negative (got $w).',
        );
      }
      totalWeight += BigInt.from(w);
    }

    if (totalWeight == BigInt.zero) {
      throw ArgumentError.value(
        weights,
        'weights',
        'Sum of weights must be greater than zero.',
      );
    }

    final isNegativeAmount = minorUnits < 0;
    final absTotal = BigInt.from(minorUnits).abs();
    final shares = List<BigInt>.filled(weights.length, BigInt.zero);
    final remainders = <_IndexedRemainder>[];
    var distributed = BigInt.zero;

    for (var i = 0; i < weights.length; i++) {
      final numerator = absTotal * BigInt.from(weights[i]);
      final floorShare = numerator ~/ totalWeight;
      final remainder = numerator % totalWeight;
      shares[i] = floorShare;
      distributed += floorShare;
      remainders.add(_IndexedRemainder(i, remainder));
    }

    final leftover = (absTotal - distributed).toInt();
    if (leftover > 0) {
      remainders.sort((a, b) {
        final cmp = b.remainder.compareTo(a.remainder);
        if (cmp != 0) {
          return cmp;
        }
        return a.index.compareTo(b.index);
      });

      for (var i = 0; i < leftover; i++) {
        shares[remainders[i].index] += BigInt.one;
      }
    }

    return List<Money>.generate(weights.length, (i) {
      final signedShare = isNegativeAmount ? -shares[i] : shares[i];
      return Money(
        minorUnits: _checkedBigIntToInt(signedShare, 'allocation'),
        currency: currency,
      );
    }, growable: false);
  }

  void _requireSameCurrency(Money other, String operation) {
    if (currency != other.currency) {
      throw CurrencyMismatchException(
        expected: currency,
        actual: other.currency,
        operation: operation,
      );
    }
  }

  @override
  bool operator ==(Object other) =>
      identical(this, other) ||
      other is Money &&
          other.minorUnits == minorUnits &&
          other.currency == currency;

  @override
  int get hashCode => Object.hash(minorUnits, currency);

  @override
  String toString() => '${currency.code} ${formatPlain()}';
}

final class _IndexedRemainder {
  const _IndexedRemainder(this.index, this.remainder);

  final int index;
  final BigInt remainder;
}

/// Immutable high-precision non-fiat asset quantity (e.g. crypto or fractional
/// shares) backed by a scaled [BigInt].
///
/// Strictly separate from fiat [Money].
final class AssetQuantity implements Comparable<AssetQuantity> {
  AssetQuantity(this.scaledUnits, {this.scale = defaultScale}) {
    _validateScale(scale);
  }

  AssetQuantity.zero({int scale = defaultScale})
    : this(BigInt.zero, scale: scale);

  /// Default decimal scale (8 places, e.g. satoshis).
  static const int defaultScale = 8;

  static final RegExp _strictDecimalPattern = RegExp(
    r'^([+-])?(\d+)(?:\.(\d+))?$',
  );

  /// Exact integer value scaled by `10^scale`.
  final BigInt scaledUnits;

  /// Number of decimal places (`>= 0`).
  final int scale;

  /// Strictly parses a plain decimal string into an [AssetQuantity] with the
  /// given [scale].
  static AssetQuantity parseDecimal(String input, {int scale = defaultScale}) {
    _validateScale(scale);
    final trimmed = input.trim();
    final match = _strictDecimalPattern.firstMatch(trimmed);
    if (match == null) {
      throw FormatException('Invalid decimal asset quantity format.', input);
    }

    final signStr = match.group(1);
    final wholeStr = match.group(2)!;
    final fracStr = match.group(3);

    if (fracStr != null) {
      if (scale == 0) {
        throw FormatException(
          'Scale 0 does not allow fractional digits.',
          input,
        );
      }
      if (fracStr.length > scale) {
        throw FormatException(
          'Too many fractional digits for scale $scale '
          '(got ${fracStr.length}).',
          input,
        );
      }
    }

    final paddedFrac = scale == 0 ? '' : (fracStr ?? '').padRight(scale, '0');
    final combined = BigInt.parse('$wholeStr$paddedFrac');
    final signed = signStr == '-' ? -combined : combined;
    return AssetQuantity(signed, scale: scale);
  }

  static void _validateScale(int scale) {
    if (scale < 0) {
      throw ArgumentError.value(scale, 'scale', 'Scale must be non-negative.');
    }
  }

  static BigInt _pow10(int exponent) => BigInt.from(10).pow(exponent);

  bool get isZero => scaledUnits == BigInt.zero;
  bool get isPositive => scaledUnits > BigInt.zero;
  bool get isNegative => scaledUnits < BigInt.zero;

  AssetQuantity abs() => AssetQuantity(scaledUnits.abs(), scale: scale);

  AssetQuantity operator -() => AssetQuantity(-scaledUnits, scale: scale);

  /// Returns a lossless rescaled copy at [targetScale].
  ///
  /// Throws an [ArgumentError] if [targetScale] is negative or if scaling down
  /// would lose non-zero precision.
  AssetQuantity rescale(int targetScale) {
    _validateScale(targetScale);
    if (targetScale == scale) {
      return this;
    }
    if (targetScale > scale) {
      return AssetQuantity(
        scaledUnits * _pow10(targetScale - scale),
        scale: targetScale,
      );
    }
    final divisor = _pow10(scale - targetScale);
    if (scaledUnits % divisor != BigInt.zero) {
      throw ArgumentError.value(
        targetScale,
        'targetScale',
        'Cannot rescale $this to scale $targetScale without losing precision.',
      );
    }
    return AssetQuantity(scaledUnits ~/ divisor, scale: targetScale);
  }

  AssetQuantity operator +(AssetQuantity other) {
    final targetScale = scale >= other.scale ? scale : other.scale;
    final left = rescale(targetScale);
    final right = other.rescale(targetScale);
    return AssetQuantity(
      left.scaledUnits + right.scaledUnits,
      scale: targetScale,
    );
  }

  AssetQuantity operator -(AssetQuantity other) {
    final targetScale = scale >= other.scale ? scale : other.scale;
    final left = rescale(targetScale);
    final right = other.rescale(targetScale);
    return AssetQuantity(
      left.scaledUnits - right.scaledUnits,
      scale: targetScale,
    );
  }

  AssetQuantity operator *(int factor) {
    return AssetQuantity(scaledUnits * BigInt.from(factor), scale: scale);
  }

  AssetQuantity multiplyByBigInt(BigInt factor) {
    return AssetQuantity(scaledUnits * factor, scale: scale);
  }

  @override
  int compareTo(AssetQuantity other) {
    final targetScale = scale >= other.scale ? scale : other.scale;
    final left = rescale(targetScale);
    final right = other.rescale(targetScale);
    return left.scaledUnits.compareTo(right.scaledUnits);
  }

  bool operator <(AssetQuantity other) => compareTo(other) < 0;
  bool operator <=(AssetQuantity other) => compareTo(other) <= 0;
  bool operator >(AssetQuantity other) => compareTo(other) > 0;
  bool operator >=(AssetQuantity other) => compareTo(other) >= 0;

  /// Formats this quantity as an exact plain decimal string without
  /// floating-point conversion.
  String formatPlain({bool trimTrailingZeros = false}) {
    final absValue = scaledUnits.abs();
    final signPrefix = scaledUnits < BigInt.zero ? '-' : '';

    if (scale == 0) {
      return '$signPrefix$absValue';
    }

    final factor = _pow10(scale);
    final whole = absValue ~/ factor;
    var frac = (absValue % factor).toString().padLeft(scale, '0');
    if (trimTrailingZeros) {
      frac = frac.replaceFirst(RegExp(r'0+$'), '');
      if (frac.isEmpty) {
        return '$signPrefix$whole';
      }
    }
    return '$signPrefix$whole.$frac';
  }

  @override
  bool operator ==(Object other) =>
      identical(this, other) ||
      other is AssetQuantity &&
          other.scaledUnits == scaledUnits &&
          other.scale == scale;

  @override
  int get hashCode => Object.hash(scaledUnits, scale);

  @override
  String toString() => formatPlain();
}
