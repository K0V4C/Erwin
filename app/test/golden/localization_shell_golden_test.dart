import 'dart:io';

import 'package:erwin/core/l10n/l10n.dart';
import 'package:erwin/core/navigation/navigation.dart';
import 'package:erwin/core/theme/app_theme.dart';
import 'package:flutter/foundation.dart' show kIsWeb;
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';

import 'golden_test_helpers.dart';

void main() {
  final bool skipNonLinux = !kIsWeb && !Platform.isLinux;

  setUpAll(() async {
    TestWidgetsFlutterBinding.ensureInitialized();
    await loadGoldenMaterialFonts();
    await FormatService.ensureInitialized();
  });

  Future<void> pumpLocalizedShell(
    WidgetTester tester, {
    required ThemeData theme,
    required Size viewport,
    required ErwinLocaleOption option,
  }) async {
    tester.view.physicalSize = viewport;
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
          theme: theme,
          locale: option.uiLocale,
          supportedLocales: ErwinL10n.supportedLocales,
          localizationsDelegates: ErwinL10n.localizationsDelegates,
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
  }

  testWidgets(
    'ErwinNavigationShell renders sr-Latn mobile 390x844 light golden',
    (WidgetTester tester) async {
      await pumpLocalizedShell(
        tester,
        theme: AppTheme.light(),
        viewport: const Size(390, 844),
        option: ErwinLocaleOption.srLatn,
      );
      expect(find.byType(NavigationBar), findsOneWidget);
      await expectLater(
        find.byType(ErwinNavigationShell),
        matchesGoldenFile('goldens/navigation_shell_sr_latn_mobile_light.png'),
      );
    },
    skip: skipNonLinux,
  );

  testWidgets(
    'ErwinNavigationShell renders sr-Cyrl mobile 390x844 dark golden',
    (WidgetTester tester) async {
      await pumpLocalizedShell(
        tester,
        theme: AppTheme.dark(),
        viewport: const Size(390, 844),
        option: ErwinLocaleOption.srCyrl,
      );
      expect(find.byType(NavigationBar), findsOneWidget);
      await expectLater(
        find.byType(ErwinNavigationShell),
        matchesGoldenFile('goldens/navigation_shell_sr_cyrl_mobile_dark.png'),
      );
    },
    skip: skipNonLinux,
  );

  testWidgets(
    'ErwinNavigationShell renders sr-Latn desktop 1280x800 light golden',
    (WidgetTester tester) async {
      await pumpLocalizedShell(
        tester,
        theme: AppTheme.light(),
        viewport: const Size(1280, 800),
        option: ErwinLocaleOption.srLatn,
      );
      expect(
        find.byKey(ErwinNavigationShell.desktopSidebarKey),
        findsOneWidget,
      );
      await expectLater(
        find.byType(ErwinNavigationShell),
        matchesGoldenFile('goldens/navigation_shell_sr_latn_desktop_light.png'),
      );
    },
    skip: skipNonLinux,
  );

  testWidgets(
    'ErwinNavigationShell renders sr-Cyrl desktop 1280x800 dark golden',
    (WidgetTester tester) async {
      await pumpLocalizedShell(
        tester,
        theme: AppTheme.dark(),
        viewport: const Size(1280, 800),
        option: ErwinLocaleOption.srCyrl,
      );
      expect(
        find.byKey(ErwinNavigationShell.desktopSidebarKey),
        findsOneWidget,
      );
      await expectLater(
        find.byType(ErwinNavigationShell),
        matchesGoldenFile('goldens/navigation_shell_sr_cyrl_desktop_dark.png'),
      );
    },
    skip: skipNonLinux,
  );
}
