import 'package:erwin/core/domain/domain.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  group('PeriodRange', () {
    test(
      'validates bounds, computes dayCount, and checks inclusive timestamps',
      () {
        final range = PeriodRange(
          start: LocalDate(2025, 3, 1),
          end: LocalDate(2025, 3, 31),
        );

        expect(range.dayCount, 31);
        expect(range.contains(LocalDate(2025, 2, 28)), isFalse);
        expect(range.contains(LocalDate(2025, 3, 1)), isTrue);
        expect(range.contains(LocalDate(2025, 3, 31)), isTrue);
        expect(range.contains(LocalDate(2025, 4, 1)), isFalse);

        // Edge timestamps: 00:00:00 on start and 23:59:59 on end (local & UTC)
        expect(range.containsDateTime(DateTime(2025, 3, 1, 0, 0, 0)), isTrue);
        expect(
          range.containsDateTime(DateTime(2025, 3, 31, 23, 59, 59)),
          isTrue,
        );
        expect(
          range.containsDateTime(DateTime.utc(2025, 3, 31, 23, 59, 59)),
          isTrue,
        );
        expect(
          range.containsDateTime(DateTime(2025, 2, 28, 23, 59, 59)),
          isFalse,
        );
        expect(range.containsDateTime(DateTime(2025, 4, 1, 0, 0, 0)), isFalse);

        expect(
          () => PeriodRange(
            start: LocalDate(2025, 3, 10),
            end: LocalDate(2025, 3, 9),
          ),
          throwsArgumentError,
        );
      },
    );
  });

  group('MonthlyInterval', () {
    test('handles standard calendar months and Dec 31 -> Jan 1 rollover', () {
      final monthly = MonthlyInterval();
      final dec = monthly.periodContaining(LocalDate(2025, 12, 31));
      expect(
        dec,
        PeriodRange(
          start: LocalDate(2025, 12, 1),
          end: LocalDate(2025, 12, 31),
        ),
      );

      final jan = monthly.nextPeriod(dec);
      expect(
        jan,
        PeriodRange(start: LocalDate(2026, 1, 1), end: LocalDate(2026, 1, 31)),
      );
      expect(monthly.previousPeriod(jan), dec);
    });

    test('clamps anchorDay 31 across Jan 31 -> Feb 28/29 -> Mar 31', () {
      final anchored = MonthlyInterval(anchorDay: 31);

      // Non-leap year 2025: Jan 31 -> Feb 28 -> Mar 31
      final jan2025 = anchored.periodContaining(LocalDate(2025, 1, 31));
      expect(
        jan2025,
        PeriodRange(start: LocalDate(2025, 1, 31), end: LocalDate(2025, 2, 27)),
      );

      final feb2025 = anchored.nextPeriod(jan2025);
      expect(
        feb2025,
        PeriodRange(start: LocalDate(2025, 2, 28), end: LocalDate(2025, 3, 30)),
      );

      final mar2025 = anchored.nextPeriod(feb2025);
      expect(
        mar2025,
        PeriodRange(start: LocalDate(2025, 3, 31), end: LocalDate(2025, 4, 29)),
      );
      expect(anchored.previousPeriod(mar2025), feb2025);
      expect(anchored.previousPeriod(feb2025), jan2025);

      // Leap year 2024: Jan 31 -> Feb 29 -> Mar 31
      final jan2024 = anchored.periodContaining(LocalDate(2024, 2, 15));
      expect(
        jan2024,
        PeriodRange(start: LocalDate(2024, 1, 31), end: LocalDate(2024, 2, 28)),
      );
      final feb2024 = anchored.nextPeriod(jan2024);
      expect(
        feb2024,
        PeriodRange(start: LocalDate(2024, 2, 29), end: LocalDate(2024, 3, 30)),
      );
      final mar2024 = anchored.nextPeriod(feb2024);
      expect(mar2024.start, LocalDate(2024, 3, 31));
    });
  });

  group('YearlyInterval', () {
    test('clamps Feb 29 anchor to Feb 28 on non-leap years', () {
      final yearly = YearlyInterval(anchorMonth: 2, anchorDay: 29);

      final leapPeriod = yearly.periodContaining(LocalDate(2024, 2, 29));
      expect(
        leapPeriod,
        PeriodRange(start: LocalDate(2024, 2, 29), end: LocalDate(2025, 2, 27)),
      );

      final next = yearly.nextPeriod(leapPeriod);
      expect(
        next,
        PeriodRange(start: LocalDate(2025, 2, 28), end: LocalDate(2026, 2, 27)),
      );
      expect(yearly.previousPeriod(next), leapPeriod);

      expect(
        () => YearlyInterval(anchorMonth: 2, anchorDay: 30),
        throwsRangeError,
      );
      expect(
        () => YearlyInterval(anchorMonth: 4, anchorDay: 31),
        throwsRangeError,
      );
    });
  });

  group('CustomFixedInterval', () {
    test(
      'returns fixed range for contained dates and rejects outside/stepping',
      () {
        final fixed = CustomFixedInterval(
          LocalDate(2025, 6, 1),
          LocalDate(2025, 6, 15),
        );

        final range = fixed.periodContaining(LocalDate(2025, 6, 10));
        expect(range.start, LocalDate(2025, 6, 1));
        expect(range.end, LocalDate(2025, 6, 15));
        expect(range.dayCount, 15);

        expect(
          () => fixed.periodContaining(LocalDate(2025, 6, 16)),
          throwsArgumentError,
        );
        expect(() => fixed.nextPeriod(range), throwsUnsupportedError);
        expect(() => fixed.previousPeriod(range), throwsUnsupportedError);
      },
    );
  });

  group('CustomRecurringDaysInterval', () {
    test(
      'steps bi-weekly (14-day) periods forward and backward seamlessly',
      () {
        final biWeekly = CustomRecurringDaysInterval(LocalDate(2025, 1, 6), 14);

        final p0 = biWeekly.periodContaining(LocalDate(2025, 1, 6));
        expect(
          p0,
          PeriodRange(
            start: LocalDate(2025, 1, 6),
            end: LocalDate(2025, 1, 19),
          ),
        );
        expect(p0.dayCount, 14);

        final p1 = biWeekly.nextPeriod(p0);
        expect(
          p1,
          PeriodRange(
            start: LocalDate(2025, 1, 20),
            end: LocalDate(2025, 2, 2),
          ),
        );

        // Date before anchorStart
        final prev = biWeekly.periodContaining(LocalDate(2025, 1, 5));
        expect(
          prev,
          PeriodRange(
            start: LocalDate(2024, 12, 23),
            end: LocalDate(2025, 1, 5),
          ),
        );
        expect(biWeekly.nextPeriod(prev), p0);
        expect(biWeekly.previousPeriod(p0), prev);

        expect(
          () => CustomRecurringDaysInterval(LocalDate(2025, 1, 1), 0),
          throwsArgumentError,
        );
      },
    );
  });

  group('CustomRecurringMonthsInterval', () {
    test('steps quarterly periods with anchor-day month-end clamping', () {
      final quarterly = CustomRecurringMonthsInterval(
        LocalDate(2025, 1, 31),
        3,
      );

      final q1 = quarterly.periodContaining(LocalDate(2025, 1, 31));
      expect(
        q1,
        PeriodRange(start: LocalDate(2025, 1, 31), end: LocalDate(2025, 4, 29)),
      );

      final q2 = quarterly.nextPeriod(q1);
      expect(
        q2,
        PeriodRange(start: LocalDate(2025, 4, 30), end: LocalDate(2025, 7, 30)),
      );

      final q3 = quarterly.nextPeriod(q2);
      expect(
        q3,
        PeriodRange(
          start: LocalDate(2025, 7, 31),
          end: LocalDate(2025, 10, 30),
        ),
      );

      expect(quarterly.previousPeriod(q3), q2);
      expect(quarterly.previousPeriod(q2), q1);

      // Date before anchorStart
      final prev = quarterly.previousPeriod(q1);
      expect(
        prev,
        PeriodRange(
          start: LocalDate(2024, 10, 31),
          end: LocalDate(2025, 1, 30),
        ),
      );
      expect(quarterly.periodContaining(LocalDate(2024, 11, 15)), prev);
    });
  });

  group('Recurring PeriodInterval LocalDate min/max bounds', () {
    test('MonthlyInterval intersects cleanly with LocalDate.min and max', () {
      final standard = MonthlyInterval();
      final maxPeriod = standard.periodContaining(LocalDate.max);
      expect(
        maxPeriod,
        PeriodRange(start: LocalDate(9999, 12, 1), end: LocalDate.max),
      );
      expect(() => standard.nextPeriod(maxPeriod), throwsRangeError);

      final midMonth = MonthlyInterval(anchorDay: 15);
      final upperAnchored = midMonth.periodContaining(LocalDate.max);
      expect(
        upperAnchored,
        PeriodRange(start: LocalDate(9999, 12, 15), end: LocalDate.max),
      );
      expect(() => midMonth.nextPeriod(upperAnchored), throwsRangeError);

      final lowerAnchored = midMonth.periodContaining(LocalDate(1, 1, 5));
      expect(
        lowerAnchored,
        PeriodRange(start: LocalDate.min, end: LocalDate(1, 1, 14)),
      );
      expect(() => midMonth.previousPeriod(lowerAnchored), throwsRangeError);
    });

    test('YearlyInterval intersects cleanly with LocalDate.min and max', () {
      final standard = YearlyInterval();
      final maxPeriod = standard.periodContaining(LocalDate.max);
      expect(
        maxPeriod,
        PeriodRange(start: LocalDate(9999, 1, 1), end: LocalDate.max),
      );
      expect(() => standard.nextPeriod(maxPeriod), throwsRangeError);

      final marchAnchored = YearlyInterval(anchorMonth: 3, anchorDay: 1);
      final lowerPeriod = marchAnchored.periodContaining(LocalDate(1, 2, 1));
      expect(
        lowerPeriod,
        PeriodRange(start: LocalDate.min, end: LocalDate(1, 2, 28)),
      );
      expect(() => marchAnchored.previousPeriod(lowerPeriod), throwsRangeError);
    });

    test('CustomRecurringDaysInterval intersects cleanly with min and max', () {
      final biWeekly = CustomRecurringDaysInterval(LocalDate(2025, 1, 6), 14);

      final upper = biWeekly.periodContaining(LocalDate.max);
      expect(upper.end, LocalDate.max);
      expect(upper.contains(LocalDate.max), isTrue);
      expect(() => biWeekly.nextPeriod(upper), throwsRangeError);

      final lower = biWeekly.periodContaining(LocalDate.min);
      expect(lower.start, LocalDate.min);
      expect(lower.contains(LocalDate.min), isTrue);
      expect(() => biWeekly.previousPeriod(lower), throwsRangeError);
    });

    test(
      'CustomRecurringMonthsInterval intersects cleanly with min and max',
      () {
        final quarterly = CustomRecurringMonthsInterval(
          LocalDate(2025, 1, 31),
          3,
        );

        final upper = quarterly.periodContaining(LocalDate.max);
        expect(upper.end, LocalDate.max);
        expect(upper.contains(LocalDate.max), isTrue);
        expect(() => quarterly.nextPeriod(upper), throwsRangeError);

        final lower = quarterly.periodContaining(LocalDate.min);
        expect(lower.start, LocalDate.min);
        expect(lower.contains(LocalDate.min), isTrue);
        expect(() => quarterly.previousPeriod(lower), throwsRangeError);
      },
    );

    test(
      'CustomRecurringDaysInterval avoids int64 overflow before clipping',
      () {
        const maxInt64 = 9223372036854775807;

        final beforeAnchor = CustomRecurringDaysInterval(
          LocalDate(1, 1, 3),
          maxInt64,
        ).periodContaining(LocalDate.min);
        expect(beforeAnchor.start, LocalDate.min);
        expect(beforeAnchor.end, LocalDate(1, 1, 2));

        final fullSpan = CustomRecurringDaysInterval(
          LocalDate.min,
          maxInt64,
        ).periodContaining(LocalDate.min);
        expect(fullSpan.start, LocalDate.min);
        expect(fullSpan.end, LocalDate.max);

        final nearMax = CustomRecurringDaysInterval(
          LocalDate(9999, 12, 29),
          maxInt64,
        ).periodContaining(LocalDate.max);
        expect(nearMax.start, LocalDate(9999, 12, 29));
        expect(nearMax.end, LocalDate.max);
      },
    );

    test(
      'CustomRecurringMonthsInterval avoids int64 overflow before clipping',
      () {
        const maxInt64 = 9223372036854775807;

        final fullSpan = CustomRecurringMonthsInterval(
          LocalDate.min,
          maxInt64,
        ).periodContaining(LocalDate.min);
        expect(fullSpan.start, LocalDate.min);
        expect(fullSpan.end, LocalDate.max);

        final beforeAnchorMonth = CustomRecurringMonthsInterval(
          LocalDate(1, 2, 1),
          maxInt64,
        ).periodContaining(LocalDate.min);
        expect(beforeAnchorMonth.start, LocalDate.min);
        expect(beforeAnchorMonth.end, LocalDate(1, 1, 31));

        final beforeAnchorDay = CustomRecurringMonthsInterval(
          LocalDate(1, 1, 15),
          maxInt64,
        ).periodContaining(LocalDate.min);
        expect(beforeAnchorDay.start, LocalDate.min);
        expect(beforeAnchorDay.end, LocalDate(1, 1, 14));
      },
    );
  });

  group('CarryOverCalculator', () {
    const base = Money(minorUnits: 50000, currency: CurrencyCode.eur);
    const surplus = Money(minorUnits: 12000, currency: CurrencyCode.eur);
    const deficit = Money(minorUnits: -8000, currency: CurrencyCode.eur);
    const zero = Money.zero(CurrencyCode.eur);

    test('CarryOverPolicy.none ignores surplus, deficit, and zero', () {
      for (final prev in [surplus, deficit, zero]) {
        final result = CarryOverCalculator.computeEffectiveBudget(
          baseBudget: base,
          previousPeriodNet: prev,
          policy: CarryOverPolicy.none,
        );
        expect(result.carriedAmount, zero);
        expect(result.effectiveBudget, base);
      }
    });

    test('CarryOverPolicy.carrySurplusOnly carries positive net only', () {
      final withSurplus = CarryOverCalculator.computeEffectiveBudget(
        baseBudget: base,
        previousPeriodNet: surplus,
        policy: CarryOverPolicy.carrySurplusOnly,
      );
      expect(withSurplus.carriedAmount, surplus);
      expect(
        withSurplus.effectiveBudget,
        const Money(minorUnits: 62000, currency: CurrencyCode.eur),
      );

      final withDeficit = CarryOverCalculator.computeEffectiveBudget(
        baseBudget: base,
        previousPeriodNet: deficit,
        policy: CarryOverPolicy.carrySurplusOnly,
      );
      expect(withDeficit.carriedAmount, zero);
      expect(withDeficit.effectiveBudget, base);

      final withZero = CarryOverCalculator.computeEffectiveBudget(
        baseBudget: base,
        previousPeriodNet: zero,
        policy: CarryOverPolicy.carrySurplusOnly,
      );
      expect(withZero.carriedAmount, zero);
      expect(withZero.effectiveBudget, base);
    });

    test(
      'CarryOverPolicy.carrySurplusAndDeficit carries both surplus and deficit',
      () {
        final withSurplus = CarryOverCalculator.computeEffectiveBudget(
          baseBudget: base,
          previousPeriodNet: surplus,
          policy: CarryOverPolicy.carrySurplusAndDeficit,
        );
        expect(withSurplus.carriedAmount, surplus);
        expect(
          withSurplus.effectiveBudget,
          const Money(minorUnits: 62000, currency: CurrencyCode.eur),
        );

        final withDeficit = CarryOverCalculator.computeEffectiveBudget(
          baseBudget: base,
          previousPeriodNet: deficit,
          policy: CarryOverPolicy.carrySurplusAndDeficit,
        );
        expect(withDeficit.carriedAmount, deficit);
        expect(
          withDeficit.effectiveBudget,
          const Money(minorUnits: 42000, currency: CurrencyCode.eur),
        );

        final withZero = CarryOverCalculator.computeEffectiveBudget(
          baseBudget: base,
          previousPeriodNet: zero,
          policy: CarryOverPolicy.carrySurplusAndDeficit,
        );
        expect(withZero.carriedAmount, zero);
        expect(withZero.effectiveBudget, base);
      },
    );

    test('throws CurrencyMismatchException on mismatched currencies', () {
      const usdNet = Money(minorUnits: 5000, currency: CurrencyCode.usd);
      for (final policy in CarryOverPolicy.values) {
        expect(
          () => CarryOverCalculator.computeEffectiveBudget(
            baseBudget: base,
            previousPeriodNet: usdNet,
            policy: policy,
          ),
          throwsA(isA<CurrencyMismatchException>()),
        );
      }
    });
  });
}
