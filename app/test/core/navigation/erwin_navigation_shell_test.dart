import 'package:erwin/core/navigation/navigation.dart';
import 'package:erwin/core/theme/app_theme.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';

void main() {
  Future<void> setViewport(WidgetTester tester, Size size) async {
    tester.view.physicalSize = size;
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    await tester.pumpAndSettle();
  }

  Future<void> pumpShell(
    WidgetTester tester, {
    required Size size,
    ThemeData? theme,
    double textScale = 1.0,
    ErwinDestination initialDestination = ErwinDestination.home,
    ValueChanged<ErwinDestination>? onDestinationSelected,
    Map<ErwinDestination, WidgetBuilder>? destinationBuilders,
    VoidCallback? onQuickAddPressed,
    VoidCallback? onSearchPressed,
  }) async {
    tester.view.physicalSize = size;
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);

    await tester.pumpWidget(
      MaterialApp(
        theme: theme ?? AppTheme.light(),
        builder: (BuildContext context, Widget? child) {
          final MediaQueryData media = MediaQuery.of(context);
          return MediaQuery(
            data: media.copyWith(textScaler: TextScaler.linear(textScale)),
            child: child!,
          );
        },
        home: ErwinNavigationShell(
          initialDestination: initialDestination,
          onDestinationSelected: onDestinationSelected,
          destinationBuilders: destinationBuilders,
          onQuickAddPressed: onQuickAddPressed,
          onSearchPressed: onSearchPressed,
        ),
      ),
    );
    await tester.pumpAndSettle();
  }

  group('ErwinNavigationShell mobile layout (390x844)', () {
    testWidgets(
      'displays exact 5 destinations in canonical order and floating + strictly above bar',
      (WidgetTester tester) async {
        await pumpShell(tester, size: const Size(390, 844));

        final Finder navBarFinder = find.byType(NavigationBar);
        expect(navBarFinder, findsOneWidget);
        expect(
          find.byKey(ErwinNavigationShell.desktopSidebarKey),
          findsNothing,
        );

        final NavigationBar navBar = tester.widget<NavigationBar>(navBarFinder);
        final List<String> labels = navBar.destinations
            .cast<NavigationDestination>()
            .map((NavigationDestination d) => d.label)
            .toList();
        expect(labels, <String>[
          'Home',
          'Savings',
          'Budgets',
          'Investments',
          'Profile',
        ]);

        final Finder fabFinder = find.byKey(
          ErwinNavigationShell.mobileQuickAddKey,
        );
        expect(fabFinder, findsOneWidget);

        final Size fabSize = tester.getSize(fabFinder);
        expect(fabSize.width, greaterThanOrEqualTo(48.0));
        expect(fabSize.height, greaterThanOrEqualTo(48.0));

        final Rect fabRect = tester.getRect(fabFinder);
        final Rect navBarRect = tester.getRect(navBarFinder);
        expect(fabRect.bottom, lessThanOrEqualTo(navBarRect.top));
      },
    );

    testWidgets(
      'tapping each of the 5 destinations updates active content and notifies callback',
      (WidgetTester tester) async {
        final List<ErwinDestination> selections = <ErwinDestination>[];
        await pumpShell(
          tester,
          size: const Size(390, 844),
          onDestinationSelected: selections.add,
        );

        expect(
          find.text(ErwinDestination.home.placeholderTitle),
          findsOneWidget,
        );

        for (final ErwinDestination destination in ErwinDestination.values.skip(
          1,
        )) {
          await tester.tap(
            find.descendant(
              of: find.byType(NavigationBar),
              matching: find.text(destination.label),
            ),
          );
          await tester.pumpAndSettle();
          expect(find.text(destination.placeholderTitle), findsOneWidget);
        }

        expect(selections, <ErwinDestination>[
          ErwinDestination.savings,
          ErwinDestination.budgets,
          ErwinDestination.investments,
          ErwinDestination.profile,
        ]);
      },
    );

    testWidgets(
      'floating + invokes supplied callback or shows dismissible Quick entry sheet when null',
      (WidgetTester tester) async {
        int quickAddCount = 0;
        await pumpShell(
          tester,
          size: const Size(390, 844),
          onQuickAddPressed: () => quickAddCount++,
        );

        await tester.tap(find.byKey(ErwinNavigationShell.mobileQuickAddKey));
        await tester.pumpAndSettle();
        expect(quickAddCount, 1);

        await pumpShell(tester, size: const Size(390, 844));
        await tester.tap(find.byKey(ErwinNavigationShell.mobileQuickAddKey));
        await tester.pumpAndSettle();

        expect(find.text('Quick entry'), findsOneWidget);
        final Finder closeButton = find.widgetWithText(FilledButton, 'Close');
        expect(closeButton, findsOneWidget);
        final Size closeSize = tester.getSize(closeButton);
        expect(closeSize.width, greaterThanOrEqualTo(48.0));
        expect(closeSize.height, greaterThanOrEqualTo(48.0));

        await tester.tap(closeButton);
        await tester.pumpAndSettle();
        expect(find.text('Quick entry'), findsNothing);
      },
    );
  });

  group('ErwinNavigationShell desktop layout (1280x800)', () {
    testWidgets(
      'displays persistent left sidebar, top header, and two-pane workspace across all 5 destinations',
      (WidgetTester tester) async {
        await pumpShell(tester, size: const Size(1280, 800));

        expect(find.byType(NavigationBar), findsNothing);
        expect(
          find.byKey(ErwinNavigationShell.desktopSidebarKey),
          findsOneWidget,
        );
        expect(
          find.byKey(ErwinNavigationShell.desktopHeaderKey),
          findsOneWidget,
        );
        expect(
          find.byKey(ErwinNavigationShell.desktopSearchKey),
          findsOneWidget,
        );
        expect(
          find.byKey(ErwinNavigationShell.desktopQuickAddKey),
          findsOneWidget,
        );
        expect(find.text('Erwin'), findsOneWidget);
        expect(find.text('Personal finance'), findsOneWidget);
        expect(find.text('Offline-first workspace'), findsOneWidget);

        for (final ErwinDestination destination in ErwinDestination.values) {
          final Finder sidebarItem = find.descendant(
            of: find.byKey(ErwinNavigationShell.desktopSidebarKey),
            matching: find.text(destination.label),
          );
          expect(sidebarItem, findsOneWidget);
          await tester.tap(sidebarItem);
          await tester.pumpAndSettle();

          expect(
            find.descendant(
              of: find.byKey(ErwinNavigationShell.desktopHeaderKey),
              matching: find.text(destination.label),
            ),
            findsOneWidget,
          );
          expect(find.text(destination.placeholderTitle), findsOneWidget);
          expect(find.text(destination.detailPlaceholderTitle), findsOneWidget);
        }
      },
    );

    testWidgets(
      'desktop search and + buttons invoke callbacks or show non-silent default feedback',
      (WidgetTester tester) async {
        int searchCount = 0;
        int quickAddCount = 0;
        await pumpShell(
          tester,
          size: const Size(1280, 800),
          onSearchPressed: () => searchCount++,
          onQuickAddPressed: () => quickAddCount++,
        );

        await tester.tap(find.byKey(ErwinNavigationShell.desktopSearchKey));
        await tester.pumpAndSettle();
        expect(searchCount, 1);

        await tester.tap(find.byKey(ErwinNavigationShell.desktopQuickAddKey));
        await tester.pumpAndSettle();
        expect(quickAddCount, 1);

        await pumpShell(tester, size: const Size(1280, 800));

        await tester.tap(find.byKey(ErwinNavigationShell.desktopSearchKey));
        await tester.pumpAndSettle();
        expect(find.byType(SnackBar), findsOneWidget);

        await tester.tap(find.byKey(ErwinNavigationShell.desktopQuickAddKey));
        await tester.pumpAndSettle();
        expect(find.byType(AlertDialog), findsOneWidget);
        expect(find.text('Quick entry'), findsOneWidget);

        await tester.tap(find.widgetWithText(FilledButton, 'Close'));
        await tester.pumpAndSettle();
        expect(find.byType(AlertDialog), findsNothing);
      },
    );
  });

  group('Resize state preservation & pluggable destination builders', () {
    testWidgets(
      'preserves selected destination across narrow-to-wide and wide-to-narrow resizes',
      (WidgetTester tester) async {
        await pumpShell(tester, size: const Size(390, 844));

        await tester.tap(
          find.descendant(
            of: find.byType(NavigationBar),
            matching: find.text('Investments'),
          ),
        );
        await tester.pumpAndSettle();
        expect(
          find.text(ErwinDestination.investments.placeholderTitle),
          findsOneWidget,
        );

        await setViewport(tester, const Size(1280, 800));
        expect(
          find.byKey(ErwinNavigationShell.desktopSidebarKey),
          findsOneWidget,
        );
        expect(
          find.text(ErwinDestination.investments.placeholderTitle),
          findsOneWidget,
        );
        expect(
          find.text(ErwinDestination.investments.detailPlaceholderTitle),
          findsOneWidget,
        );

        await tester.tap(
          find.descendant(
            of: find.byKey(ErwinNavigationShell.desktopSidebarKey),
            matching: find.text('Budgets'),
          ),
        );
        await tester.pumpAndSettle();
        expect(
          find.text(ErwinDestination.budgets.placeholderTitle),
          findsOneWidget,
        );

        await setViewport(tester, const Size(390, 844));
        expect(find.byType(NavigationBar), findsOneWidget);
        expect(
          find.text(ErwinDestination.budgets.placeholderTitle),
          findsOneWidget,
        );
      },
    );

    testWidgets(
      'renders custom destinationBuilders while keeping placeholders for others',
      (WidgetTester tester) async {
        await pumpShell(
          tester,
          size: const Size(1280, 800),
          destinationBuilders: <ErwinDestination, WidgetBuilder>{
            ErwinDestination.savings: (BuildContext context) =>
                const Center(child: Text('Custom Savings Feature')),
          },
        );

        expect(
          find.text(ErwinDestination.home.placeholderTitle),
          findsOneWidget,
        );

        await tester.tap(
          find.descendant(
            of: find.byKey(ErwinNavigationShell.desktopSidebarKey),
            matching: find.text('Savings'),
          ),
        );
        await tester.pumpAndSettle();

        expect(find.text('Custom Savings Feature'), findsOneWidget);
        expect(
          find.text(ErwinDestination.savings.placeholderTitle),
          findsNothing,
        );
      },
    );
  });

  group('Keyboard navigation, semantics, platform targets & theme tokens', () {
    testWidgets(
      'supports Alt+1..Alt+5 shortcuts and sidebar ArrowUp/ArrowDown + Enter',
      (WidgetTester tester) async {
        await pumpShell(tester, size: const Size(1280, 800));

        await tester.sendKeyDownEvent(LogicalKeyboardKey.altLeft);
        await tester.sendKeyEvent(LogicalKeyboardKey.digit4);
        await tester.sendKeyUpEvent(LogicalKeyboardKey.altLeft);
        await tester.pumpAndSettle();
        expect(
          find.text(ErwinDestination.investments.placeholderTitle),
          findsOneWidget,
        );

        await tester.sendKeyDownEvent(LogicalKeyboardKey.altLeft);
        await tester.sendKeyEvent(LogicalKeyboardKey.digit1);
        await tester.sendKeyUpEvent(LogicalKeyboardKey.altLeft);
        await tester.pumpAndSettle();
        expect(
          find.text(ErwinDestination.home.placeholderTitle),
          findsOneWidget,
        );

        // Move focus into sidebar via Tab and navigate with ArrowDown + Enter.
        await tester.sendKeyEvent(LogicalKeyboardKey.tab);
        await tester.pumpAndSettle();
        await tester.sendKeyEvent(LogicalKeyboardKey.arrowDown);
        await tester.pumpAndSettle();
        await tester.sendKeyEvent(LogicalKeyboardKey.enter);
        await tester.pumpAndSettle();
        expect(
          find.text(ErwinDestination.savings.placeholderTitle),
          findsOneWidget,
        );

        // ArrowUp returns focus to Home, Space activates it.
        await tester.sendKeyEvent(LogicalKeyboardKey.arrowUp);
        await tester.pumpAndSettle();
        await tester.sendKeyEvent(LogicalKeyboardKey.space);
        await tester.pumpAndSettle();
        expect(
          find.text(ErwinDestination.home.placeholderTitle),
          findsOneWidget,
        );
      },
    );

    testWidgets('exposes accessible Semantics for mobile and desktop shells', (
      WidgetTester tester,
    ) async {
      final SemanticsHandle handle = tester.ensureSemantics();
      try {
        await pumpShell(tester, size: const Size(390, 844));
        expect(find.bySemanticsLabel('Quick add'), findsWidgets);

        await pumpShell(tester, size: const Size(1280, 800));
        expect(find.bySemanticsLabel('Search Erwin'), findsOneWidget);
        expect(find.bySemanticsLabel('Quick add'), findsWidgets);

        expect(
          tester.getSemantics(
            find.descendant(
              of: find.byKey(ErwinNavigationShell.desktopSidebarKey),
              matching: find.text('Home'),
            ),
          ),
          matchesSemantics(
            isSelected: true,
            hasSelectedState: true,
            isButton: true,
            isFocusable: true,
            hasTapAction: true,
            hasFocusAction: true,
            label: 'Home',
          ),
        );
        expect(
          tester.getSemantics(
            find.descendant(
              of: find.byKey(ErwinNavigationShell.desktopHeaderKey),
              matching: find.text('Home'),
            ),
          ),
          matchesSemantics(isHeader: true, label: 'Home'),
        );
      } finally {
        handle.dispose();
      }
    });

    testWidgets(
      'enforces >= 48x48dp interactive targets across desktop platforms',
      (WidgetTester tester) async {
        await pumpShell(tester, size: const Size(1280, 800));

        final Size searchSize = tester.getSize(
          find.byKey(ErwinNavigationShell.desktopSearchKey),
        );
        final Size quickAddSize = tester.getSize(
          find.byKey(ErwinNavigationShell.desktopQuickAddKey),
        );
        expect(searchSize.height, greaterThanOrEqualTo(48.0));
        expect(quickAddSize.height, greaterThanOrEqualTo(48.0));
        expect(quickAddSize.width, greaterThanOrEqualTo(48.0));

        for (final ErwinDestination destination in ErwinDestination.values) {
          final Finder itemInkWell = find.ancestor(
            of: find.descendant(
              of: find.byKey(ErwinNavigationShell.desktopSidebarKey),
              matching: find.text(destination.label),
            ),
            matching: find.byType(InkWell),
          );
          final Size itemSize = tester.getSize(itemInkWell.first);
          expect(itemSize.height, greaterThanOrEqualTo(48.0));
        }
      },
      variant: const TargetPlatformVariant(<TargetPlatform>{
        TargetPlatform.linux,
        TargetPlatform.macOS,
        TargetPlatform.windows,
      }),
    );

    testWidgets(
      'renders overflow-free across breakpoints and 1.5x text scale in light and dark themes',
      (WidgetTester tester) async {
        final List<(Size, double)> cases = <(Size, double)>[
          (const Size(360, 844), 1.0),
          (const Size(390, 844), 1.5),
          (const Size(839, 844), 1.0),
          (const Size(840, 800), 1.5),
          (const Size(1280, 800), 1.0),
        ];

        for (final ThemeData theme in <ThemeData>[
          AppTheme.light(),
          AppTheme.dark(),
        ]) {
          for (final (Size size, double scale) in cases) {
            await pumpShell(tester, size: size, theme: theme, textScale: scale);
            expect(tester.takeException(), isNull);
          }
        }
      },
    );

    testWidgets(
      'applies AppTheme colorScheme tokens to sidebar surface in light and dark modes',
      (WidgetTester tester) async {
        for (final ThemeData theme in <ThemeData>[
          AppTheme.light(),
          AppTheme.dark(),
        ]) {
          await pumpShell(tester, size: const Size(1280, 800), theme: theme);
          final Material sidebarMaterial = tester.widget<Material>(
            find
                .descendant(
                  of: find.byKey(ErwinNavigationShell.desktopSidebarKey),
                  matching: find.byType(Material),
                )
                .first,
          );
          expect(sidebarMaterial.color, theme.colorScheme.surfaceContainerLow);
        }
      },
    );
  });
}
