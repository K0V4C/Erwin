import 'package:erwin/app.dart';
import 'package:erwin/core/navigation/navigation.dart';
import 'package:erwin/l10n/app_localizations.dart';
import 'package:erwin/l10n/app_localizations_en.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  testWidgets(
    'ErwinApp boots into ErwinNavigationShell with Home active and 5 destinations',
    (WidgetTester tester) async {
      final AppLocalizations l10n = AppLocalizationsEn();
      await tester.pumpWidget(const ErwinApp());
      await tester.pumpAndSettle();

      expect(find.byType(ErwinNavigationShell), findsOneWidget);
      expect(
        find.text(ErwinDestination.home.localizedPlaceholderTitle(l10n)),
        findsOneWidget,
      );
      for (final ErwinDestination destination in ErwinDestination.values) {
        expect(find.text(destination.localizedLabel(l10n)), findsWidgets);
      }
    },
  );
}
