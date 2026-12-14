import 'dart:ui' show PlatformDispatcher;

import 'package:erwin/core/l10n/erwin_locale_option.dart';
import 'package:erwin/core/l10n/erwin_locale_resolver.dart';
import 'package:erwin/core/l10n/format_service.dart';
import 'package:erwin/core/l10n/locale_preference_store.dart';
import 'package:material_ui/material_ui.dart';

/// Reactive controller managing Erwin's active locale, OS locale updates,
/// persisted user preference, and [FormatService].
final class LocaleController extends ChangeNotifier {
  LocaleController({
    LocalePreferenceStore? store,
    List<Locale>? systemLocales,
    this.use24HourClockOverride,
  }) : _store = store ?? const SharedPreferencesLocalePreferenceStore(),
       _systemLocales = List<Locale>.unmodifiable(
         systemLocales ?? PlatformDispatcher.instance.locales,
       ) {
    _recompute();
  }

  final LocalePreferenceStore _store;
  final bool? use24HourClockOverride;

  ErwinLocaleOption? _preferredOption;
  List<Locale> _systemLocales;
  late ResolvedLocale _resolvedLocale;
  late ResolvedLocale _resolvedSystemLocale;
  late FormatService _formatService;
  bool _isLoaded = false;
  bool _isDisposed = false;
  Object? _lastPersistenceError;
  int _mutationVersion = 0;
  Future<void> _persistenceQueue = Future<void>.value();

  ErwinLocaleOption? get preferredOption => _preferredOption;
  List<Locale> get systemLocales => _systemLocales;
  ResolvedLocale get resolvedLocale => _resolvedLocale;
  ResolvedLocale get resolvedSystemLocale => _resolvedSystemLocale;
  FormatService get formatService => _formatService;
  bool get isLoaded => _isLoaded;
  Object? get lastPersistenceError => _lastPersistenceError;

  /// Loads persisted locale preference and initializes `intl` date formatting.
  ///
  /// Stale, empty, or unshipped persisted tags are cleared automatically.
  /// Storage failures are captured in [lastPersistenceError] without throwing.
  Future<void> load() async {
    final int startVersion = _mutationVersion;
    try {
      await FormatService.ensureInitialized();
    } catch (_) {
      // Date formatting falls back safely if locale tables fail to load.
    }

    bool shouldClearStoredTag = false;
    try {
      final String? storedTag = await _store.loadPreferredLocaleTag();
      if (_isDisposed) {
        return;
      }
      if (_mutationVersion == startVersion) {
        if (storedTag != null) {
          final ErwinLocaleOption? option = storedTag.isEmpty
              ? null
              : ErwinLocaleOption.fromTag(storedTag);
          if (option != null) {
            _preferredOption = option;
          } else {
            _preferredOption = null;
            shouldClearStoredTag = true;
          }
        } else {
          _preferredOption = null;
        }
        _lastPersistenceError = null;
      }
    } catch (error) {
      if (_isDisposed) {
        return;
      }
      if (_mutationVersion == startVersion) {
        _lastPersistenceError = error;
      }
    }

    _isLoaded = true;
    _recompute();
    _notifySafely();

    if (shouldClearStoredTag && _mutationVersion == startVersion) {
      await _enqueuePersistence(
        version: startVersion,
        action: () => _store.savePreferredLocaleTag(null),
      );
    }
  }

  /// Updates the explicit user locale preference (`null` = follow system).
  ///
  /// Updates UI state synchronously before persisting so the app switches
  /// immediately without restart or flicker. Writes are serialized in intent
  /// order so an earlier slow save can never overwrite a later selection.
  Future<void> setLocaleOption(ErwinLocaleOption? option) async {
    final int version = ++_mutationVersion;
    _preferredOption = option;
    _lastPersistenceError = null;
    _recompute();
    _notifySafely();

    await _enqueuePersistence(
      version: version,
      action: () => _store.savePreferredLocaleTag(option?.tag),
    );
  }

  /// Updates the current OS locale priority list and notifies listeners if
  /// either the active resolved locale or the OS-resolved system locale
  /// changes.
  void updateSystemLocales(List<Locale> locales) {
    _systemLocales = List<Locale>.unmodifiable(locales);
    final ResolvedLocale previousLocale = _resolvedLocale;
    final ResolvedLocale previousSystemLocale = _resolvedSystemLocale;
    _recompute();
    if (_resolvedLocale != previousLocale ||
        _resolvedSystemLocale != previousSystemLocale) {
      _notifySafely();
    }
  }

  Future<void> _enqueuePersistence({
    required int version,
    required Future<void> Function() action,
  }) {
    final Future<void> task = _persistenceQueue.then((_) async {
      if (_isDisposed || version != _mutationVersion) {
        return;
      }
      try {
        await action();
        if (!_isDisposed &&
            version == _mutationVersion &&
            _lastPersistenceError != null) {
          _lastPersistenceError = null;
          _notifySafely();
        }
      } catch (error) {
        if (!_isDisposed && version == _mutationVersion) {
          _lastPersistenceError = error;
          _notifySafely();
        }
      }
    });
    _persistenceQueue = task.catchError((_) {});
    return task;
  }

  void _recompute() {
    _resolvedSystemLocale = ErwinLocaleResolver.resolve(
      systemLocales: _systemLocales,
    );
    _resolvedLocale = ErwinLocaleResolver.resolve(
      preferredLocaleTag: _preferredOption?.tag,
      systemLocales: _systemLocales,
    );
    _formatService = FormatService(
      intlLocale: _resolvedLocale.intlLocale,
      use24HourClockOverride: use24HourClockOverride,
    );
  }

  void _notifySafely() {
    if (!_isDisposed) {
      notifyListeners();
    }
  }

  @override
  void dispose() {
    _isDisposed = true;
    super.dispose();
  }
}
