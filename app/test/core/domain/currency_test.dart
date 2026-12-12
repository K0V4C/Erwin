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

    test('parses supported ISO-4217 codes with authoritative scales', () {
      expect(CurrencyCode.parse('eur'), CurrencyCode.eur);
      expect(CurrencyCode.parse('  jpy  '), CurrencyCode.jpy);
      expect(CurrencyCode.parse('kwd'), CurrencyCode.kwd);

      // Non-default authoritative scales
      final krw = CurrencyCode.parse('krw');
      expect(krw.code, 'KRW');
      expect(krw.minorUnitDigits, 0);
      expect(krw.minorUnitFactor, 1);

      final vnd = CurrencyCode.parse('VND');
      expect(vnd.minorUnitDigits, 0);

      final bhd = CurrencyCode.parse('bhd');
      expect(bhd.code, 'BHD');
      expect(bhd.minorUnitDigits, 3);
      expect(bhd.minorUnitFactor, 1000);

      final omr = CurrencyCode('OMR', minorUnitDigits: 3);
      expect(omr.minorUnitDigits, 3);

      final clf = CurrencyCode('CLF', minorUnitDigits: 4);
      expect(clf.code, 'CLF');
      expect(clf.minorUnitDigits, 4);
      expect(clf.minorUnitFactor, 10000);

      final cad = CurrencyCode.parse('cad');
      expect(cad.code, 'CAD');
      expect(cad.minorUnitDigits, 2);

      // Previously omitted valid ISO-4217 fiat currencies
      final khr = CurrencyCode.parse('khr');
      expect(khr.code, 'KHR');
      expect(khr.minorUnitDigits, 2);

      final kgs = CurrencyCode.parse('KGS');
      expect(kgs.code, 'KGS');
      expect(kgs.minorUnitDigits, 2);

      final afn = CurrencyCode('AFN', minorUnitDigits: 2);
      expect(afn.minorUnitDigits, 2);

      final xcg = CurrencyCode.parse('xcg');
      expect(xcg.code, 'XCG');
      expect(xcg.minorUnitDigits, 2);

      final zwg = CurrencyCode.parse('ZWG');
      expect(zwg.minorUnitDigits, 2);

      final uyw = CurrencyCode.parse('uyw');
      expect(uyw.code, 'UYW');
      expect(uyw.minorUnitDigits, 4);

      final uyi = CurrencyCode.parse('UYI');
      expect(uyi.minorUnitDigits, 0);

      // Matching explicit minorUnitDigits is accepted
      expect(CurrencyCode('JPY', minorUnitDigits: 0), CurrencyCode.jpy);
    });

    test('lookup returns supported ISO currency or null for unknown', () {
      expect(CurrencyCode.lookup('rsd'), CurrencyCode.rsd);
      expect(CurrencyCode.lookup('USD'), CurrencyCode.usd);
      expect(CurrencyCode.lookup('krw')?.minorUnitDigits, 0);
      expect(CurrencyCode.lookup('bhd')?.minorUnitDigits, 3);
      expect(CurrencyCode.lookup('khr')?.minorUnitDigits, 2);
      expect(CurrencyCode.lookup('kgs')?.minorUnitDigits, 2);
      expect(CurrencyCode.lookup('XYZ'), isNull);
      // Non-fiat / N.A. ISO-4217 codes remain excluded
      expect(CurrencyCode.lookup('XAU'), isNull);
      expect(CurrencyCode.lookup('XXX'), isNull);
    });

    test(
      'rejects malformed, unknown, and conflicting minorUnitDigits inputs',
      () {
        expect(() => CurrencyCode('eu'), throwsFormatException);
        expect(() => CurrencyCode('EURO'), throwsFormatException);
        expect(() => CurrencyCode('eur'), throwsFormatException);
        expect(() => CurrencyCode('EU1'), throwsFormatException);
        expect(() => CurrencyCode.parse(''), throwsFormatException);
        expect(() => CurrencyCode.parse('123'), throwsFormatException);
        expect(CurrencyCode.tryParse('bad!'), isNull);

        // Unknown / non-ISO codes rejected
        expect(() => CurrencyCode('XYZ'), throwsFormatException);
        expect(() => CurrencyCode.parse('foo'), throwsFormatException);
        expect(CurrencyCode.tryParse('XYZ'), isNull);

        // Conflicting minor-unit overrides rejected
        expect(
          () => CurrencyCode('JPY', minorUnitDigits: 2),
          throwsArgumentError,
        );
        expect(
          () => CurrencyCode.parse('EUR', minorUnitDigits: 3),
          throwsArgumentError,
        );
        expect(
          () => CurrencyCode('BHD', minorUnitDigits: 2),
          throwsArgumentError,
        );
        expect(CurrencyCode.tryParse('JPY', minorUnitDigits: 2), isNull);

        // Out-of-range minorUnitDigits rejected
        expect(
          () => CurrencyCode('EUR', minorUnitDigits: -1),
          throwsRangeError,
        );
        expect(() => CurrencyCode('EUR', minorUnitDigits: 5), throwsRangeError);
        expect(CurrencyCode.tryParse('EUR', minorUnitDigits: 5), isNull);
      },
    );

    test('supports equality, ordering, and authoritative JSON round-trip', () {
      expect(CurrencyCode('EUR'), CurrencyCode.eur);
      expect(CurrencyCode('EUR').hashCode, CurrencyCode.eur.hashCode);
      expect(CurrencyCode.eur.compareTo(CurrencyCode.usd), lessThan(0));

      for (final code in [
        'RSD',
        'JPY',
        'KRW',
        'BHD',
        'KWD',
        'CLF',
        'KHR',
        'KGS',
        'AFN',
        'DZD',
        'XCG',
        'ZWG',
        'UYW',
        'UYI',
      ]) {
        final original = CurrencyCode.parse(code);
        final roundTripped = CurrencyCode.fromJson(original.toJson());
        expect(roundTripped, original);
        expect(roundTripped.minorUnitDigits, original.minorUnitDigits);
      }

      expect(() => CurrencyCode.fromJson(42), throwsFormatException);
      expect(() => CurrencyCode.fromJson('XYZ'), throwsFormatException);
    });
  });
}
