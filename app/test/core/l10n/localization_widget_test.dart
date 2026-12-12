import 'package:erwin/app.dart';
import 'package:erwin/core/l10n/l10n.dart';
import 'package:erwin/core/navigation/navigation.dart';
import 'package:erwin/core/theme/app_theme.dart';
import 'package:erwin/l10n/app_localizations_en.dart';
import 'package:erwin/l10n/app_localizations_sr.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';

class _FailingWriteStore implements LocalePreferenceStore {
  @override
  Future<String?> loadPreferredLocaleTag() async => null;

  @override
  Future<void> savePreferredLocaleTag(String? tag) async {
    throw StateError('disk full');
  }
}

void main() {
  setUpAll(() async {
    await FormatService.ensureInitialized();
  });

  group('ErwinApp runtime localization and persistence', () {
    testWidgets(
      'switches locale at runtime via Profile selector, updates nav labels and formatted preview, and persists across reboot',
      (WidgetTester tester) async {
        tester.view.physicalSize = const Size(1280, 800);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(tester.view.resetPhysicalSize);
        addTearDown(tester.view.resetDevicePixelRatio);

        final store = InMemoryLocalePreferenceStore();
        final firstController = LocaleController(
          store: store,
          systemLocales: const [Locale('en', 'US')],
        );
        addTearDown(firstController.dispose);

        await tester.pumpWidget(ErwinApp(localeController: firstController));
        await tester.pumpAndSettle();

        final en = AppLocalizationsEn();
        for (final dest in ErwinDestination.values) {
          expect(find.text(dest.localizedLabel(en)), findsWidgets);
        }

        await tester.tap(find.text(en.navProfile).first);
        await tester.pumpAndSettle();

        expect(find.byType(ErwinProfileLocalePane), findsOneWidget);
        expect(find.byType(ErwinLocaleSelector), findsOneWidget);
        expect(find.text('RSD\u00A01,234.56'), findsOneWidget);
        expect(find.text('€1,234.56'), findsOneWidget);
        expect(find.text('+4.2%'), findsOneWidget);
        expect(find.textContaining('12/05/2026'), findsOneWidget);

        await tester.tap(
          find.byKey(ErwinLocaleSelector.optionKey(ErwinLocaleOption.srLatn)),
        );
        await tester.pumpAndSettle();

        final srLatn = AppLocalizationsSrLatn();
        for (final dest in ErwinDestination.values) {
          expect(find.text(dest.localizedLabel(srLatn)), findsWidgets);
        }
        expect(find.text('1.234,56\u00A0RSD'), findsOneWidget);
        expect(find.text('1.234,56\u00A0€'), findsOneWidget);
        expect(find.text('+4,2%'), findsOneWidget);
        expect(find.textContaining('05.12.2026.'), findsOneWidget);
        expect(await store.loadPreferredLocaleTag(), 'sr-Latn');

        await tester.tap(
          find.byKey(ErwinLocaleSelector.optionKey(ErwinLocaleOption.srCyrl)),
        );
        await tester.pumpAndSettle();

        final srCyrl = AppLocalizationsSr();
        for (final dest in ErwinDestination.values) {
          expect(find.text(dest.localizedLabel(srCyrl)), findsWidgets);
        }
        expect(find.text('1.234,56\u00A0РСД'), findsOneWidget);
        expect(find.text('1.234,56\u00A0€'), findsOneWidget);
        expect(await store.loadPreferredLocaleTag(), 'sr-Cyrl');

        await tester.pumpWidget(const SizedBox.shrink());
        await tester.pumpAndSettle();

        final secondController = LocaleController(
          store: store,
          systemLocales: const [Locale('en', 'US')],
        );
        await tester.runAsync(secondController.load);
        addTearDown(secondController.dispose);

        await tester.pumpWidget(ErwinApp(localeController: secondController));
        await tester.pumpAndSettle();

        for (final dest in ErwinDestination.values) {
          expect(find.text(dest.localizedLabel(srCyrl)), findsWidgets);
        }
      },
    );

    testWidgets('falls back cleanly to English for unsupported OS locale', (
      WidgetTester tester,
    ) async {
      tester.view.physicalSize = const Size(1280, 800);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);

      final controller = LocaleController(
        store: InMemoryLocalePreferenceStore(),
        systemLocales: const [Locale('ja', 'JP')],
      );
      addTearDown(controller.dispose);

      await tester.pumpWidget(ErwinApp(localeController: controller));
      await tester.pumpAndSettle();

      final en = AppLocalizationsEn();
      for (final dest in ErwinDestination.values) {
        expect(find.text(dest.localizedLabel(en)), findsWidgets);
      }
    });

    testWidgets(
      'shows non-fatal error notice when preference persistence fails',
      (WidgetTester tester) async {
        tester.view.physicalSize = const Size(1280, 800);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(tester.view.resetPhysicalSize);
        addTearDown(tester.view.resetDevicePixelRatio);

        final controller = LocaleController(
          store: _FailingWriteStore(),
          systemLocales: const [Locale('en', 'US')],
        );
        addTearDown(controller.dispose);

        await tester.pumpWidget(ErwinApp(localeController: controller));
        await tester.pumpAndSettle();

        final en = AppLocalizationsEn();
        await tester.tap(find.text(en.navProfile).first);
        await tester.pumpAndSettle();

        await tester.tap(
          find.byKey(ErwinLocaleSelector.optionKey(ErwinLocaleOption.srLatn)),
        );
        await tester.pumpAndSettle();

        final srLatn = AppLocalizationsSrLatn();
        expect(find.text(srLatn.languageSaveError), findsOneWidget);
        expect(find.text(srLatn.navHome), findsWidgets);
      },
    );
  });

  group('Responsive overflow and accessibility matrix', () {
    final matrix = <({String name, Size size, double textScale})>[
      (name: '360x844 @ 1.3x', size: const Size(360, 844), textScale: 1.3),
      (name: '390x844 @ 1.3x', size: const Size(390, 844), textScale: 1.3),
      (name: '390x844 @ 1.5x', size: const Size(390, 844), textScale: 1.5),
      (name: '840x800 @ 1.3x', size: const Size(840, 800), textScale: 1.3),
      (name: '1280x800 @ 1.0x', size: const Size(1280, 800), textScale: 1.0),
    ];

    for (final option in ErwinLocaleOption.values) {
      for (final isDark in [false, true]) {
        for (final viewport in matrix) {
          testWidgets(
            'zero overflow for ${option.tag} (${isDark ? 'dark' : 'light'}) at ${viewport.name}',
            (WidgetTester tester) async {
              final overflowErrors = <FlutterErrorDetails>[];
              final previousOnError = FlutterError.onError;
              FlutterError.onError = (FlutterErrorDetails details) {
                overflowErrors.add(details);
              };
              addTearDown(() {
                FlutterError.onError = previousOnError;
              });

              tester.view.physicalSize = viewport.size;
              tester.view.devicePixelRatio = 1.0;
              addTearDown(tester.view.resetPhysicalSize);
              addTearDown(tester.view.resetDevicePixelRatio);

              final controller = LocaleController(
                store: InMemoryLocalePreferenceStore(option.tag),
                systemLocales: const [Locale('en', 'US')],
              );
              await tester.runAsync(controller.load);
              addTearDown(controller.dispose);

              await tester.pumpWidget(
                ErwinLocalizationScope(
                  controller: controller,
                  child: MaterialApp(
                    debugShowCheckedModeBanner: false,
                    theme: isDark ? AppTheme.dark() : AppTheme.light(),
                    locale: option.uiLocale,
                    supportedLocales: ErwinL10n.supportedLocales,
                    localizationsDelegates: ErwinL10n.localizationsDelegates,
                    builder: (BuildContext context, Widget? child) {
                      return MediaQuery(
                        data: MediaQuery.of(context).copyWith(
                          textScaler: TextScaler.linear(viewport.textScale),
                        ),
                        child: child!,
                      );
                    },
                    home: ErwinNavigationShell(
                      initialDestination: ErwinDestination.profile,
                      destinationBuilders: {
                        ErwinDestination.profile: (BuildContext context) =>
                            const ErwinProfileLocalePane(),
                      },
                    ),
                  ),
                ),
              );
              await tester.pumpAndSettle();

              expect(
                overflowErrors,
                isEmpty,
                reason: overflowErrors
                    .map((e) => e.exceptionAsString())
                    .join('\n'),
              );

              if (viewport.size.width < 600) {
                final navBarFinder = find.byType(NavigationBar);
                expect(navBarFinder, findsOneWidget);
                final navRect = tester.getRect(navBarFinder);
                final fabRect = tester.getRect(
                  find.byType(FloatingActionButton),
                );
                expect(fabRect.bottom, lessThanOrEqualTo(navRect.top));
              }

              for (final key in [
                ErwinLocaleSelector.systemDefaultOptionKey,
                ...ErwinLocaleOption.values.map(ErwinLocaleSelector.optionKey),
              ]) {
                final tileFinder = find.byKey(key);
                expect(tileFinder, findsOneWidget);
                final size = tester.getSize(tileFinder);
                expect(size.width, greaterThanOrEqualTo(48));
                expect(size.height, greaterThanOrEqualTo(48));
              }
            },
          );
        }
      }
    }
  });
}
