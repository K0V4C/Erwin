import 'dart:io';

import 'package:erwin/core/l10n/l10n.dart';
import 'package:erwin/core/navigation/navigation.dart';
import 'package:erwin/core/theme/app_theme.dart';
import 'package:flutter/foundation.dart' show kIsWeb;
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';

import 'golden_test_helpers.dart';

void main() {
  // Select by rendering host, not the widget test's simulated target platform.
  final String suffix = !kIsWeb && Platform.isWindows ? '_windows' : '';

  setUpAll(() async {
    TestWidgetsFlutterBinding.ensureInitialized();
    await loadGoldenMaterialFonts();
  });

  Future<void> pumpShell(
    WidgetTester tester,
    ThemeData theme,
    Size viewport,
  ) async {
    tester.view.physicalSize = viewport;
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);

    await tester.pumpWidget(
      MaterialApp(
        debugShowCheckedModeBanner: false,
        theme: theme,
        locale: ErwinLocaleOption.en.uiLocale,
        supportedLocales: ErwinL10n.supportedLocales,
        localizationsDelegates: ErwinL10n.localizationsDelegates,
        home: const ErwinNavigationShell(),
      ),
    );
    await tester.pumpAndSettle();
  }

  testWidgets('ErwinNavigationShell renders mobile 390x844 light golden', (
    WidgetTester tester,
  ) async {
    await pumpShell(tester, AppTheme.light(), const Size(390, 844));
    expect(find.byType(NavigationBar), findsOneWidget);
    await expectLater(
      find.byType(ErwinNavigationShell),
      matchesGoldenFile('goldens/navigation_shell_mobile_light$suffix.png'),
    );
  });

  testWidgets('ErwinNavigationShell renders mobile 390x844 dark golden', (
    WidgetTester tester,
  ) async {
    await pumpShell(tester, AppTheme.dark(), const Size(390, 844));
    expect(find.byType(NavigationBar), findsOneWidget);
    await expectLater(
      find.byType(ErwinNavigationShell),
      matchesGoldenFile('goldens/navigation_shell_mobile_dark$suffix.png'),
    );
  });

  testWidgets('ErwinNavigationShell renders desktop 1280x800 light golden', (
    WidgetTester tester,
  ) async {
    await pumpShell(tester, AppTheme.light(), const Size(1280, 800));
    expect(find.byKey(ErwinNavigationShell.desktopSidebarKey), findsOneWidget);
    await expectLater(
      find.byType(ErwinNavigationShell),
      matchesGoldenFile('goldens/navigation_shell_desktop_light$suffix.png'),
    );
  });

  testWidgets('ErwinNavigationShell renders desktop 1280x800 dark golden', (
    WidgetTester tester,
  ) async {
    await pumpShell(tester, AppTheme.dark(), const Size(1280, 800));
    expect(find.byKey(ErwinNavigationShell.desktopSidebarKey), findsOneWidget);
    await expectLater(
      find.byType(ErwinNavigationShell),
      matchesGoldenFile('goldens/navigation_shell_desktop_dark$suffix.png'),
    );
  });
}
