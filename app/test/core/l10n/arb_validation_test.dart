import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';

/// Validates the English template ARB bundle and translated locale bundles.
/// Returns a list of human-readable errors (empty when valid).
List<String> validateArbBundles({
  required Map<String, dynamic> template,
  required Map<String, Map<String, dynamic>> locales,
}) {
  final errors = <String>[];
  final templateKeys = template.keys
      .where((key) => !key.startsWith('@'))
      .toSet();

  for (final key in templateKeys) {
    final value = template[key];
    if (value is! String || value.trim().isEmpty) {
      errors.add('en:$key must be a non-empty string');
      continue;
    }
    _checkBannedMarkers(errors, locale: 'en', key: key, value: value);
    if (!_hasBalancedBraces(value)) {
      errors.add('en:$key has unbalanced ICU braces');
    }

    final metadata = template['@$key'];
    final description = metadata is Map<String, dynamic>
        ? metadata['description']
        : null;
    if (description is! String || description.trim().isEmpty) {
      errors.add('en:$key missing @key metadata description');
    }

    final declaredPlaceholders = _declaredPlaceholders(template, key);
    final templatePlaceholders = _extractPlaceholders(value);
    _checkPlaceholderParity(
      errors,
      locale: 'en',
      key: key,
      expected: declaredPlaceholders,
      actual: templatePlaceholders,
    );

    if (value.contains(', plural,')) {
      if (!value.contains('=0{') ||
          !value.contains('one{') ||
          !value.contains('other{')) {
        errors.add(
          'en:$key English plural must include =0{}, one{}, and other{} branches',
        );
      }
    }
  }

  for (final entry in locales.entries) {
    final locale = entry.key;
    final bundle = entry.value;
    final keys = bundle.keys.where((key) => !key.startsWith('@')).toSet();

    for (final missing in templateKeys.difference(keys)) {
      errors.add('$locale: missing key "$missing"');
    }
    for (final extra in keys.difference(templateKeys)) {
      errors.add('$locale: unexpected extra key "$extra"');
    }

    for (final key in templateKeys.intersection(keys)) {
      final value = bundle[key];
      if (value is! String || value.trim().isEmpty) {
        errors.add('$locale:$key must be a non-empty string');
        continue;
      }
      _checkBannedMarkers(errors, locale: locale, key: key, value: value);
      if (!_hasBalancedBraces(value)) {
        errors.add('$locale:$key has unbalanced ICU braces');
      }

      final declaredPlaceholders = _declaredPlaceholders(template, key);
      final actualPlaceholders = _extractPlaceholders(value);
      _checkPlaceholderParity(
        errors,
        locale: locale,
        key: key,
        expected: declaredPlaceholders,
        actual: actualPlaceholders,
      );

      final templateValue = template[key];
      if (templateValue is String && templateValue.contains(', plural,')) {
        if (!value.contains(', plural,')) {
          errors.add('$locale:$key missing ICU plural expression');
        } else if (locale.startsWith('sr')) {
          if (!value.contains('=0{') ||
              !value.contains('one{') ||
              !value.contains('few{') ||
              !value.contains('other{')) {
            errors.add(
              '$locale:$key Serbian plural must include =0{}, one{}, few{}, and other{} branches',
            );
          }
        }
      }
    }
  }

  return errors;
}

void _checkBannedMarkers(
  List<String> errors, {
  required String locale,
  required String key,
  required String value,
}) {
  if (value.contains('TODO')) {
    errors.add('$locale:$key contains TODO');
  }
  if (value.contains('FIXME')) {
    errors.add('$locale:$key contains FIXME');
  }
}

void _checkPlaceholderParity(
  List<String> errors, {
  required String locale,
  required String key,
  required Set<String> expected,
  required Set<String> actual,
}) {
  for (final placeholder in expected) {
    if (!actual.contains(placeholder)) {
      errors.add('$locale:$key missing placeholder "{$placeholder}"');
    }
  }
  for (final placeholder in actual) {
    if (!expected.contains(placeholder)) {
      errors.add('$locale:$key unexpected placeholder "{$placeholder}"');
    }
  }
}

bool _hasBalancedBraces(String value) {
  var depth = 0;
  for (var i = 0; i < value.length; i++) {
    final char = value[i];
    if (char == '{') {
      depth++;
    } else if (char == '}') {
      depth--;
      if (depth < 0) {
        return false;
      }
    }
  }
  return depth == 0;
}

Set<String> _declaredPlaceholders(Map<String, dynamic> template, String key) {
  final metadata = template['@$key'];
  if (metadata is! Map<String, dynamic>) {
    return const {};
  }
  final placeholders = metadata['placeholders'];
  if (placeholders is! Map<String, dynamic>) {
    return const {};
  }
  return placeholders.keys.toSet();
}

Set<String> _extractPlaceholders(String value) {
  final result = <String>{};
  final pluralHeader = RegExp(r'\{([A-Za-z_][A-Za-z0-9_]*)\s*,\s*plural\s*,');
  for (final match in pluralHeader.allMatches(value)) {
    result.add(match.group(1)!);
  }
  final simplePlaceholder = RegExp(r'\{([A-Za-z_][A-Za-z0-9_]*)\}');
  for (final match in simplePlaceholder.allMatches(value)) {
    result.add(match.group(1)!);
  }
  return result;
}

