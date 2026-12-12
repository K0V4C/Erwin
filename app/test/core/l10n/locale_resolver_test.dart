import 'package:erwin/core/domain/currency.dart';
import 'package:erwin/core/l10n/l10n.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

class _FailingLocalePreferenceStore implements LocalePreferenceStore {
  _FailingLocalePreferenceStore({
    this.failRead = false,
    this.failWrite = false,
  });

  final bool failRead;
  final bool failWrite;

  @override
  Future<String?> loadPreferredLocaleTag() async {
    if (failRead) {
      throw StateError('storage read failed');
    }
    return null;
  }

  @override
  Future<void> savePreferredLocaleTag(String? tag) async {
    if (failWrite) {
      throw StateError('storage write failed');
    }
  }
}

void main() {
  group('ErwinLocaleResolver.resolve Phase A vectors', () {
    test('resolves sr-Latn-RS to sr_Latn with RS region', () {
      final resolved = ErwinLocaleResolver.resolve(
        systemLocales: const [
          Locale.fromSubtags(
            languageCode: 'sr',
            scriptCode: 'Latn',
            countryCode: 'RS',
          ),
        ],
      );

      expect(resolved.uiLocale, ErwinLocaleOption.srLatn.uiLocale);
      expect(resolved.intlLocale, 'sr_Latn');
      expect(resolved.regionCode, 'RS');
    });

    test('resolves sr-Cyrl-RS to srCyrl with RS region', () {
      final resolved = ErwinLocaleResolver.resolve(
        systemLocales: const [
          Locale.fromSubtags(
            languageCode: 'sr',
            scriptCode: 'Cyrl',
            countryCode: 'RS',
          ),
        ],
      );

      expect(resolved.uiLocale, ErwinLocaleOption.srCyrl.uiLocale);
      expect(resolved.intlLocale, 'sr');
      expect(resolved.regionCode, 'RS');
    });

    test('resolves sr-Latn-ME to srLatn preserving ME region', () {
      final resolved = ErwinLocaleResolver.resolve(
        systemLocales: const [
          Locale.fromSubtags(
            languageCode: 'sr',
            scriptCode: 'Latn',
            countryCode: 'ME',
          ),
        ],
      );

      expect(resolved.uiLocale, ErwinLocaleOption.srLatn.uiLocale);
      expect(resolved.intlLocale, 'sr_Latn');
      expect(resolved.regionCode, 'ME');
    });

    test(
      'resolves sr-Cyrl-ME and scriptless sr-ME to srCyrl preserving ME region',
      () {
        final cyrl = ErwinLocaleResolver.resolve(
          systemLocales: const [
            Locale.fromSubtags(
              languageCode: 'sr',
              scriptCode: 'Cyrl',
              countryCode: 'ME',
            ),
          ],
        );
        expect(cyrl.uiLocale, ErwinLocaleOption.srCyrl.uiLocale);
        expect(cyrl.intlLocale, 'sr');
        expect(cyrl.regionCode, 'ME');

        final scriptless = ErwinLocaleResolver.resolve(
          systemLocales: const [Locale('sr', 'ME')],
        );
        expect(scriptless.uiLocale, ErwinLocaleOption.srCyrl.uiLocale);
        expect(scriptless.intlLocale, 'sr');
        expect(scriptless.regionCode, 'ME');
      },
    );

    test('resolves sr-Latn-BA to srLatn preserving BA region', () {
      final resolved = ErwinLocaleResolver.resolve(
        systemLocales: const [
          Locale.fromSubtags(
            languageCode: 'sr',
            scriptCode: 'Latn',
            countryCode: 'BA',
          ),
        ],
      );

      expect(resolved.uiLocale, ErwinLocaleOption.srLatn.uiLocale);
      expect(resolved.intlLocale, 'sr_Latn');
      expect(resolved.regionCode, 'BA');
    });

    test('does not alias cnr-ME, hr-BA, or bs-Cyrl-BA in Phase A', () {
      final cnrThenEnGb = ErwinLocaleResolver.resolve(
        systemLocales: const [Locale('cnr', 'ME'), Locale('en', 'GB')],
      );
      expect(cnrThenEnGb.uiLocale, ErwinLocaleOption.en.uiLocale);
      expect(cnrThenEnGb.intlLocale, 'en_GB');
      expect(cnrThenEnGb.regionCode, 'ME');

      final hrThenEnUs = ErwinLocaleResolver.resolve(
        systemLocales: const [Locale('hr', 'BA'), Locale('en', 'US')],
      );
      expect(hrThenEnUs.uiLocale, ErwinLocaleOption.en.uiLocale);
      expect(hrThenEnUs.intlLocale, 'en_US');
      expect(hrThenEnUs.regionCode, 'BA');

      final bsCyrl = ErwinLocaleResolver.resolve(
        systemLocales: const [
          Locale.fromSubtags(
            languageCode: 'bs',
            scriptCode: 'Cyrl',
            countryCode: 'BA',
          ),
        ],
      );
      expect(bsCyrl.uiLocale, ErwinLocaleOption.en.uiLocale);
      expect(bsCyrl.intlLocale, 'en_US');
      expect(bsCyrl.regionCode, 'BA');
    });

    test(
      'resolves en-Latn-GB to en_GB and en-ZA / ja-JP / empty list to en_US',
      () {
        final enLatnGb = ErwinLocaleResolver.resolve(
          systemLocales: const [
            Locale.fromSubtags(
              languageCode: 'en',
              scriptCode: 'Latn',
              countryCode: 'GB',
            ),
          ],
        );
        expect(enLatnGb.uiLocale, ErwinLocaleOption.en.uiLocale);
        expect(enLatnGb.intlLocale, 'en_GB');
        expect(enLatnGb.regionCode, 'GB');

        final enZa = ErwinLocaleResolver.resolve(
          systemLocales: const [Locale('en', 'ZA')],
        );
        expect(enZa.uiLocale, ErwinLocaleOption.en.uiLocale);
        expect(enZa.intlLocale, 'en_US');
        expect(enZa.regionCode, 'ZA');

        final jaJp = ErwinLocaleResolver.resolve(
          systemLocales: const [Locale('ja', 'JP')],
        );
        expect(jaJp.uiLocale, ErwinLocaleOption.en.uiLocale);
        expect(jaJp.intlLocale, 'en_US');
        expect(jaJp.regionCode, 'JP');

        final empty = ErwinLocaleResolver.resolve(systemLocales: const []);
        expect(empty.uiLocale, ErwinLocaleOption.en.uiLocale);
        expect(empty.intlLocale, 'en_US');
        expect(empty.regionCode, isNull);
      },
    );

    test(
      'explicit user override wins over OS locales while preserving OS region',
      () {
        final resolved = ErwinLocaleResolver.resolve(
          preferredLocaleTag: ErwinLocaleOption.srLatn.tag,
          systemLocales: const [Locale('en', 'GB')],
        );
        expect(resolved.uiLocale, ErwinLocaleOption.srLatn.uiLocale);
        expect(resolved.intlLocale, 'sr_Latn');
        expect(resolved.regionCode, 'GB');
      },
    );
  });

  group('ErwinLocaleResolver.defaultCurrencyForRegion', () {
    test('maps Balkan and major regions to expected default currencies', () {
      expect(
        ErwinLocaleResolver.defaultCurrencyForRegion('RS'),
        CurrencyCode.rsd,
      );
      expect(
        ErwinLocaleResolver.defaultCurrencyForRegion('rs'),
        CurrencyCode.rsd,
      );
      expect(
        ErwinLocaleResolver.defaultCurrencyForRegion('BA'),
        CurrencyCode.bam,
      );
      expect(
        ErwinLocaleResolver.defaultCurrencyForRegion('MK'),
        CurrencyCode.mkd,
      );
      expect(
        ErwinLocaleResolver.defaultCurrencyForRegion('ME'),
        CurrencyCode.eur,
      );
      expect(
        ErwinLocaleResolver.defaultCurrencyForRegion('HR'),
        CurrencyCode.eur,
      );
      expect(
        ErwinLocaleResolver.defaultCurrencyForRegion('SI'),
        CurrencyCode.eur,
      );
      expect(
        ErwinLocaleResolver.defaultCurrencyForRegion('AL'),
        CurrencyCode.all,
      );
      expect(
        ErwinLocaleResolver.defaultCurrencyForRegion('RO'),
        CurrencyCode.ron,
      );
      expect(
        ErwinLocaleResolver.defaultCurrencyForRegion('GB'),
        CurrencyCode.gbp,
      );
      expect(
        ErwinLocaleResolver.defaultCurrencyForRegion('US'),
        CurrencyCode.usd,
      );
      expect(ErwinLocaleResolver.defaultCurrencyForRegion(null), isNull);
      expect(ErwinLocaleResolver.defaultCurrencyForRegion('XX'), isNull);
    });
  });

  group('LocaleController', () {
    test('loads persisted preference, switches at runtime, and resets to system default', () async {
      final store = InMemoryLocalePreferenceStore('sr-Latn');
      final controller = LocaleController(
        store: store,
        systemLocales: const [Locale('en', 'GB')],
      );

      await controller.load();
      expect(controller.preferredOption, ErwinLocaleOption.srLatn);
      expect(
        controller.resolvedLocale.uiLocale,
        ErwinLocaleOption.srLatn.uiLocale,
      );
      expect(controller.lastPersistenceError, isNull);

      await controller.setLocaleOption(ErwinLocaleOption.srCyrl);
      expect(controller.preferredOption, ErwinLocaleOption.srCyrl);
      expect(
        controller.resolvedLocale.uiLocale,
        ErwinLocaleOption.srCyrl.uiLocale,
      );
      expect(await store.loadPreferredLocaleTag(), 'sr-Cyrl');

      await controller.setLocaleOption(null);
      expect(controller.preferredOption, isNull);
      expect(controller.resolvedLocale.uiLocale, ErwinLocaleOption.en.uiLocale);
      expect(controller.resolvedLocale.intlLocale, 'en_GB');
      expect(await store.loadPreferredLocaleTag(), isNull);
    });

    test(
      'clears stale persisted locale tags and falls back to OS resolution',
      () async {
        final store = InMemoryLocalePreferenceStore('hr-HR');
        final controller = LocaleController(
          store: store,
          systemLocales: const [
            Locale.fromSubtags(
              languageCode: 'sr',
              scriptCode: 'Latn',
              countryCode: 'RS',
            ),
          ],
        );

        await controller.load();
        expect(controller.preferredOption, isNull);
        expect(
          controller.resolvedLocale.uiLocale,
          ErwinLocaleOption.srLatn.uiLocale,
        );
        expect(await store.loadPreferredLocaleTag(), isNull);
      },
    );

    test('survives storage read/write failures without crashing', () async {
      final failingRead = LocaleController(
        store: _FailingLocalePreferenceStore(failRead: true),
        systemLocales: const [Locale('en', 'US')],
      );
      await failingRead.load();
      expect(
        failingRead.resolvedLocale.uiLocale,
        ErwinLocaleOption.en.uiLocale,
      );
      expect(failingRead.lastPersistenceError, isNotNull);

      final failingWrite = LocaleController(
        store: _FailingLocalePreferenceStore(failWrite: true),
        systemLocales: const [Locale('en', 'US')],
      );
      await failingWrite.setLocaleOption(ErwinLocaleOption.srLatn);
      expect(
        failingWrite.resolvedLocale.uiLocale,
        ErwinLocaleOption.srLatn.uiLocale,
      );
      expect(failingWrite.lastPersistenceError, isNotNull);
    });

    test('reacts to OS locale changes when following system default', () {
      final controller = LocaleController(
        store: InMemoryLocalePreferenceStore(),
        systemLocales: const [Locale('en', 'US')],
      );

      expect(controller.resolvedLocale.uiLocale, ErwinLocaleOption.en.uiLocale);
      controller.updateSystemLocales(const [
        Locale.fromSubtags(
          languageCode: 'sr',
          scriptCode: 'Cyrl',
          countryCode: 'RS',
        ),
      ]);
      expect(
        controller.resolvedLocale.uiLocale,
        ErwinLocaleOption.srCyrl.uiLocale,
      );
      expect(controller.resolvedLocale.regionCode, 'RS');
    });
  });

  group('SharedPreferencesLocalePreferenceStore', () {
    test(
      'persists, reads, and clears locale tag via shared_preferences',
      () async {
        SharedPreferences.setMockInitialValues(<String, Object>{});
        const store = SharedPreferencesLocalePreferenceStore();

        expect(await store.loadPreferredLocaleTag(), isNull);

        await store.savePreferredLocaleTag('sr-Latn');
        expect(await store.loadPreferredLocaleTag(), 'sr-Latn');

        await store.savePreferredLocaleTag('sr-Cyrl');
        expect(await store.loadPreferredLocaleTag(), 'sr-Cyrl');

        await store.savePreferredLocaleTag(null);
        expect(await store.loadPreferredLocaleTag(), isNull);
      },
    );
  });
}
