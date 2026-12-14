import 'package:erwin/l10n/app_localizations_en.dart';
import 'package:erwin/l10n/app_localizations_sr.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  final en = AppLocalizationsEn();
  final srLatn = AppLocalizationsSrLatn();
  final srCyrl = AppLocalizationsSr();

  group('ICU pluralization for transactionCount', () {
    test('English singular and plural branches', () {
      expect(en.transactionCount(0), 'No transactions');
      expect(en.transactionCount(1), '1 transaction');
      expect(en.transactionCount(2), '2 transactions');
      expect(en.transactionCount(3), '3 transactions');
      expect(en.transactionCount(4), '4 transactions');
      expect(en.transactionCount(5), '5 transactions');
      expect(en.transactionCount(11), '11 transactions');
      expect(en.transactionCount(21), '21 transactions');
      expect(en.transactionCount(101), '101 transactions');
    });

    test('Serbian Latin one / few / other Slavic plural rules across all boundary counts', () {
      const expected = <int, String>{
        0: 'Nema transakcija',
        1: '1 transakcija',
        2: '2 transakcije',
        3: '3 transakcije',
        4: '4 transakcije',
        5: '5 transakcija',
        11: '11 transakcija',
        12: '12 transakcija',
        14: '14 transakcija',
        19: '19 transakcija',
        20: '20 transakcija',
        21: '21 transakcija',
        22: '22 transakcije',
        23: '23 transakcije',
        24: '24 transakcije',
        25: '25 transakcija',
        100: '100 transakcija',
        101: '101 transakcija',
        102: '102 transakcije',
        103: '103 transakcije',
        104: '104 transakcije',
        111: '111 transakcija',
        112: '112 transakcija',
        114: '114 transakcija',
      };

      for (final entry in expected.entries) {
        expect(
          srLatn.transactionCount(entry.key),
          entry.value,
          reason: 'sr_Latn transactionCount(${entry.key})',
        );
      }
    });

    test('Serbian Cyrillic one / few / other Slavic plural rules across all boundary counts', () {
      const expected = <int, String>{
        0: 'Нема трансакција',
        1: '1 трансакција',
        2: '2 трансакције',
        3: '3 трансакције',
        4: '4 трансакције',
        5: '5 трансакција',
        11: '11 трансакција',
        12: '12 трансакција',
        14: '14 трансакција',
        19: '19 трансакција',
        20: '20 трансакција',
        21: '21 трансакција',
        22: '22 трансакције',
        23: '23 трансакције',
        24: '24 трансакције',
        25: '25 трансакција',
        100: '100 трансакција',
        101: '101 трансакција',
        102: '102 трансакције',
        103: '103 трансакције',
        104: '104 трансакције',
        111: '111 трансакција',
        112: '112 трансакција',
        114: '114 трансакција',
      };

      for (final entry in expected.entries) {
        expect(
          srCyrl.transactionCount(entry.key),
          entry.value,
          reason: 'sr transactionCount(${entry.key})',
        );
      }
    });
  });

  group('ICU pluralization for itemCount', () {
    test('English singular and plural branches', () {
      expect(en.itemCount(0), 'No items');
      expect(en.itemCount(1), '1 item');
      expect(en.itemCount(2), '2 items');
      expect(en.itemCount(11), '11 items');
      expect(en.itemCount(21), '21 items');
    });

    test('Serbian Latin one / few / other Slavic plural rules across all boundary counts', () {
      const expected = <int, String>{
        0: 'Nema stavki',
        1: '1 stavka',
        2: '2 stavke',
        3: '3 stavke',
        4: '4 stavke',
        5: '5 stavki',
        11: '11 stavki',
        12: '12 stavki',
        14: '14 stavki',
        19: '19 stavki',
        20: '20 stavki',
        21: '21 stavka',
        22: '22 stavke',
        23: '23 stavke',
        24: '24 stavke',
        25: '25 stavki',
        100: '100 stavki',
        101: '101 stavka',
        102: '102 stavke',
        103: '103 stavke',
        104: '104 stavke',
        111: '111 stavki',
        112: '112 stavki',
        114: '114 stavki',
      };

      for (final entry in expected.entries) {
        expect(
          srLatn.itemCount(entry.key),
          entry.value,
          reason: 'sr_Latn itemCount(${entry.key})',
        );
      }
    });

    test('Serbian Cyrillic one / few / other Slavic plural rules across all boundary counts', () {
      const expected = <int, String>{
        0: 'Нема ставки',
        1: '1 ставка',
        2: '2 ставке',
        3: '3 ставке',
        4: '4 ставке',
        5: '5 ставки',
        11: '11 ставки',
        12: '12 ставки',
        14: '14 ставки',
        19: '19 ставки',
        20: '20 ставки',
        21: '21 ставка',
        22: '22 ставке',
        23: '23 ставке',
        24: '24 ставке',
        25: '25 ставки',
        100: '100 ставки',
        101: '101 ставка',
        102: '102 ставке',
        103: '103 ставке',
        104: '104 ставке',
        111: '111 ставки',
        112: '112 ставки',
        114: '114 ставки',
      };

      for (final entry in expected.entries) {
        expect(
          srCyrl.itemCount(entry.key),
          entry.value,
          reason: 'sr itemCount(${entry.key})',
        );
      }
    });
  });
}
