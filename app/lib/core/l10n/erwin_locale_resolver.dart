import 'package:erwin/core/domain/currency.dart';
import 'package:erwin/core/l10n/erwin_locale_option.dart';
import 'package:material_ui/material_ui.dart';

/// Separated output of Erwin's locale resolution: UI ARB bundle, verified
/// `intl` formatting locale, and independently preserved OS region code.
@immutable
final class ResolvedLocale {
  const ResolvedLocale({
    required this.uiLocale,
    required this.intlLocale,
    this.regionCode,
  });

  final Locale uiLocale;
  final String intlLocale;
  final String? regionCode;

  @override
  bool operator ==(Object other) {
    return identical(this, other) ||
        other is ResolvedLocale &&
            other.uiLocale == uiLocale &&
            other.intlLocale == intlLocale &&
            other.regionCode == regionCode;
  }

  @override
  int get hashCode => Object.hash(uiLocale, intlLocale, regionCode);

  @override
  String toString() =>
      'ResolvedLocale(uiLocale: $uiLocale, intlLocale: $intlLocale, '
      'regionCode: $regionCode)';
}

/// Phase A locale resolver implementing Erwin's BCP-47 fallback and region
/// preservation rules without silently substituting unshipped languages.
final class ErwinLocaleResolver {
  const ErwinLocaleResolver._();

  static ResolvedLocale resolve({
    String? preferredLocaleTag,
    required List<Locale> systemLocales,
  }) {
    final String? regionCode = _extractPrimaryRegion(systemLocales);

    final ErwinLocaleOption? explicitOption = ErwinLocaleOption.fromTag(
      preferredLocaleTag,
    );
    if (explicitOption != null) {
      return ResolvedLocale(
        uiLocale: explicitOption.uiLocale,
        intlLocale: explicitOption.defaultIntlLocale,
        regionCode: regionCode,
      );
    }

    for (final Locale candidate in systemLocales) {
      final ResolvedLocale? matched = _matchSystemLocale(candidate, regionCode);
      if (matched != null) {
        return matched;
      }
    }

    return ResolvedLocale(
      uiLocale: ErwinLocaleOption.en.uiLocale,
      intlLocale: ErwinLocaleOption.en.defaultIntlLocale,
      regionCode: regionCode,
    );
  }

  /// Suggests an initial default currency for an ISO 3166-1 alpha-2 region.
  static CurrencyCode? defaultCurrencyForRegion(String? regionCode) {
    final String? normalized = _normalizeCountry(regionCode);
    if (normalized == null) {
      return null;
    }
    return switch (normalized) {
      'RS' => CurrencyCode.rsd,
      'BA' => CurrencyCode.bam,
      'MK' => CurrencyCode.mkd,
      'AL' => CurrencyCode.all,
      'RO' => CurrencyCode.ron,
      'GB' => CurrencyCode.gbp,
      'US' => CurrencyCode.usd,
      'ME' || 'XK' || 'HR' || 'SI' || 'BG' || 'GR' || 'CY' => CurrencyCode.eur,
      _ => null,
    };
  }

  static String? _extractPrimaryRegion(List<Locale> systemLocales) {
    for (final Locale locale in systemLocales) {
      final String? country = _normalizeCountry(locale.countryCode);
      if (country != null) {
        return country;
      }
    }
    return null;
  }

  static ResolvedLocale? _matchSystemLocale(
    Locale candidate,
    String? regionCode,
  ) {
    final String language = candidate.languageCode.trim().toLowerCase();
    final String? script = _normalizeScript(candidate.scriptCode);
    final String? country = _normalizeCountry(candidate.countryCode);

    if (language == 'sr') {
      if (script == 'Latn') {
        return ResolvedLocale(
          uiLocale: ErwinLocaleOption.srLatn.uiLocale,
          intlLocale: ErwinLocaleOption.srLatn.defaultIntlLocale,
          regionCode: regionCode,
        );
      }
      if (script == null || script == 'Cyrl') {
        return ResolvedLocale(
          uiLocale: ErwinLocaleOption.srCyrl.uiLocale,
          intlLocale: ErwinLocaleOption.srCyrl.defaultIntlLocale,
          regionCode: regionCode,
        );
      }
      return null;
    }

    if (language == 'en') {
      if (script == null || script == 'Latn') {
        return ResolvedLocale(
          uiLocale: ErwinLocaleOption.en.uiLocale,
          intlLocale: country == 'GB' ? 'en_GB' : 'en_US',
          regionCode: regionCode,
        );
      }
      return null;
    }

    return null;
  }

  static String? _normalizeScript(String? scriptCode) {
    if (scriptCode == null) {
      return null;
    }
    final String trimmed = scriptCode.trim();
    if (trimmed.isEmpty) {
      return null;
    }
    return '${trimmed[0].toUpperCase()}${trimmed.substring(1).toLowerCase()}';
  }

  static String? _normalizeCountry(String? countryCode) {
    if (countryCode == null) {
      return null;
    }
    final String trimmed = countryCode.trim().toUpperCase();
    if (trimmed.length != 2) {
      return null;
    }
    return trimmed;
  }
}
