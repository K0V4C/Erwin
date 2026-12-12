import 'package:erwin/core/domain/domain.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  group('LocalDate', () {
    test('validates calendar dates including leap years', () {
      expect(LocalDate.isLeapYear(2024), isTrue);
      expect(LocalDate.isLeapYear(2025), isFalse);
      expect(LocalDate.isLeapYear(2000), isTrue);
      expect(LocalDate.isLeapYear(1900), isFalse);

      expect(LocalDate.daysInMonth(2024, 2), 29);
      expect(LocalDate.daysInMonth(2025, 2), 28);
      expect(LocalDate.daysInMonth(2025, 4), 30);
      expect(LocalDate.daysInMonth(2025, 12), 31);

      expect(LocalDate(2024, 2, 29).toIsoString(), '2024-02-29');
      expect(() => LocalDate(2025, 2, 29), throwsRangeError);
      expect(() => LocalDate(2025, 4, 31), throwsRangeError);
      expect(() => LocalDate(2025, 13, 1), throwsRangeError);
      expect(() => LocalDate(2025, 0, 1), throwsRangeError);
      expect(() => LocalDate(0, 1, 1), throwsRangeError);
    });

    test('addDays handles year rollovers and leap days accurately', () {
      expect(LocalDate(2025, 12, 31).addDays(1), LocalDate(2026, 1, 1));
      expect(LocalDate(2026, 1, 1).addDays(-1), LocalDate(2025, 12, 31));
      expect(LocalDate(2024, 2, 28).addDays(1), LocalDate(2024, 2, 29));
      expect(LocalDate(2024, 2, 29).addDays(1), LocalDate(2024, 3, 1));
      expect(LocalDate(2025, 2, 28).addDays(1), LocalDate(2025, 3, 1));
      expect(LocalDate(2024, 1, 1).daysUntil(LocalDate(2025, 1, 1)), 366);
      expect(LocalDate(2025, 1, 1).daysUntil(LocalDate(2026, 1, 1)), 365);
    });

    test('addMonthsClamped clamps month-end and respects anchorDay', () {
      final jan31NonLeap = LocalDate(2025, 1, 31);
      final feb28 = jan31NonLeap.addMonthsClamped(1);
      expect(feb28, LocalDate(2025, 2, 28));
      expect(feb28.addMonthsClamped(1, anchorDay: 31), LocalDate(2025, 3, 31));

      final jan31Leap = LocalDate(2024, 1, 31);
      final feb29 = jan31Leap.addMonthsClamped(1);
      expect(feb29, LocalDate(2024, 2, 29));
      expect(feb29.addMonthsClamped(1, anchorDay: 31), LocalDate(2024, 3, 31));

      // Backwards across year boundary
      expect(
        LocalDate(2025, 1, 31).addMonthsClamped(-1),
        LocalDate(2024, 12, 31),
      );
      expect(
        LocalDate(2025, 3, 31).addMonthsClamped(-1),
        LocalDate(2025, 2, 28),
      );
    });

    test('addYearsClamped clamps Feb 29 to Feb 28 on non-leap years', () {
      expect(LocalDate(2024, 2, 29).addYearsClamped(1), LocalDate(2025, 2, 28));
      expect(LocalDate(2024, 2, 29).addYearsClamped(4), LocalDate(2028, 2, 29));
      expect(
        LocalDate(2024, 2, 29).addYearsClamped(-1),
        LocalDate(2023, 2, 28),
      );
    });

    test('parse, toIsoString, and isInInclusiveRange work strictly', () {
      final date = LocalDate.parse('2025-07-04');
      expect(date, LocalDate(2025, 7, 4));
      expect(date.toIsoString(), '2025-07-04');
      expect(LocalDate.fromJson(date.toJson()), date);

      expect(
        date.isInInclusiveRange(LocalDate(2025, 7, 4), LocalDate(2025, 7, 10)),
        isTrue,
      );
      expect(
        date.isInInclusiveRange(LocalDate(2025, 7, 1), LocalDate(2025, 7, 4)),
        isTrue,
      );
      expect(
        date.isInInclusiveRange(LocalDate(2025, 7, 5), LocalDate(2025, 7, 10)),
        isFalse,
      );

      expect(() => LocalDate.parse('2025-02-29'), throwsFormatException);
      expect(() => LocalDate.parse('2025-7-4'), throwsFormatException);
      expect(() => LocalDate.parse('2025/07/04'), throwsFormatException);
      expect(LocalDate.tryParse('bad'), isNull);
    });
  });
}
