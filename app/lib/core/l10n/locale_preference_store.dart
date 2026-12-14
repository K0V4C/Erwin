import 'package:shared_preferences/shared_preferences.dart';

/// Persistence boundary for storing the user's explicit locale tag.
abstract interface class LocalePreferenceStore {
  Future<String?> loadPreferredLocaleTag();

  Future<void> savePreferredLocaleTag(String? localeTag);
}

/// In-memory [LocalePreferenceStore] for unit and widget tests.
final class InMemoryLocalePreferenceStore implements LocalePreferenceStore {
  InMemoryLocalePreferenceStore([this._preferredLocaleTag]);

  String? _preferredLocaleTag;

  @override
  Future<String?> loadPreferredLocaleTag() async => _preferredLocaleTag;

  @override
  Future<void> savePreferredLocaleTag(String? localeTag) async {
    _preferredLocaleTag = localeTag;
  }
}

/// Cross-platform [LocalePreferenceStore] backed by `shared_preferences`.
final class SharedPreferencesLocalePreferenceStore
    implements LocalePreferenceStore {
  const SharedPreferencesLocalePreferenceStore({
    this.preferenceKey = defaultPreferenceKey,
  });

  static const String defaultPreferenceKey = 'erwin.preferred_locale_tag';

  final String preferenceKey;

  @override
  Future<String?> loadPreferredLocaleTag() async {
    final SharedPreferences prefs = await SharedPreferences.getInstance();
    return prefs.getString(preferenceKey);
  }

  @override
  Future<void> savePreferredLocaleTag(String? localeTag) async {
    final SharedPreferences prefs = await SharedPreferences.getInstance();
    if (localeTag == null || localeTag.isEmpty) {
      final bool removed = await prefs.remove(preferenceKey);
      if (!removed) {
        throw StateError(
          'Failed to clear persisted locale preference "$preferenceKey".',
        );
      }
      return;
    }
    final bool saved = await prefs.setString(preferenceKey, localeTag);
    if (!saved) {
      throw StateError(
        'Failed to persist locale preference "$localeTag" under "$preferenceKey".',
      );
    }
  }
}