Map<String, dynamic> _readArb(String relativePath) {
  final file = File(relativePath);
  expect(
    file.existsSync(),
    isTrue,
    reason: 'Expected ARB file at $relativePath',
  );
  return jsonDecode(file.readAsStringSync()) as Map<String, dynamic>;
}

void main() {
  group('Shipped Phase A ARB validation', () {
    test('app_en.arb, app_sr_Latn.arb, and app_sr.arb have complete parity and valid ICU syntax', () {
      final en = _readArb('lib/l10n/app_en.arb');
      final srLatn = _readArb('lib/l10n/app_sr_Latn.arb');
      final srCyrl = _readArb('lib/l10n/app_sr.arb');

      expect(en['@@locale'], 'en');
      expect(srLatn['@@locale'], 'sr_Latn');
      expect(srCyrl['@@locale'], 'sr');

      final errors = validateArbBundles(
        template: en,
        locales: {'sr_Latn': srLatn, 'sr': srCyrl},
      );
      expect(errors, isEmpty, reason: errors.join('\n'));
    });
  });

  group('ARB validator negative tests', () {
    final baseTemplate = <String, dynamic>{
      '@@locale': 'en',
      'navHome': 'Home',
      '@navHome': {'description': 'Navigation label for Home.'},
      'greeting': 'Hello {name}',
      '@greeting': {
        'description': 'Greeting with user name.',
        'placeholders': {
          'name': {'type': 'String'},
        },
      },
      'items': '{count, plural, =0{No items} one{{count} item} other{{count} items}}',
      '@items': {
        'description': 'Number of items.',
        'placeholders': {
          'count': {'type': 'int'},
        },
      },
    };

    test('fails on missing key and extra key', () {
      final errors = validateArbBundles(
        template: baseTemplate,
        locales: {
          'sr_Latn': {
            '@@locale': 'sr_Latn',
            'navHome': 'Početna',
            'greeting': 'Zdravo {name}',
            'extraKey': 'Višak',
          },
        },
      );

      expect(errors, contains(contains('missing key "items"')));
      expect(errors, contains(contains('unexpected extra key "extraKey"')));
    });

    test('fails on missing/mismatched placeholder, unbalanced braces, and TODO/FIXME/empty values', () {
      final errors = validateArbBundles(
        template: baseTemplate,
        locales: {
          'sr_Latn': {
            '@@locale': 'sr_Latn',
            'navHome': 'Početna {oops}',
            'greeting': 'Zdravo {wrongName',
            'items': 'TODO FIXME',
          },
        },
      );

      expect(
        errors,
        contains(contains('sr_Latn:navHome unexpected placeholder "{oops}"')),
      );
      expect(errors, contains(contains('unbalanced ICU braces')));
      expect(errors, contains(contains('missing placeholder "{name}"')));
      expect(errors, contains(contains('contains TODO')));
      expect(errors, contains(contains('contains FIXME')));

      final emptyErrors = validateArbBundles(
        template: baseTemplate,
        locales: {
          'sr_Latn': {
            '@@locale': 'sr_Latn',
            'navHome': 'Početna',
            'greeting': '   ',
            'items': '{count, plural, =0{Nema stavki} one{{count} stavka} few{{count} stavke} other{{count} stavki}}',
          },
        },
      );
      expect(emptyErrors, contains(contains('must be a non-empty string')));
    });

    test('fails on invalid English template metadata, placeholders, markers, and plural branches', () {
      final badTemplate = <String, dynamic>{
        '@@locale': 'en',
        'navHome': 'Home {undeclared}',
        'todoKey': 'FIXME later',
        '@todoKey': {'description': 'Has banned marker.'},
        'items': '{count, plural, =1{1 item} other{{count} items}}',
        '@items': {
          'description': 'Missing =0 and one branches.',
          'placeholders': {
            'count': {'type': 'int'},
          },
        },
      };

      final errors = validateArbBundles(template: badTemplate, locales: {});

      expect(
        errors,
        contains(contains('en:navHome missing @key metadata description')),
      );
      expect(
        errors,
        contains(contains('en:navHome unexpected placeholder "{undeclared}"')),
      );
      expect(errors, contains(contains('en:todoKey contains FIXME')));
      expect(
        errors,
        contains(
          contains(
            'en:items English plural must include =0{}, one{}, and other{}',
          ),
        ),
      );
    });

    test('fails when Serbian plural omits required =0 or few branches', () {
      final errors = validateArbBundles(
        template: baseTemplate,
        locales: {
          'sr': {
            '@@locale': 'sr',
            'navHome': 'Почетна',
            'greeting': 'Здраво {name}',
            'items':
                '{count, plural, one{{count} ставка} other{{count} ставки}}',
          },
        },
      );

      expect(
        errors,
        contains(
          contains(
            'Serbian plural must include =0{}, one{}, few{}, and other{}',
          ),
        ),
      );
    });
  });
}
