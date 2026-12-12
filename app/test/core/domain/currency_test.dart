import 'package:erwin/core/domain/domain.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  group('CurrencyCode', () {
    test('exposes all required built-in currencies with ISO minor digits', () {
      expect(CurrencyCode.rsd.code, 'RSD');
      expect(CurrencyCode.rsd.minorUnitDigits, 2);
      expect(CurrencyCode.eur.minorUnitDigits, 2);
      expect(CurrencyCode.usd.minorUnitDigits, 2);
      expect(CurrencyCode.bam.minorUnitDigits, 2);
      expect(CurrencyCode.mkd.minorUnitDigits, 2);
      expect(CurrencyCode.bgn.minorUnitDigits, 2);
      expect(CurrencyCode.all.minorUnitDigits, 2);
      expect(CurrencyCode.ron.minorUnitDigits, 2);
      expect(CurrencyCode.chf.minorUnitDigits, 2);
      expect(CurrencyCode.gbp.minorUnitDigits, 2);
      expect(CurrencyCode.jpy.minorUnitDigits, 0);
      expect(CurrencyCode.jpy.minorUnitFactor, 1);
      expect(CurrencyCode.kwd.minorUnitDigits, 3);
      expect(CurrencyCode.kwd.minorUnitFactor, 1000);
      expect(CurrencyCode.builtIn.length, 12);
    });

    test('parses built-in and custom 3-letter ISO codes', () {
      expect(CurrencyCode.parse('eur'), CurrencyCode.eur);
      expect(CurrencyCode.parse('  jpy  '), CurrencyCode.jpy);
      expect(CurrencyCode.parse('kwd'), CurrencyCode.kwd);

      final custom = CurrencyCode('CLF', minorUnitDigits: 4);
      expect(custom.code, 'CLF');
      expect(custom.minorUnitDigits, 4);
      expect(custom.minorUnitFactor, 10000);

      final defaultUnknown = CurrencyCode.parse('cad');
      expect(defaultUnknown.code, 'CAD');
      expect(defaultUnknown.minorUnitDigits, 2);
    });

    test('lookup returns built-in currency or null for unknown', () {
      expect(CurrencyCode.lookup('rsd'), CurrencyCode.rsd);
      expect(CurrencyCode.lookup('USD'), CurrencyCode.usd);
      expect(CurrencyCode.lookup('XYZ'), isNull);
    });

    test('rejects invalid codes and out-of-range minorUnitDigits', () {
      expect(() => CurrencyCode('eu'), throwsFormatException);
      expect(() => CurrencyCode('EURO'), throwsFormatException);
      expect(() => CurrencyCode('eur'), throwsFormatException);
      expect(() => CurrencyCode('EU1'), throwsFormatException);
      expect(() => CurrencyCode.parse(''), throwsFormatException);
      expect(() => CurrencyCode.parse('123'), throwsFormatException);
      expect(CurrencyCode.tryParse('bad!'), isNull);

      expect(() => CurrencyCode('XYZ', minorUnitDigits: -1), throwsRangeError);
      expect(() => CurrencyCode('XYZ', minorUnitDigits: 5), throwsRangeError);
      expect(CurrencyCode.tryParse('XYZ', minorUnitDigits: 5), isNull);
    });

    test('supports equality, ordering, and JSON round-trip', () {
      expect(CurrencyCode('EUR'), CurrencyCode.eur);
      expect(CurrencyCode('EUR').hashCode, CurrencyCode.eur.hashCode);
      expect(CurrencyCode.eur.compareTo(CurrencyCode.usd), lessThan(0));
      expect(
        CurrencyCode.fromJson(CurrencyCode.rsd.toJson()),
        CurrencyCode.rsd,
      );
      expect(() => CurrencyCode.fromJson(42), throwsFormatException);
    });
  });
}
