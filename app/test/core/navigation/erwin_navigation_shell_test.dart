import 'package:erwin/core/l10n/l10n.dart';
import 'package:erwin/core/navigation/navigation.dart';
import 'package:erwin/core/theme/app_theme.dart';
import 'package:erwin/l10n/app_localizations.dart';
import 'package:erwin/l10n/app_localizations_en.dart';
import 'package:flutter/gestures.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';

import '../../golden/golden_test_helpers.dart';

void main() {
  final AppLocalizations l10n = AppLocalizationsEn();

  setUpAll(() async {
    TestWidgetsFlutterBinding.ensureInitialized();
    await loadGoldenMaterialFonts();
  });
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
        locale: ErwinLocaleOption.en.uiLocale,
        supportedLocales: ErwinL10n.supportedLocales,
        localizationsDelegates: ErwinL10n.localizationsDelegates,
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
          find.text(ErwinDestination.home.localizedPlaceholderTitle(l10n)),
          findsOneWidget,
        );

        for (final ErwinDestination destination in ErwinDestination.values.skip(
          1,
        )) {
          await tester.tap(
            find.descendant(
              of: find.byType(NavigationBar),
              matching: find.text(destination.localizedLabel(l10n)),
            ),
          );
          await tester.pumpAndSettle();
          expect(
            find.text(destination.localizedPlaceholderTitle(l10n)),
            findsOneWidget,
          );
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
            matching: find.text(destination.localizedLabel(l10n)),
          );
          expect(sidebarItem, findsOneWidget);
          await tester.tap(sidebarItem);
          await tester.pumpAndSettle();

          expect(
            find.descendant(
              of: find.byKey(ErwinNavigationShell.desktopHeaderKey),
              matching: find.text(destination.localizedLabel(l10n)),
            ),
            findsOneWidget,
          );
          expect(
            find.text(destination.localizedPlaceholderTitle(l10n)),
            findsOneWidget,
          );
          expect(
            find.text(destination.localizedDetailPlaceholderTitle(l10n)),
            findsOneWidget,
          );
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
          find.text(
            ErwinDestination.investments.localizedPlaceholderTitle(l10n),
          ),
          findsOneWidget,
        );

        await setViewport(tester, const Size(1280, 800));
        expect(
          find.byKey(ErwinNavigationShell.desktopSidebarKey),
          findsOneWidget,
        );
        expect(
          find.text(
            ErwinDestination.investments.localizedPlaceholderTitle(l10n),
          ),
          findsOneWidget,
        );
        expect(
          find.text(
            ErwinDestination.investments.localizedDetailPlaceholderTitle(l10n),
          ),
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
          find.text(ErwinDestination.budgets.localizedPlaceholderTitle(l10n)),
          findsOneWidget,
        );

        await setViewport(tester, const Size(390, 844));
        expect(find.byType(NavigationBar), findsOneWidget);
        expect(
          find.text(ErwinDestination.budgets.localizedPlaceholderTitle(l10n)),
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
          find.text(ErwinDestination.home.localizedPlaceholderTitle(l10n)),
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
          find.text(ErwinDestination.savings.localizedPlaceholderTitle(l10n)),
          findsNothing,
        );
      },
    );

    testWidgets(
      'invokes custom destinationBuilders with a context inside the shell Scaffold in mobile and desktop modes',
      (WidgetTester tester) async {
        for (final Size viewport in <Size>[
          const Size(390, 844),
          const Size(1280, 800),
        ]) {
          ScaffoldState? resolvedScaffold;
          await pumpShell(
            tester,
            size: viewport,
            destinationBuilders: <ErwinDestination, WidgetBuilder>{
              ErwinDestination.home: (BuildContext context) {
                resolvedScaffold = Scaffold.maybeOf(context);
                return const Center(child: Text('Scaffold-aware home'));
              },
            },
          );

          expect(find.text('Scaffold-aware home'), findsOneWidget);
          expect(
            resolvedScaffold,
            isNotNull,
            reason:
                'Custom destination builder should resolve shell Scaffold at $viewport',
          );
        }
      },
    );
  });

  group('Keyboard navigation, semantics, platform targets & theme tokens', () {
    testWidgets(
      'supports Alt+1..Alt+5 shortcuts, sidebar ArrowUp/ArrowDown/Home/End + Enter/Space, and Tab/Shift+Tab activation of Search and Quick add',
      (WidgetTester tester) async {
        int searchCount = 0;
        int quickAddCount = 0;
        await pumpShell(
          tester,
          size: const Size(1280, 800),
          onSearchPressed: () => searchCount++,
          onQuickAddPressed: () => quickAddCount++,
        );

        final List<(LogicalKeyboardKey, ErwinDestination)> shortcuts =
            <(LogicalKeyboardKey, ErwinDestination)>[
              (LogicalKeyboardKey.digit2, ErwinDestination.savings),
              (LogicalKeyboardKey.digit3, ErwinDestination.budgets),
              (LogicalKeyboardKey.digit4, ErwinDestination.investments),
              (LogicalKeyboardKey.digit5, ErwinDestination.profile),
              (LogicalKeyboardKey.digit1, ErwinDestination.home),
            ];

        for (final (LogicalKeyboardKey key, ErwinDestination expected)
            in shortcuts) {
          await tester.sendKeyDownEvent(LogicalKeyboardKey.altLeft);
          await tester.sendKeyEvent(key);
          await tester.sendKeyUpEvent(LogicalKeyboardKey.altLeft);
          await tester.pumpAndSettle();
          expect(
            find.text(expected.localizedPlaceholderTitle(l10n)),
            findsOneWidget,
          );
        }

        // Move focus into sidebar via Tab and navigate with ArrowDown + Enter.
        await tester.sendKeyEvent(LogicalKeyboardKey.tab);
        await tester.pumpAndSettle();
        await tester.sendKeyEvent(LogicalKeyboardKey.arrowDown);
        await tester.pumpAndSettle();
        await tester.sendKeyEvent(LogicalKeyboardKey.enter);
        await tester.pumpAndSettle();
        expect(
          find.text(ErwinDestination.savings.localizedPlaceholderTitle(l10n)),
          findsOneWidget,
        );

        // End jumps to Profile; Space activates it.
        await tester.sendKeyEvent(LogicalKeyboardKey.end);
        await tester.pumpAndSettle();
        await tester.sendKeyEvent(LogicalKeyboardKey.space);
        await tester.pumpAndSettle();
        expect(
          find.text(ErwinDestination.profile.localizedPlaceholderTitle(l10n)),
          findsOneWidget,
        );

        // Home jumps back to Home; ArrowUp wraps or returns cleanly.
        await tester.sendKeyEvent(LogicalKeyboardKey.home);
        await tester.pumpAndSettle();
        await tester.sendKeyEvent(LogicalKeyboardKey.enter);
        await tester.pumpAndSettle();
        expect(
          find.text(ErwinDestination.home.localizedPlaceholderTitle(l10n)),
          findsOneWidget,
        );

        // Tab past remaining 4 sidebar items to reach desktop Search.
        for (int i = 0; i < 5; i++) {
          await tester.sendKeyEvent(LogicalKeyboardKey.tab);
          await tester.pumpAndSettle();
        }
        await tester.sendKeyEvent(LogicalKeyboardKey.enter);
        await tester.pumpAndSettle();
        expect(searchCount, 1);

        // Tab to Quick add and activate with Space.
        await tester.sendKeyEvent(LogicalKeyboardKey.tab);
        await tester.pumpAndSettle();
        await tester.sendKeyEvent(LogicalKeyboardKey.space);
        await tester.pumpAndSettle();
        expect(quickAddCount, 1);

        // Shift+Tab back to Search and activate with Enter.
        await tester.sendKeyDownEvent(LogicalKeyboardKey.shiftLeft);
        await tester.sendKeyEvent(LogicalKeyboardKey.tab);
        await tester.sendKeyUpEvent(LogicalKeyboardKey.shiftLeft);
        await tester.pumpAndSettle();
        await tester.sendKeyEvent(LogicalKeyboardKey.enter);
        await tester.pumpAndSettle();
        expect(searchCount, 2);
      },
    );

    testWidgets(
      'scrolls focused sidebar destination into view on ArrowDown/ArrowUp/Home/End in a short desktop window',
      (WidgetTester tester) async {
        await pumpShell(tester, size: const Size(1024, 260));

        final Finder sidebarScrollFinder = find.descendant(
          of: find.byKey(ErwinNavigationShell.desktopSidebarKey),
          matching: find.byType(SingleChildScrollView),
        );
        expect(sidebarScrollFinder, findsOneWidget);
        final Rect viewportRect = tester.getRect(sidebarScrollFinder);

        Finder sidebarTile(ErwinDestination destination) {
          return find
              .ancestor(
                of: find.descendant(
                  of: find.byKey(ErwinNavigationShell.desktopSidebarKey),
                  matching: find.text(destination.localizedLabel(l10n)),
                ),
                matching: find.byType(InkWell),
              )
              .first;
        }

        // Tab into sidebar (focuses Home).
        await tester.sendKeyEvent(LogicalKeyboardKey.tab);
        await tester.pumpAndSettle();

        // Move down 4 times to Profile (initially offscreen at 260px height).
        for (int i = 0; i < 4; i++) {
          await tester.sendKeyEvent(LogicalKeyboardKey.arrowDown);
          await tester.pumpAndSettle();
        }

        final Rect profileRect = tester.getRect(
          sidebarTile(ErwinDestination.profile),
        );
        expect(profileRect.top, greaterThanOrEqualTo(viewportRect.top - 0.5));
        expect(
          profileRect.bottom,
          lessThanOrEqualTo(viewportRect.bottom + 0.5),
        );

        await tester.sendKeyEvent(LogicalKeyboardKey.enter);
        await tester.pumpAndSettle();
        expect(
          find.text(ErwinDestination.profile.localizedPlaceholderTitle(l10n)),
          findsOneWidget,
        );

        // Move back up 4 times to Home and verify Home is revealed before Space activation.
        for (int i = 0; i < 4; i++) {
          await tester.sendKeyEvent(LogicalKeyboardKey.arrowUp);
          await tester.pumpAndSettle();
        }

        final Rect homeRect = tester.getRect(
          sidebarTile(ErwinDestination.home),
        );
        expect(homeRect.top, greaterThanOrEqualTo(viewportRect.top - 0.5));
        expect(homeRect.bottom, lessThanOrEqualTo(viewportRect.bottom + 0.5));

        await tester.sendKeyEvent(LogicalKeyboardKey.space);
        await tester.pumpAndSettle();
        expect(
          find.text(ErwinDestination.home.localizedPlaceholderTitle(l10n)),
          findsOneWidget,
        );
      },
    );

    testWidgets(
      'reveals Savings when ArrowDown is pressed after wheel-scrolling sidebar to the bottom at 1024x260',
      (WidgetTester tester) async {
        await pumpShell(tester, size: const Size(1024, 260));

        final Finder sidebarScrollFinder = find.descendant(
          of: find.byKey(ErwinNavigationShell.desktopSidebarKey),
          matching: find.byType(SingleChildScrollView),
        );
        expect(sidebarScrollFinder, findsOneWidget);
        final Rect viewportRect = tester.getRect(sidebarScrollFinder);

        final Finder sidebarScrollableFinder = find.descendant(
          of: sidebarScrollFinder,
          matching: find.byType(Scrollable),
        );
        final ScrollableState sidebarScrollable = tester.state<ScrollableState>(
          sidebarScrollableFinder,
        );
        expect(sidebarScrollable.position.maxScrollExtent, greaterThan(0.0));

        Finder sidebarTile(ErwinDestination destination) {
          return find
              .ancestor(
                of: find.descendant(
                  of: find.byKey(ErwinNavigationShell.desktopSidebarKey),
                  matching: find.text(destination.localizedLabel(l10n)),
                ),
                matching: find.byType(InkWell),
              )
              .first;
        }

        // Tab into sidebar (focuses Home).
        await tester.sendKeyEvent(LogicalKeyboardKey.tab);
        await tester.pumpAndSettle();

        // Wheel-scroll the sidebar to the bottom without moving focus from Home.
        final TestPointer pointer = TestPointer(1, PointerDeviceKind.mouse);
        await tester.sendEventToBinding(pointer.hover(viewportRect.center));
        await tester.sendEventToBinding(
          pointer.scroll(
            Offset(0, sidebarScrollable.position.maxScrollExtent + 200),
          ),
        );
        await tester.pumpAndSettle();

        expect(
          sidebarScrollable.position.pixels,
          closeTo(sidebarScrollable.position.maxScrollExtent, 0.5),
        );
        final Rect clippedSavingsRect = tester.getRect(
          sidebarTile(ErwinDestination.savings),
        );
        expect(clippedSavingsRect.top, lessThan(viewportRect.top));

        // Pressing ArrowDown moves focus from Home -> Savings, which is above
        // the viewport and must be scrolled UP into view before Enter activates it.
        await tester.sendKeyEvent(LogicalKeyboardKey.arrowDown);
        await tester.pumpAndSettle();

        final Rect revealedSavingsRect = tester.getRect(
          sidebarTile(ErwinDestination.savings),
        );
        expect(
          revealedSavingsRect.top,
          greaterThanOrEqualTo(viewportRect.top - 0.5),
        );
        expect(
          revealedSavingsRect.bottom,
          lessThanOrEqualTo(viewportRect.bottom + 0.5),
        );

        await tester.sendKeyEvent(LogicalKeyboardKey.enter);
        await tester.pumpAndSettle();
        expect(
          find.text(ErwinDestination.savings.localizedPlaceholderTitle(l10n)),
          findsOneWidget,
        );
      },
    );

    testWidgets(
      'supports mobile keyboard traversal (Tab/Shift+Tab) and activation for FAB and bottom bar destinations',
      (WidgetTester tester) async {
        int quickAddCount = 0;
        await pumpShell(
          tester,
          size: const Size(390, 844),
          onQuickAddPressed: () => quickAddCount++,
        );

        // Tab until mobile FAB has primary focus, then activate with Enter.
        final Finder fabFinder = find.byKey(
          ErwinNavigationShell.mobileQuickAddKey,
        );
        bool fabFocused = false;
        for (int i = 0; i < 10; i++) {
          await tester.sendKeyEvent(LogicalKeyboardKey.tab);
          await tester.pumpAndSettle();
          final FocusNode? primary = FocusManager.instance.primaryFocus;
          if (primary?.context != null &&
              find
                  .ancestor(
                    of: find.byWidget(primary!.context!.widget),
                    matching: fabFinder,
                  )
                  .evaluate()
                  .isNotEmpty) {
            fabFocused = true;
            break;
          }
        }
        expect(fabFocused, isTrue);
        await tester.sendKeyEvent(LogicalKeyboardKey.enter);
        await tester.pumpAndSettle();
        expect(quickAddCount, 1);

        // Continue Tabbing into NavigationBar: Home -> Savings, then activate with Enter.
        await tester.sendKeyEvent(LogicalKeyboardKey.tab);
        await tester.pumpAndSettle();
        await tester.sendKeyEvent(LogicalKeyboardKey.tab);
        await tester.pumpAndSettle();
        await tester.sendKeyEvent(LogicalKeyboardKey.enter);
        await tester.pumpAndSettle();
        expect(
          find.text(ErwinDestination.savings.localizedPlaceholderTitle(l10n)),
          findsOneWidget,
        );

        // Shift+Tab back to Home and activate with Space.
        await tester.sendKeyDownEvent(LogicalKeyboardKey.shiftLeft);
        await tester.sendKeyEvent(LogicalKeyboardKey.tab);
        await tester.sendKeyUpEvent(LogicalKeyboardKey.shiftLeft);
        await tester.pumpAndSettle();
        await tester.sendKeyEvent(LogicalKeyboardKey.space);
        await tester.pumpAndSettle();
        expect(
          find.text(ErwinDestination.home.localizedPlaceholderTitle(l10n)),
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
        expect(searchSize.width, greaterThanOrEqualTo(48.0));
        expect(searchSize.height, greaterThanOrEqualTo(48.0));
        expect(quickAddSize.width, greaterThanOrEqualTo(48.0));
        expect(quickAddSize.height, greaterThanOrEqualTo(48.0));

        for (final ErwinDestination destination in ErwinDestination.values) {
          final Finder itemInkWell = find.ancestor(
            of: find.descendant(
              of: find.byKey(ErwinNavigationShell.desktopSidebarKey),
              matching: find.text(destination.localizedLabel(l10n)),
            ),
            matching: find.byType(InkWell),
          );
          final Size itemSize = tester.getSize(itemInkWell.first);
          expect(itemSize.width, greaterThanOrEqualTo(48.0));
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
      'enforces >= 48x48dp interactive targets across mobile platforms',
      (WidgetTester tester) async {
        await pumpShell(tester, size: const Size(390, 844));

        final Size fabSize = tester.getSize(
          find.byKey(ErwinNavigationShell.mobileQuickAddKey),
        );
        expect(fabSize.width, greaterThanOrEqualTo(48.0));
        expect(fabSize.height, greaterThanOrEqualTo(48.0));

        final Finder navBarFinder = find.byType(NavigationBar);
        for (final ErwinDestination destination in ErwinDestination.values) {
          final Finder destinationTarget = find.ancestor(
            of: find.descendant(
              of: navBarFinder,
              matching: find.text(destination.localizedLabel(l10n)),
            ),
            matching: find.byType(NavigationDestination),
          );
          final Size targetSize = tester.getSize(destinationTarget.first);
          expect(
            targetSize.width,
            greaterThanOrEqualTo(48.0),
            reason:
                'Mobile nav target width for ${destination.localizedLabel(l10n)}',
          );
          expect(
            targetSize.height,
            greaterThanOrEqualTo(48.0),
            reason:
                'Mobile nav target height for ${destination.localizedLabel(l10n)}',
          );
        }
      },
      variant: const TargetPlatformVariant(<TargetPlatform>{
        TargetPlatform.android,
        TargetPlatform.iOS,
      }),
    );

    testWidgets(
      'keeps Investments desktop heading untruncated at 840x800 and 1.5x text scale',
      (WidgetTester tester) async {
        await pumpShell(
          tester,
          size: const Size(840, 800),
          textScale: 1.5,
          initialDestination: ErwinDestination.investments,
        );
        expect(tester.takeException(), isNull);

        final Finder headingFinder = find.descendant(
          of: find.byKey(ErwinNavigationShell.desktopHeaderKey),
          matching: find.text('Investments'),
        );
        expect(headingFinder, findsOneWidget);

        final RenderParagraph headingParagraph = tester
            .renderObject<RenderParagraph>(headingFinder);
        expect(
          headingParagraph.didExceedMaxLines,
          isFalse,
          reason: 'Investments heading must not truncate with ellipsis at 840x800 and 1.5x scale',
        );

        final Size searchSize = tester.getSize(
          find.byKey(ErwinNavigationShell.desktopSearchKey),
        );
        final Size quickAddSize = tester.getSize(
          find.byKey(ErwinNavigationShell.desktopQuickAddKey),
        );
        expect(searchSize.width, greaterThanOrEqualTo(48.0));
        expect(searchSize.height, greaterThanOrEqualTo(48.0));
        expect(quickAddSize.width, greaterThanOrEqualTo(48.0));
        expect(quickAddSize.height, greaterThanOrEqualTo(48.0));
      },
    );

    testWidgets(
      'keeps all mobile NavigationBar icons and wrapped labels inside bar bounds and below FAB at 390x844 and 1.5x scale',
      (WidgetTester tester) async {
        await pumpShell(tester, size: const Size(390, 844), textScale: 1.5);
        expect(tester.takeException(), isNull);

        final Finder navBarFinder = find.byType(NavigationBar);
        final Rect navBarRect = tester.getRect(navBarFinder);
        final Rect fabRect = tester.getRect(
          find.byKey(ErwinNavigationShell.mobileQuickAddKey),
        );

        expect(fabRect.bottom, lessThanOrEqualTo(navBarRect.top));

        for (final ErwinDestination destination in ErwinDestination.values) {
          final Finder labelFinder = find.descendant(
            of: navBarFinder,
            matching: find.text(destination.localizedLabel(l10n)),
          );
          expect(labelFinder, findsOneWidget);
          final Rect labelRect = tester.getRect(labelFinder);
          expect(
            labelRect.top,
            greaterThanOrEqualTo(navBarRect.top),
            reason:
                '${destination.localizedLabel(l10n)} label top clipped above bar',
          );
          expect(
            labelRect.bottom,
            lessThanOrEqualTo(navBarRect.bottom),
            reason:
                '${destination.localizedLabel(l10n)} label bottom clipped below bar',
          );
          expect(
            labelRect.left,
            greaterThanOrEqualTo(navBarRect.left),
            reason: '${destination.localizedLabel(l10n)} label left clipped',
          );
          expect(
            labelRect.right,
            lessThanOrEqualTo(navBarRect.right),
            reason: '${destination.localizedLabel(l10n)} label right clipped',
          );
          expect(labelRect.overlaps(fabRect), isFalse);

          final IconData expectedIcon = destination == ErwinDestination.home
              ? destination.selectedIcon
              : destination.icon;
          final Finder iconFinder = find.descendant(
            of: navBarFinder,
            matching: find.byIcon(expectedIcon),
          );
          expect(iconFinder, findsOneWidget);
          final Rect iconRect = tester.getRect(iconFinder);
          expect(
            iconRect.top,
            greaterThanOrEqualTo(navBarRect.top),
            reason:
                '${destination.localizedLabel(l10n)} icon top clipped above bar',
          );
          expect(
            iconRect.bottom,
            lessThanOrEqualTo(navBarRect.bottom),
            reason:
                '${destination.localizedLabel(l10n)} icon bottom clipped below bar',
          );
          expect(iconRect.overlaps(fabRect), isFalse);
        }
      },
    );

    testWidgets(
      'keeps mobile NavigationBar at compact themed 68dp height when 1.5x labels fit on one line at 640x360',
      (WidgetTester tester) async {
        await pumpShell(tester, size: const Size(640, 360), textScale: 1.5);
        expect(tester.takeException(), isNull);

        final Finder navBarFinder = find.byType(NavigationBar);
        final Rect navBarRect = tester.getRect(navBarFinder);
        expect(navBarRect.height, equals(68.0));

        for (final ErwinDestination destination in ErwinDestination.values) {
          final Finder labelFinder = find.descendant(
            of: navBarFinder,
            matching: find.text(destination.localizedLabel(l10n)),
          );
          expect(labelFinder, findsOneWidget);
          final Rect labelRect = tester.getRect(labelFinder);
          expect(labelRect.top, greaterThanOrEqualTo(navBarRect.top));
          expect(labelRect.bottom, lessThanOrEqualTo(navBarRect.bottom));

          final IconData expectedIcon = destination == ErwinDestination.home
              ? destination.selectedIcon
              : destination.icon;
          final Finder iconFinder = find.descendant(
            of: navBarFinder,
            matching: find.byIcon(expectedIcon),
          );
          expect(iconFinder, findsOneWidget);
          final Rect iconRect = tester.getRect(iconFinder);
          expect(iconRect.top, greaterThanOrEqualTo(navBarRect.top));
          expect(iconRect.bottom, lessThanOrEqualTo(navBarRect.bottom));
        }
      },
    );

    testWidgets(
      'keeps compact quick-entry sheet scrollable and Close button reachable at 640x360 landscape and 1.5x scale',
      (WidgetTester tester) async {
        await pumpShell(tester, size: const Size(640, 360), textScale: 1.5);
        expect(tester.takeException(), isNull);

        await tester.tap(find.byKey(ErwinNavigationShell.mobileQuickAddKey));
        await tester.pumpAndSettle();
        expect(tester.takeException(), isNull);

        expect(find.text('Quick entry'), findsOneWidget);
        final Finder closeButton = find.widgetWithText(FilledButton, 'Close');
        expect(closeButton, findsOneWidget);

        await tester.ensureVisible(closeButton);
        await tester.pumpAndSettle();

        final Size closeSize = tester.getSize(closeButton);
        expect(closeSize.width, greaterThanOrEqualTo(48.0));
        expect(closeSize.height, greaterThanOrEqualTo(48.0));

        await tester.tap(closeButton);
        await tester.pumpAndSettle();
        expect(find.text('Quick entry'), findsNothing);
      },
    );

    testWidgets(
      'scrolls quick-entry sheet content and dismisses via Close on a short 640x220 viewport at 1.5x scale',
      (WidgetTester tester) async {
        await pumpShell(tester, size: const Size(640, 220), textScale: 1.5);
        expect(tester.takeException(), isNull);

        await tester.tap(find.byKey(ErwinNavigationShell.mobileQuickAddKey));
        await tester.pumpAndSettle();
        expect(tester.takeException(), isNull);

        expect(find.text('Quick entry'), findsOneWidget);
        final Finder sheetScrollableFinder = find.ancestor(
          of: find.text('Quick entry'),
          matching: find.byType(Scrollable),
        );
        expect(sheetScrollableFinder, findsOneWidget);

        final ScrollableState sheetScrollable = tester.state<ScrollableState>(
          sheetScrollableFinder,
        );
        expect(sheetScrollable.position.maxScrollExtent, greaterThan(0.0));
        expect(sheetScrollable.position.pixels, equals(0.0));

        final Finder closeButton = find.widgetWithText(FilledButton, 'Close');
        expect(closeButton, findsOneWidget);

        await tester.drag(sheetScrollableFinder, const Offset(0, -200));
        await tester.pumpAndSettle();
        expect(sheetScrollable.position.pixels, greaterThan(0.0));

        final Rect sheetViewport = tester.getRect(sheetScrollableFinder);
        final Rect closeRect = tester.getRect(closeButton);
        expect(closeRect.top, greaterThanOrEqualTo(sheetViewport.top - 0.5));
        expect(closeRect.bottom, lessThanOrEqualTo(sheetViewport.bottom + 0.5));
        expect(closeRect.width, greaterThanOrEqualTo(48.0));
        expect(closeRect.height, greaterThanOrEqualTo(48.0));

        await tester.tap(closeButton);
        await tester.pumpAndSettle();
        expect(find.text('Quick entry'), findsNothing);
      },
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

    testWidgets(
      'isolates custom destinationBuilder widget state when switching tabs directly',
      (WidgetTester tester) async {
        await pumpShell(
          tester,
          size: const Size(1280, 800),
          initialDestination: ErwinDestination.savings,
          destinationBuilders: <ErwinDestination, WidgetBuilder>{
            ErwinDestination.savings: (BuildContext context) =>
                TextFormField(initialValue: 'Savings draft'),
            ErwinDestination.budgets: (BuildContext context) =>
                TextFormField(initialValue: 'Budget draft'),
          },
        );

        expect(find.text('Savings draft'), findsOneWidget);

        await tester.enterText(find.byType(TextFormField), 'Edited savings');
        await tester.pumpAndSettle();
        expect(find.text('Edited savings'), findsOneWidget);

        final Finder budgetsItem = find.descendant(
          of: find.byKey(ErwinNavigationShell.desktopSidebarKey),
          matching: find.text(ErwinDestination.budgets.localizedLabel(l10n)),
        );
        await tester.tap(budgetsItem);
        await tester.pumpAndSettle();

        expect(find.text('Budget draft'), findsOneWidget);
        expect(find.text('Edited savings'), findsNothing);
      },
    );

    testWidgets(
      'handles PageDown from desktop Search without PrimaryScrollController conflict on wide Android/iOS',
      (WidgetTester tester) async {
        await pumpShell(tester, size: const Size(1280, 800));
        expect(tester.takeException(), isNull);

        final Finder searchFinder = find.byKey(
          ErwinNavigationShell.desktopSearchKey,
        );
        bool searchFocused = false;
        for (int i = 0; i < 10; i++) {
          await tester.sendKeyEvent(LogicalKeyboardKey.tab);
          await tester.pumpAndSettle();
          final FocusNode? primary = FocusManager.instance.primaryFocus;
          if (primary?.context != null &&
              find
                  .ancestor(
                    of: find.byWidget(primary!.context!.widget),
                    matching: searchFinder,
                  )
                  .evaluate()
                  .isNotEmpty) {
            searchFocused = true;
            break;
          }
        }
        expect(searchFocused, isTrue);

        await tester.sendKeyEvent(LogicalKeyboardKey.pageDown);
        await tester.pumpAndSettle();
        expect(tester.takeException(), isNull);
      },
      variant: TargetPlatformVariant.mobile(),
    );

    testWidgets(
      'scrolls desktop Quick entry dialog explanation and dismisses via Close at 1024x220 and 1.5x scale',
      (WidgetTester tester) async {
        await pumpShell(tester, size: const Size(1024, 220), textScale: 1.5);
        expect(tester.takeException(), isNull);

        await tester.tap(find.byKey(ErwinNavigationShell.desktopQuickAddKey));
        await tester.pumpAndSettle();
        expect(tester.takeException(), isNull);

        expect(find.byType(AlertDialog), findsOneWidget);
        expect(find.text('Quick entry'), findsOneWidget);

        const String explanation =
            'Quickly log transactions, transfers, or savings updates from anywhere in Erwin.';
        final Finder explanationFinder = find.text(explanation);
        expect(explanationFinder, findsOneWidget);

        final Finder dialogScrollableFinder = find.ancestor(
          of: find.text('Quick entry'),
          matching: find.byType(Scrollable),
        );
        expect(dialogScrollableFinder, findsOneWidget);

        final ScrollableState dialogScrollable = tester.state<ScrollableState>(
          dialogScrollableFinder,
        );
        expect(dialogScrollable.position.maxScrollExtent, greaterThan(0.0));

        await tester.drag(dialogScrollableFinder, const Offset(0, -200));
        await tester.pumpAndSettle();
        expect(tester.takeException(), isNull);
        expect(dialogScrollable.position.pixels, greaterThan(0.0));

        final Rect dialogViewport = tester.getRect(dialogScrollableFinder);
        final Rect explanationRect = tester.getRect(explanationFinder);
        expect(
          explanationRect.top,
          greaterThanOrEqualTo(dialogViewport.top - 0.5),
        );
        expect(
          explanationRect.bottom,
          lessThanOrEqualTo(dialogViewport.bottom + 0.5),
        );

        final Finder closeButton = find.widgetWithText(FilledButton, 'Close');
        expect(closeButton, findsOneWidget);
        await tester.tap(closeButton);
        await tester.pumpAndSettle();
        expect(find.byType(AlertDialog), findsNothing);
      },
    );
  });
}
