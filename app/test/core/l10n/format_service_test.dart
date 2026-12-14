import 'package:erwin/core/domain/currency.dart';
import 'package:erwin/core/domain/local_date.dart';
import 'package:erwin/core/domain/money.dart';
import 'package:erwin/core/domain/period_interval.dart';
import 'package:erwin/core/l10n/l10n.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  setUpAll(() async {
    await FormatService.ensureInitialized();
  });

  group('FormatService.formatMoney', () {
    test('formats RSD with 2 decimal digits across all Phase A locales', () {
      const money = Money(minorUnits: 123456, currency: CurrencyCode.rsd);

      expect(
        FormatService(intlLocale: 'en_US').formatMoney(money),
        'RSD\u00A01,234.56',
      );
      expect(
        FormatService(intlLocale: 'en_GB').formatMoney(money),
        'RSD\u00A01,234.56',
      );
      expect(
        FormatService(intlLocale: 'sr_Latn').formatMoney(money),
        '1.234,56\u00A0RSD',
      );
      expect(
        FormatService(intlLocale: 'sr').formatMoney(money),
        '1.234,56\u00A0РСД',
      );
    });

    test('formats EUR across English and Serbian locales', () {
      const money = Money(minorUnits: 123456, currency: CurrencyCode.eur);

      expect(
        FormatService(intlLocale: 'en_US').formatMoney(money),
        '€1,234.56',
      );
      expect(
        FormatService(intlLocale: 'en_GB').formatMoney(money),
        '€1,234.56',
      );
      expect(
        FormatService(intlLocale: 'sr_Latn').formatMoney(money),
        '1.234,56\u00A0€',
      );
      expect(
        FormatService(intlLocale: 'sr').formatMoney(money),
        '1.234,56\u00A0€',
      );
    });

    test(
      'formats USD, GBP, ALL, JPY, and KWD with exact minor unit digits',
      () {
        final enUs = FormatService(intlLocale: 'en_US');
        final srLatn = FormatService(intlLocale: 'sr_Latn');
        final srCyrl = FormatService(intlLocale: 'sr');

        expect(
          enUs.formatMoney(
            const Money(minorUnits: 98765, currency: CurrencyCode.usd),
          ),
          r'$987.65',
        );
        expect(
          enUs.formatMoney(
            const Money(minorUnits: 98765, currency: CurrencyCode.gbp),
          ),
          '£987.65',
        );
        expect(
          enUs.formatMoney(
            const Money(minorUnits: 123450, currency: CurrencyCode.all),
          ),
          'ALL\u00A01,234.50',
        );
        expect(
          srLatn.formatMoney(
            const Money(minorUnits: 123450, currency: CurrencyCode.all),
          ),
          '1.234,50\u00A0ALL',
        );
        expect(
          enUs.formatMoney(
            const Money(minorUnits: 12345, currency: CurrencyCode.jpy),
          ),
          'JPY\u00A012,345',
        );
        expect(
          srCyrl.formatMoney(
            const Money(minorUnits: 12345, currency: CurrencyCode.jpy),
          ),
          '12.345\u00A0JPY',
        );
        expect(
          enUs.formatMoney(
            const Money(minorUnits: 1234567, currency: CurrencyCode.kwd),
          ),
          'KWD\u00A01,234.567',
        );
        expect(
          srLatn.formatMoney(
            const Money(minorUnits: 1234567, currency: CurrencyCode.kwd),
          ),
          '1.234,567\u00A0KWD',
        );
      },
    );

    test('handles negative amounts, Money.zero, and compactWhole option', () {
      final enUs = FormatService(intlLocale: 'en_US');
      final srLatn = FormatService(intlLocale: 'sr_Latn');

      const negativeEur = Money(minorUnits: -4250, currency: CurrencyCode.eur);
      expect(enUs.formatMoney(negativeEur), '-€42.50');
      expect(srLatn.formatMoney(negativeEur), '-42,50\u00A0€');

      expect(
        enUs.formatMoney(const Money.zero(CurrencyCode.rsd)),
        'RSD\u00A00.00',
      );
      expect(
        srLatn.formatMoney(const Money.zero(CurrencyCode.rsd)),
        '0,00\u00A0RSD',
      );

      const wholeRsd = Money(minorUnits: 120000, currency: CurrencyCode.rsd);
      const fractionalRsd = Money(
        minorUnits: 120050,
        currency: CurrencyCode.rsd,
      );
      expect(enUs.formatMoney(wholeRsd, compactWhole: true), 'RSD\u00A01,200');
      expect(
        enUs.formatMoney(fractionalRsd, compactWhole: true),
        'RSD\u00A01,200.50',
      );
      expect(
        srLatn.formatMoney(wholeRsd, compactWhole: true),
        '1.200\u00A0RSD',
      );
      expect(
        srLatn.formatMoney(fractionalRsd, compactWhole: true),
        '1.200,50\u00A0RSD',
      );
    });

    test('preserves exact precision for values larger than 2^53', () {
      const huge = Money(
        minorUnits: 9007199254740995,
        currency: CurrencyCode.eur,
      );

      expect(
        FormatService(intlLocale: 'en_US').formatMoney(huge),
        '€90,071,992,547,409.95',
      );
      expect(
        FormatService(intlLocale: 'sr_Latn').formatMoney(huge),
        '90.071.992.547.409,95\u00A0€',
      );
    });
  });

  group('FormatService numbers and percentages', () {
    test('formats integers and decimals per locale', () {
      final enUs = FormatService(intlLocale: 'en_US');
      final srLatn = FormatService(intlLocale: 'sr_Latn');

      expect(enUs.formatInteger(1234567), '1,234,567');
      expect(srLatn.formatInteger(1234567), '1.234.567');
      expect(enUs.formatInteger(-4200), '-4,200');
      expect(srLatn.formatInteger(-4200), '-4.200');

      expect(
        enUs.formatDecimal(1234.5, minFractionDigits: 2, maxFractionDigits: 2),
        '1,234.50',
      );
      expect(
        srLatn.formatDecimal(
          1234.5,
          minFractionDigits: 2,
          maxFractionDigits: 2,
        ),
        '1.234,50',
      );
    });

    test('formats percentages with includeSign and normalizes -0.0', () {
      final enUs = FormatService(intlLocale: 'en_US');
      final srLatn = FormatService(intlLocale: 'sr_Latn');

      expect(enUs.formatPercentage(0.042, includeSign: true), '+4.2%');
      expect(srLatn.formatPercentage(0.042, includeSign: true), '+4,2%');
      expect(enUs.formatPercentage(-0.125), '-12.5%');
      expect(srLatn.formatPercentage(-0.125), '-12,5%');
      expect(enUs.formatPercentage(-0.0), '0.0%');
      expect(srLatn.formatPercentage(-0.0, includeSign: true), '0,0%');
      expect(enUs.formatPercentage(0.0, includeSign: true), '0.0%');
      expect(srLatn.formatPercentage(0.0, includeSign: true), '0,0%');
      expect(enUs.formatPercentage(0.0001, includeSign: true), '+0.0%');
      expect(srLatn.formatPercentage(0.0001, includeSign: true), '+0,0%');
      expect(enUs.formatPercentage(-0.0001), '0.0%');
      expect(enUs.formatPercentage(-0.0001, includeSign: true), '0.0%');
      expect(srLatn.formatPercentage(-0.0001, includeSign: true), '0,0%');
    });
  });

  group('FormatService dates, periods, and times', () {
    final sampleDate = LocalDate(2026, 12, 5);

    test('formats compact tabular dates per locale', () {
      expect(
        FormatService(intlLocale: 'en_US').formatDate(sampleDate),
        '12/05/2026',
      );
      expect(
        FormatService(intlLocale: 'en_GB').formatDate(sampleDate),
        '05/12/2026',
      );
      expect(
        FormatService(intlLocale: 'sr_Latn').formatDate(sampleDate),
        '05.12.2026.',
      );
      expect(
        FormatService(intlLocale: 'sr').formatDate(sampleDate),
        '05.12.2026.',
      );
    });

    test('formats medium prose dates and month-year with exact strings across all 4 locales', () {
      expect(
        FormatService(intlLocale: 'en_US').formatMediumDate(sampleDate),
        'Dec 5, 2026',
      );
      expect(
        FormatService(intlLocale: 'en_GB').formatMediumDate(sampleDate),
        '5 Dec 2026',
      );
      expect(
        FormatService(intlLocale: 'sr_Latn').formatMediumDate(sampleDate),
        '5. dec 2026.',
      );
      expect(
        FormatService(intlLocale: 'sr').formatMediumDate(sampleDate),
        '5. дец 2026.',
      );

      // Verify timezone-sensitive calendar dates (e.g. Pacific/Apia 2011-12-30)
      // format using UTC without shifting the calendar day.
      final apiaDate = LocalDate(2011, 12, 30);
      expect(
        FormatService(intlLocale: 'en_US').formatMediumDate(apiaDate),
        'Dec 30, 2011',
      );
      expect(
        FormatService(intlLocale: 'en_GB').formatMediumDate(apiaDate),
        '30 Dec 2011',
      );
      expect(
        FormatService(intlLocale: 'sr_Latn').formatMediumDate(apiaDate),
        '30. dec 2011.',
      );
      expect(
        FormatService(intlLocale: 'sr').formatMediumDate(apiaDate),
        '30. дец 2011.',
      );
      expect(
        FormatService(intlLocale: 'en_US').formatMonthYear(apiaDate),
        'December 2011',
      );
      expect(
        FormatService(intlLocale: 'en_GB').formatMonthYear(apiaDate),
        'December 2011',
      );
      expect(
        FormatService(intlLocale: 'sr_Latn').formatMonthYear(apiaDate),
        'decembar 2011.',
      );
      expect(
        FormatService(intlLocale: 'sr').formatMonthYear(apiaDate),
        'децембар 2011.',
      );
    });

    test('formats PeriodRange for single day, leap-year month, full year, and custom range', () {
      final enUs = FormatService(intlLocale: 'en_US');
      final srLatn = FormatService(intlLocale: 'sr_Latn');

      expect(
        enUs.formatPeriod(
          PeriodRange(
            start: LocalDate(2026, 5, 14),
            end: LocalDate(2026, 5, 14),
          ),
        ),
        enUs.formatDate(LocalDate(2026, 5, 14)),
      );

      final leapMonthEn = enUs.formatPeriod(
        PeriodRange(start: LocalDate(2024, 2, 1), end: LocalDate(2024, 2, 29)),
      );
      expect(leapMonthEn, 'February 2024');

      expect(
        srLatn.formatPeriod(
          PeriodRange(
            start: LocalDate(2026, 1, 1),
            end: LocalDate(2026, 12, 31),
          ),
        ),
        '2026',
      );

      expect(
        srLatn.formatPeriod(
          PeriodRange(
            start: LocalDate(2026, 5, 1),
            end: LocalDate(2026, 5, 15),
          ),
        ),
        '01.05.2026. – 15.05.2026.',
      );
    });

    test('formatTime respects hour-cycle precedence across all 4 locales', () {
      final afternoon = DateTime(2026, 5, 14, 15, 30);

      expect(
        FormatService(intlLocale: 'en_US').formatTime(afternoon),
        '3:30\u202FPM',
      );
      expect(FormatService(intlLocale: 'en_GB').formatTime(afternoon), '15:30');
      expect(
        FormatService(intlLocale: 'sr_Latn').formatTime(afternoon),
        '15:30',
      );
      expect(FormatService(intlLocale: 'sr').formatTime(afternoon), '15:30');

      expect(
        FormatService(intlLocale: 'en_US')
            .formatTime(afternoon, alwaysUse24HourFormat: true),
        '15:30',
      );

      expect(
        FormatService(
          intlLocale: 'sr_Latn',
          use24HourClockOverride: false,
        ).formatTime(afternoon, alwaysUse24HourFormat: true),
        '3:30\u202FPM',
      );
      expect(
        FormatService(
          intlLocale: 'en_US',
          use24HourClockOverride: true,
        ).formatTime(afternoon, alwaysUse24HourFormat: false),
        '15:30',
      );
    });
  });

  group('FormatService defensive intlLocale normalization', () {
    test(
      'normalizes hyphenated, script, region, and unknown locale tags safely',
      () {
        const money = Money(minorUnits: 123456, currency: CurrencyCode.rsd);

        expect(
          FormatService(intlLocale: 'sr-Cyrl').formatMoney(money),
          '1.234,56\u00A0РСД',
        );
        expect(
          FormatService(intlLocale: 'sr-Latn-ME').formatMoney(money),
          '1.234,56\u00A0RSD',
        );
        expect(
          FormatService(intlLocale: 'en-ZA').formatDate(LocalDate(2026, 12, 5)),
          '12/05/2026',
        );
        expect(
          FormatService(intlLocale: 'zz-UNKNOWN').formatMoney(money),
          'RSD\u00A01,234.56',
        );
      },
    );
  });
}
