import 'package:erwin/core/navigation/navigation.dart';
import 'package:erwin/core/theme/app_theme.dart';
import 'package:erwin/core/widgets/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';

void main() {
  Future<void> pumpPane(
    WidgetTester tester, {
    required Size size,
    required Widget child,
  }) async {
    tester.view.physicalSize = size;
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);

    await tester.pumpWidget(
      MaterialApp(
        theme: AppTheme.light(),
        home: Scaffold(body: child),
      ),
    );
    await tester.pumpAndSettle();
  }

  group('ErwinMasterDetailPane', () {
    testWidgets(
      'renders master and detail side by side when width >= kErwinTwoPaneMinWidth',
      (WidgetTester tester) async {
        await pumpPane(
          tester,
          size: const Size(900, 600),
          child: const ErwinMasterDetailPane(
            master: ColoredBox(
              key: ValueKey<String>('master'),
              color: Colors.transparent,
              child: Text('Master List'),
            ),
            detail: ColoredBox(
              key: ValueKey<String>('detail'),
              color: Colors.transparent,
              child: Text('Detail View'),
            ),
          ),
        );

        final Finder masterFinder = find.byKey(
          const ValueKey<String>('master'),
        );
        final Finder detailFinder = find.byKey(
          const ValueKey<String>('detail'),
        );
        expect(masterFinder, findsOneWidget);
        expect(detailFinder, findsOneWidget);

        final Rect masterRect = tester.getRect(masterFinder);
        final Rect detailRect = tester.getRect(detailFinder);
        expect(masterRect.right, lessThanOrEqualTo(detailRect.left));
        expect(masterRect.width, greaterThan(detailRect.width));
      },
    );

    testWidgets(
      'renders default ErwinStateView.empty when detail and emptyDetail are null in two-pane mode',
      (WidgetTester tester) async {
        await pumpPane(
          tester,
          size: const Size(800, 600),
          child: const ErwinMasterDetailPane(master: Text('Master Only')),
        );

        expect(find.text('Master Only'), findsOneWidget);
        expect(find.byType(ErwinStateView), findsOneWidget);
        expect(find.text('Nothing selected'), findsOneWidget);
      },
    );

    testWidgets(
      'renders custom emptyDetail when detail is null in two-pane mode',
      (WidgetTester tester) async {
        await pumpPane(
          tester,
          size: const Size(800, 600),
          child: const ErwinMasterDetailPane(
            master: Text('Master List'),
            emptyDetail: Text('Custom Empty Inspector'),
          ),
        );

        expect(find.text('Master List'), findsOneWidget);
        expect(find.text('Custom Empty Inspector'), findsOneWidget);
        expect(find.text('Nothing selected'), findsNothing);
      },
    );

    testWidgets(
      'collapses to single pane showing master below kErwinTwoPaneMinWidth',
      (WidgetTester tester) async {
        await pumpPane(
          tester,
          size: const Size(500, 600),
          child: const ErwinMasterDetailPane(
            master: Text('Compact Master'),
            detail: Text('Compact Detail'),
          ),
        );

        expect(find.text('Compact Master'), findsOneWidget);
        expect(find.text('Compact Detail'), findsNothing);
      },
    );

    testWidgets(
      'shows detail on compact when showDetailOnCompact is true and falls back to master when detail is null',
      (WidgetTester tester) async {
        await pumpPane(
          tester,
          size: const Size(500, 600),
          child: const ErwinMasterDetailPane(
            master: Text('Compact Master'),
            detail: Text('Compact Detail'),
            showDetailOnCompact: true,
          ),
        );

        expect(find.text('Compact Detail'), findsOneWidget);
        expect(find.text('Compact Master'), findsNothing);

        await pumpPane(
          tester,
          size: const Size(500, 600),
          child: const ErwinMasterDetailPane(
            master: Text('Compact Master'),
            showDetailOnCompact: true,
          ),
        );

        expect(find.text('Compact Master'), findsOneWidget);
      },
    );

    testWidgets('respects custom flex ratios and pane spacing', (
      WidgetTester tester,
    ) async {
      await pumpPane(
        tester,
        size: const Size(824, 600),
        child: const ErwinMasterDetailPane(
          masterFlex: 1,
          detailFlex: 3,
          paneSpacing: 24,
          master: SizedBox(key: ValueKey<String>('m')),
          detail: SizedBox(key: ValueKey<String>('d')),
        ),
      );

      final Rect mRect = tester.getRect(
        find.byKey(const ValueKey<String>('m')),
      );
      final Rect dRect = tester.getRect(
        find.byKey(const ValueKey<String>('d')),
      );
      expect(dRect.left - mRect.right, closeTo(24.0, 0.5));
      expect(mRect.width, closeTo(200.0, 1.0));
      expect(dRect.width, closeTo(600.0, 1.0));
    });
  });
}
