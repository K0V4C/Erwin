import 'package:erwin/core/theme/app_theme.dart';
import 'package:erwin/features/catalog/component_catalog_screen.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';

void main() {
  Future<void> pumpCatalog(WidgetTester tester, ThemeData theme) async {
    tester.view.physicalSize = const Size(640, 1520);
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

  testWidgets('ComponentCatalogScreen renders light theme golden', (
    WidgetTester tester,
  ) async {
    await pumpCatalog(tester, AppTheme.light());
    expect(find.text('Erwin Component Catalog'), findsOneWidget);
    await expectLater(
      find.byType(ComponentCatalogScreen),
      matchesGoldenFile('goldens/component_catalog_light.png'),
    );
  });

  testWidgets('ComponentCatalogScreen renders dark theme golden', (
    WidgetTester tester,
  ) async {
    await pumpCatalog(tester, AppTheme.dark());
    expect(find.text('Erwin Component Catalog'), findsOneWidget);
    await expectLater(
      find.byType(ComponentCatalogScreen),
      matchesGoldenFile('goldens/component_catalog_dark.png'),
    );
  });
}
