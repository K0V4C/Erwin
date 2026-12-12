import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';

/// Validates a set of ARB bundles against the English template bundle.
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
    if (value.contains('TODO')) {
      errors.add('en:$key contains TODO');
    }
    if (!_hasBalancedBraces(value)) {
      errors.add('en:$key has unbalanced ICU braces');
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
      if (value.contains('TODO')) {
        errors.add('$locale:$key contains TODO');
      }
      if (!_hasBalancedBraces(value)) {
        errors.add('$locale:$key has unbalanced ICU braces');
      }

      final templatePlaceholders = _declaredPlaceholders(template, key);
      if (templatePlaceholders.isNotEmpty) {
        final actualPlaceholders = _extractPlaceholders(value);
        for (final placeholder in templatePlaceholders) {
          if (!actualPlaceholders.contains(placeholder)) {
            errors.add('$locale:$key missing placeholder "{$placeholder}"');
          }
        }
        for (final placeholder in actualPlaceholders) {
          if (!templatePlaceholders.contains(placeholder)) {
            errors.add('$locale:$key unexpected placeholder "{$placeholder}"');
          }
        }
      }

      final templateValue = template[key] as String;
      if (templateValue.contains(', plural,')) {
        if (!value.contains(', plural,')) {
          errors.add('$locale:$key missing ICU plural expression');
        } else if (locale.startsWith('sr')) {
          if (!value.contains('one{') ||
              !value.contains('few{') ||
              !value.contains('other{')) {
            errors.add(
              '$locale:$key Serbian plural must include one{}, few{}, and other{} branches',
            );
          }
        }
      }
    }
  }

  return errors;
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
      'greeting': 'Hello {name}',
      '@greeting': {
        'placeholders': {
          'name': {'type': 'String'},
        },
      },
      'items': '{count, plural, =1{1 item} other{{count} items}}',
      '@items': {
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
            'greeting': 'Zdravo {name}',
            'extraKey': 'Višak',
          },
        },
      );

      expect(errors, contains(contains('missing key "items"')));
      expect(errors, contains(contains('unexpected extra key "extraKey"')));
    });

    test('fails on missing/mismatched placeholder, unbalanced braces, and TODO/empty values', () {
      final errors = validateArbBundles(
        template: baseTemplate,
        locales: {
          'sr_Latn': {
            '@@locale': 'sr_Latn',
            'greeting': 'Zdravo {wrongName',
            'items': 'TODO',
          },
        },
      );

      expect(errors, contains(contains('unbalanced ICU braces')));
      expect(errors, contains(contains('missing placeholder "{name}"')));
      expect(errors, contains(contains('contains TODO')));

      final emptyErrors = validateArbBundles(
        template: baseTemplate,
        locales: {
          'sr_Latn': {
            '@@locale': 'sr_Latn',
            'greeting': '   ',
            'items': '{count, plural, one{{count} stavka} few{{count} stavke} other{{count} stavki}}',
          },
        },
      );
      expect(emptyErrors, contains(contains('must be a non-empty string')));
    });

    test('fails when Serbian plural omits the required few branch', () {
      final errors = validateArbBundles(
        template: baseTemplate,
        locales: {
          'sr': {
            '@@locale': 'sr',
            'greeting': 'Здраво {name}',
            'items':
                '{count, plural, one{{count} ставка} other{{count} ставки}}',
          },
        },
      );

      expect(
        errors,
        contains(
          contains('Serbian plural must include one{}, few{}, and other{}'),
        ),
      );
    });
  });
}
