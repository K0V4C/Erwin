import 'package:erwin/app.dart';
import 'package:erwin/core/navigation/navigation.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';

void main() {
  testWidgets(
    'ErwinApp boots into ErwinNavigationShell with Home active and 5 destinations',
    (WidgetTester tester) async {
      await tester.pumpWidget(const ErwinApp());

      expect(find.byType(ErwinNavigationShell), findsOneWidget);
      await tester.pumpAndSettle();
      expect(find.text('No transactions yet'), findsOneWidget);
      for (final ErwinDestination destination in ErwinDestination.values) {
        expect(find.text(destination.label), findsWidgets);
      }
    },
  );
  for (final desktop in [false, true]) {
    testWidgets('Quick add from Savings updates Home (desktop: $desktop)', (
      tester,
    ) async {
      tester.view.devicePixelRatio = 1;
      tester.view.physicalSize = desktop
          ? const Size(1280, 800)
          : const Size(390, 844);
      addTearDown(tester.view.resetDevicePixelRatio);
      addTearDown(tester.view.resetPhysicalSize);
      await tester.pumpWidget(const ErwinApp());
      await tester.pumpAndSettle();
      await tester.tap(find.text('Savings').first);
      await tester.pumpAndSettle();
      await tester.tap(
        find.byKey(
          desktop
              ? ErwinNavigationShell.desktopQuickAddKey
              : ErwinNavigationShell.mobileQuickAddKey,
        ),
      );
      await tester.pumpAndSettle();
      expect(find.text('New transaction'), findsOneWidget);
      expect(find.byType(Dialog), desktop ? findsOneWidget : findsNothing);
      for (final entry in {
        'Title': 'Bakery',
        'Category': 'Food',
        'Amount': '3.40',
      }.entries) {
        await tester.enterText(
          find.widgetWithText(TextFormField, entry.key),
          entry.value,
        );
      }
      await tester.ensureVisible(find.text('Save'));
      await tester.tap(find.text('Save'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Home').first);
      await tester.pumpAndSettle();
      expect(find.text('Bakery'), findsOneWidget);
      expect(find.text('EUR 3.40'), findsOneWidget);
    });
  }
}
