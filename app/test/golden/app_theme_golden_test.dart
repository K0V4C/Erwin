import 'package:erwin/core/theme/app_theme.dart';
import 'package:erwin/features/catalog/component_catalog_screen.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';

import 'golden_test_helpers.dart';

void main() {
  setUpAll(() async {
    TestWidgetsFlutterBinding.ensureInitialized();
    await loadGoldenMaterialFonts();
  });

  Future<void> pumpCatalog(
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
        home: const ComponentCatalogScreen(),
      ),
    );
    await tester.pumpAndSettle();
  }

  testWidgets('ComponentCatalogScreen renders mobile 390x844 light golden', (
    WidgetTester tester,
  ) async {
    await pumpCatalog(tester, AppTheme.light(), const Size(390, 844));
    expect(find.text('Erwin Component Catalog'), findsOneWidget);
    await expectLater(
      find.byType(ComponentCatalogScreen),
      matchesGoldenFile('goldens/component_catalog_light.png'),
    );
  });

  testWidgets('ComponentCatalogScreen renders mobile 390x844 dark golden', (
    WidgetTester tester,
  ) async {
    await pumpCatalog(tester, AppTheme.dark(), const Size(390, 844));
    expect(find.text('Erwin Component Catalog'), findsOneWidget);
    await expectLater(
      find.byType(ComponentCatalogScreen),
      matchesGoldenFile('goldens/component_catalog_dark.png'),
    );
  });

  testWidgets('ComponentCatalogScreen renders desktop 1280x800 light golden', (
    WidgetTester tester,
  ) async {
    await pumpCatalog(tester, AppTheme.light(), const Size(1280, 800));
    expect(find.text('Erwin Component Catalog'), findsOneWidget);
    await expectLater(
      find.byType(ComponentCatalogScreen),
      matchesGoldenFile('goldens/component_catalog_desktop_light.png'),
    );
  });

  testWidgets('ComponentCatalogScreen renders desktop 1280x800 dark golden', (
    WidgetTester tester,
  ) async {
    await pumpCatalog(tester, AppTheme.dark(), const Size(1280, 800));
    expect(find.text('Erwin Component Catalog'), findsOneWidget);
    await expectLater(
      find.byType(ComponentCatalogScreen),
      matchesGoldenFile('goldens/component_catalog_desktop_dark.png'),
    );
  });
}
