import 'package:erwin/app.dart';
import 'package:erwin/core/navigation/navigation.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  testWidgets(
    'ErwinApp boots into ErwinNavigationShell with Home active and 5 destinations',
    (WidgetTester tester) async {
      await tester.pumpWidget(const ErwinApp());

      expect(find.byType(ErwinNavigationShell), findsOneWidget);
      expect(find.text(ErwinDestination.home.placeholderTitle), findsOneWidget);
      for (final ErwinDestination destination in ErwinDestination.values) {
        expect(find.text(destination.label), findsWidgets);
      }
    },
  );
}
