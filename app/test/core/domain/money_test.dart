import 'package:erwin/core/domain/domain.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  group('Money', () {
    test('performs exact same-currency arithmetic and comparisons', () {
      const a = Money(minorUnits: 1250, currency: CurrencyCode.eur);
      const b = Money(minorUnits: 750, currency: CurrencyCode.eur);

      expect(a + b, const Money(minorUnits: 2000, currency: CurrencyCode.eur));
      expect(a - b, const Money(minorUnits: 500, currency: CurrencyCode.eur));
      expect(-a, const Money(minorUnits: -1250, currency: CurrencyCode.eur));
      expect((-a).abs(), a);
      expect(b * 3, const Money(minorUnits: 2250, currency: CurrencyCode.eur));
      expect(
        b * -2,
        const Money(minorUnits: -1500, currency: CurrencyCode.eur),
      );

      expect(const Money.zero(CurrencyCode.eur).isZero, isTrue);
      expect(a.isPositive, isTrue);
      expect((-a).isNegative, isTrue);

      expect(a.compareTo(b), greaterThan(0));
      expect(b < a, isTrue);
      expect(b <= a, isTrue);
      expect(a > b, isTrue);
      expect(a >= b, isTrue);
      expect(Money.fromMajorUnits(15, CurrencyCode.rsd).minorUnits, 1500);
      expect(Money.fromMajorUnits(15, CurrencyCode.jpy).minorUnits, 15);
    });

    test('throws CurrencyMismatchException on cross-currency operations', () {
      const eur = Money(minorUnits: 1000, currency: CurrencyCode.eur);
      const usd = Money(minorUnits: 1000, currency: CurrencyCode.usd);

      expect(() => eur + usd, throwsA(isA<CurrencyMismatchException>()));
      expect(() => eur - usd, throwsA(isA<CurrencyMismatchException>()));
      expect(
        () => eur.compareTo(usd),
        throwsA(isA<CurrencyMismatchException>()),
      );
      expect(() => eur < usd, throwsA(isA<CurrencyMismatchException>()));
      expect(() => eur >= usd, throwsA(isA<CurrencyMismatchException>()));
    });

    test('formatPlain produces exact strings across 0, 2, 3, and 4 digits', () {
      expect(
        const Money(
          minorUnits: 12345,
          currency: CurrencyCode.eur,
        ).formatPlain(),
        '123.45',
      );
      expect(
        const Money(minorUnits: -5, currency: CurrencyCode.eur).formatPlain(),
        '-0.05',
      );
      expect(const Money.zero(CurrencyCode.eur).formatPlain(), '0.00');
      expect(
        const Money(minorUnits: 1500, currency: CurrencyCode.jpy).formatPlain(),
        '1500',
      );
      expect(
        const Money(
          minorUnits: -1500,
          currency: CurrencyCode.jpy,
        ).formatPlain(),
        '-1500',
      );
      expect(
        const Money(minorUnits: 1005, currency: CurrencyCode.kwd).formatPlain(),
        '1.005',
      );
      final fourDigit = CurrencyCode('CLF', minorUnitDigits: 4);
      expect(
        Money(minorUnits: -42, currency: fourDigit).formatPlain(),
        '-0.0042',
      );
    });

    test(
      'parseDecimal strictly parses valid inputs and rejects invalid ones',
      () {
        expect(
          Money.parseDecimal('12.34', CurrencyCode.eur),
          const Money(minorUnits: 1234, currency: CurrencyCode.eur),
        );
        expect(
          Money.parseDecimal('12.5', CurrencyCode.eur),
          const Money(minorUnits: 1250, currency: CurrencyCode.eur),
        );
        expect(
          Money.parseDecimal('12', CurrencyCode.eur),
          const Money(minorUnits: 1200, currency: CurrencyCode.eur),
        );
        expect(
          Money.parseDecimal('-0.05', CurrencyCode.eur),
          const Money(minorUnits: -5, currency: CurrencyCode.eur),
        );
        expect(
          Money.parseDecimal('+0.00', CurrencyCode.eur),
          const Money.zero(CurrencyCode.eur),
        );
        expect(
          Money.parseDecimal('1000', CurrencyCode.jpy),
          const Money(minorUnits: 1000, currency: CurrencyCode.jpy),
        );
        expect(
          Money.parseDecimal('1.005', CurrencyCode.kwd),
          const Money(minorUnits: 1005, currency: CurrencyCode.kwd),
        );

        // Invalid scales and syntax
        expect(
          () => Money.parseDecimal('12.345', CurrencyCode.eur),
          throwsFormatException,
        );
        expect(
          () => Money.parseDecimal('100.0', CurrencyCode.jpy),
          throwsFormatException,
        );
        expect(
          () => Money.parseDecimal('', CurrencyCode.eur),
          throwsFormatException,
        );
        expect(
          () => Money.parseDecimal('1,000.00', CurrencyCode.eur),
          throwsFormatException,
        );
        expect(
          () => Money.parseDecimal('€10.00', CurrencyCode.eur),
          throwsFormatException,
        );
        expect(
          () => Money.parseDecimal('.50', CurrencyCode.eur),
          throwsFormatException,
        );
        expect(
          () => Money.parseDecimal('10.', CurrencyCode.eur),
          throwsFormatException,
        );
        expect(
          () => Money.parseDecimal('1e2', CurrencyCode.eur),
          throwsFormatException,
        );
        expect(
          () => Money.parseDecimal('NaN', CurrencyCode.eur),
          throwsFormatException,
        );
      },
    );

    test(
      'allocateEqual conserves sum for positive, negative, zero, and primes',
      () {
        final posThirds = const Money(
          minorUnits: 100,
          currency: CurrencyCode.eur,
        ).allocateEqual(3);
        expect(posThirds.map((m) => m.minorUnits).toList(), [34, 33, 33]);
        expect(
          posThirds.reduce((a, b) => a + b),
          const Money(minorUnits: 100, currency: CurrencyCode.eur),
        );

        final negThirds = const Money(
          minorUnits: -100,
          currency: CurrencyCode.eur,
        ).allocateEqual(3);
        expect(negThirds.map((m) => m.minorUnits).toList(), [-34, -33, -33]);
        expect(
          negThirds.reduce((a, b) => a + b),
          const Money(minorUnits: -100, currency: CurrencyCode.eur),
        );

        final oneOverSeven = const Money(
          minorUnits: 1,
          currency: CurrencyCode.eur,
        ).allocateEqual(7);
        expect(oneOverSeven.map((m) => m.minorUnits).toList(), [
          1,
          0,
          0,
          0,
          0,
          0,
          0,
        ]);
        expect(
          oneOverSeven.reduce((a, b) => a + b),
          const Money(minorUnits: 1, currency: CurrencyCode.eur),
        );

        final zeroSplit = const Money.zero(CurrencyCode.rsd).allocateEqual(5);
        expect(zeroSplit.map((m) => m.minorUnits).toList(), [0, 0, 0, 0, 0]);

        // Sweep prime divisors for exact conservation
        for (final total in [-997, -100, -1, 0, 1, 100, 997, 100003]) {
          for (final parts in [1, 2, 3, 5, 7, 11, 13]) {
            final money = Money(minorUnits: total, currency: CurrencyCode.rsd);
            final split = money.allocateEqual(parts);
            expect(split.length, parts);
            expect(split.reduce((a, b) => a + b), money);
          }
        }
      },
    );

    test('allocateByWeights uses deterministic largest-remainder and conserves sum', () {
      // 100 split by [1, 2, 5]: exact shares are 12.5, 25.0, 62.5
      // Remainders: index 0 has 4/8, index 1 has 0/8, index 2 has 4/8.
      // Tie-breaker picks lower index (0) for the leftover 1 unit.
      final weighted = const Money(
        minorUnits: 100,
        currency: CurrencyCode.eur,
      ).allocateByWeights([1, 2, 5]);
      expect(weighted.map((m) => m.minorUnits).toList(), [13, 25, 62]);
      expect(
        weighted.reduce((a, b) => a + b),
        const Money(minorUnits: 100, currency: CurrencyCode.eur),
      );

      // Zero weights receive exactly 0 and never absorb remainders.
      final withZeroWeight = const Money(
        minorUnits: 5,
        currency: CurrencyCode.eur,
      ).allocateByWeights([0, 1, 2]);
      expect(withZeroWeight.map((m) => m.minorUnits).toList(), [0, 2, 3]);
      expect(
        withZeroWeight.reduce((a, b) => a + b),
        const Money(minorUnits: 5, currency: CurrencyCode.eur),
      );

      // Negative weighted allocation is exact negation of positive allocation.
      final negWeighted = const Money(
        minorUnits: -100,
        currency: CurrencyCode.eur,
      ).allocateByWeights([1, 2, 5]);
      expect(negWeighted.map((m) => m.minorUnits).toList(), [-13, -25, -62]);
      expect(
        negWeighted.reduce((a, b) => a + b),
        const Money(minorUnits: -100, currency: CurrencyCode.eur),
      );
    });

    test('allocation rejects invalid parts and weights', () {
      const m = Money(minorUnits: 100, currency: CurrencyCode.eur);
      expect(() => m.allocateEqual(0), throwsArgumentError);
      expect(() => m.allocateEqual(-3), throwsArgumentError);
      expect(() => m.allocateByWeights([]), throwsArgumentError);
      expect(() => m.allocateByWeights([0, 0]), throwsArgumentError);
      expect(() => m.allocateByWeights([1, -1, 2]), throwsArgumentError);
    });

    test('allocates minimum signed 64-bit int without losing a minor unit', () {
      const minInt64 = -9223372036854775808;
      const minMoney = Money(minorUnits: minInt64, currency: CurrencyCode.eur);

      final single = minMoney.allocateByWeights([1]);
      expect(single.map((m) => m.minorUnits).toList(), [minInt64]);
      expect(single.reduce((a, b) => a + b), minMoney);

      final withLeadingZero = minMoney.allocateByWeights([0, 1]);
      expect(withLeadingZero.map((m) => m.minorUnits).toList(), [0, minInt64]);
      expect(withLeadingZero.reduce((a, b) => a + b), minMoney);

      final thirds = minMoney.allocateEqual(3);
      expect(thirds.map((m) => m.minorUnits).toList(), [
        -3074457345618258603,
        -3074457345618258603,
        -3074457345618258602,
      ]);
      expect(thirds.reduce((a, b) => a + b), minMoney);
    });

    test('checked arithmetic throws RangeError on overflow and preserves currency check first', () {
      const minInt64 = -9223372036854775808;
      const maxInt64 = 9223372036854775807;
      const minEur = Money(minorUnits: minInt64, currency: CurrencyCode.eur);
      const maxEur = Money(minorUnits: maxInt64, currency: CurrencyCode.eur);
      const oneEur = Money(minorUnits: 1, currency: CurrencyCode.eur);
      const oneUsd = Money(minorUnits: 1, currency: CurrencyCode.usd);

      expect(
        () => Money.fromMajorUnits(maxInt64, CurrencyCode.eur),
        throwsRangeError,
      );
      expect(() => minEur.abs(), throwsRangeError);
      expect(() => -minEur, throwsRangeError);
      expect(() => maxEur + oneEur, throwsRangeError);
      expect(() => minEur - oneEur, throwsRangeError);
      expect(() => maxEur * 2, throwsRangeError);
      expect(() => minEur * -1, throwsRangeError);

      // CurrencyMismatchException must be thrown before overflow checks.
      expect(() => maxEur + oneUsd, throwsA(isA<CurrencyMismatchException>()));
      expect(() => minEur - oneUsd, throwsA(isA<CurrencyMismatchException>()));
    });
  });

  group('AssetQuantity', () {
    test('handles 8-decimal crypto and high-precision BigInt arithmetic', () {
      final a = AssetQuantity.parseDecimal('0.00000001'); // 1 satoshi
      final b = AssetQuantity.parseDecimal('21000000.99999999');

      final sum = a + b;
      expect(sum.formatPlain(), '21000001.00000000');
      expect(sum.formatPlain(trimTrailingZeros: true), '21000001');
      expect((sum - b), a);
      expect((-a).formatPlain(), '-0.00000001');
      expect((-a).abs(), a);
      expect(a * 5, AssetQuantity.parseDecimal('0.00000005'));
      expect(a.compareTo(b), lessThan(0));
      expect(a < b, isTrue);
    });

    test('supports 18-decimal precision and mixed-scale arithmetic', () {
      final eth1 = AssetQuantity.parseDecimal(
        '1.000000000000000001',
        scale: 18,
      );
      final eth2 = AssetQuantity.parseDecimal('2.5', scale: 8);

      final combined = eth1 + eth2;
      expect(combined.scale, 18);
      expect(combined.formatPlain(), '3.500000000000000001');
      expect(eth2.compareTo(eth1), greaterThan(0));
    });

    test('validates parseDecimal and lossless rescaling', () {
      expect(
        () => AssetQuantity.parseDecimal('1.123456789'),
        throwsFormatException,
      );
      expect(
        () => AssetQuantity.parseDecimal('1.5', scale: 0),
        throwsFormatException,
      );
      expect(() => AssetQuantity(BigInt.one, scale: -1), throwsArgumentError);

      final q = AssetQuantity.parseDecimal('1.25000000');
      expect(q.rescale(2).formatPlain(), '1.25');
      expect(() => q.rescale(1), throwsArgumentError);
    });
  });
}
