import 'package:cupertino_ui/cupertino_ui.dart'
    show GlobalCupertinoLocalizations;
import 'package:erwin/l10n/app_localizations.dart';
import 'package:erwin/l10n/app_localizations_en.dart';
import 'package:flutter_localizations/flutter_localizations.dart'
    show GlobalWidgetsLocalizations;
import 'package:material_ui/material_ui.dart';

/// Shipped, verified Phase A locale options selectable by the user.
enum ErwinLocaleOption {
  en(
    tag: 'en',
    uiLocale: Locale('en'),
    defaultIntlLocale: 'en_US',
    nativeLabel: 'English',
  ),
  srLatn(
    tag: 'sr-Latn',
    uiLocale: Locale.fromSubtags(languageCode: 'sr', scriptCode: 'Latn'),
    defaultIntlLocale: 'sr_Latn',
    nativeLabel: 'Srpski (latinica)',
  ),
  srCyrl(
    tag: 'sr-Cyrl',
    uiLocale: Locale('sr'),
    defaultIntlLocale: 'sr',
    nativeLabel: 'Српски (ћирилица)',
  );

  const ErwinLocaleOption({
    required this.tag,
    required this.uiLocale,
    required this.defaultIntlLocale,
    required this.nativeLabel,
  });

  final String tag;
  final Locale uiLocale;
  final String defaultIntlLocale;
  final String nativeLabel;

  /// Parses a BCP-47 / underscore locale tag into a shipped [ErwinLocaleOption],
  /// returning `null` for unsupported or malformed tags.
  static ErwinLocaleOption? fromTag(String? tag) {
    if (tag == null) {
      return null;
    }
    final String normalized = tag.trim().replaceAll('_', '-').toLowerCase();
    if (normalized.isEmpty) {
      return null;
    }
    return switch (normalized) {
      'en' => ErwinLocaleOption.en,
      'sr-latn' => ErwinLocaleOption.srLatn,
      'sr-cyrl' || 'sr' => ErwinLocaleOption.srCyrl,
      _ => null,
    };
  }

  /// Maps a shipped [uiLocale] back to its corresponding [ErwinLocaleOption].
  static ErwinLocaleOption fromUiLocale(Locale locale) {
    final String language = locale.languageCode.toLowerCase();
    final String? script = locale.scriptCode?.toLowerCase();
    if (language == 'sr') {
      return script == 'latn'
          ? ErwinLocaleOption.srLatn
          : ErwinLocaleOption.srCyrl;
    }
    return ErwinLocaleOption.en;
  }
}

/// Centralized Flutter localization delegates, supported locales, and safe
/// `AppLocalizations` lookup for Erwin.
final class ErwinL10n {
  const ErwinL10n._();

  static const List<Locale> supportedLocales = <Locale>[
    Locale('en'),
    Locale.fromSubtags(languageCode: 'sr', scriptCode: 'Latn'),
    Locale('sr'),
  ];

  static const List<LocalizationsDelegate<dynamic>> localizationsDelegates =
      <LocalizationsDelegate<dynamic>>[
        AppLocalizations.delegate,
        GlobalMaterialLocalizations.delegate,
        GlobalWidgetsLocalizations.delegate,
        GlobalCupertinoLocalizations.delegate,
      ];

  /// Returns the active [AppLocalizations], falling back to English when
  /// rendered inside standalone widget test harnesses without delegates.
  static AppLocalizations of(BuildContext context) {
    return AppLocalizations.of(context) ?? AppLocalizationsEn();
  }
}
