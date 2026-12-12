import 'dart:io';

import 'package:erwin/core/theme/app_theme.dart';
import 'package:erwin/core/widgets/widgets.dart';
import 'package:flutter/semantics.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';

void main() {
  Future<void> pumpShowcase(
    WidgetTester tester, {
    required ThemeData theme,
    required Size viewport,
    VoidCallback? onPanelTap,
    VoidCallback? onPastelTap,
    VoidCallback? onHeaderAction,
    VoidCallback? onEmptyAction,
    VoidCallback? onErrorRetry,
  }) async {
    tester.view.physicalSize = viewport;
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);

    await tester.pumpWidget(
      MaterialApp(
        theme: theme,
        home: Scaffold(
          body: SingleChildScrollView(
            padding: const EdgeInsets.all(16),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: <Widget>[
                ErwinSectionHeader(
                  title: 'Portfolio Overview',
                  actionLabel: 'Manage',
                  onActionPressed: onHeaderAction ?? () {},
                ),
                const SizedBox(height: 8),
                ErwinPanelCard(
                  onTap: onPanelTap ?? () {},
                  child: const Text('Panel content'),
                ),
                const SizedBox(height: 8),
                ErwinPastelCard(
                  tone: ErwinPastelTone.teal,
                  icon: Icons.account_balance_wallet_outlined,
                  title: 'Cash Reserve',
                  value: r'$12,450',
                  subtitle: '+2.4% this month',
                  onTap: onPastelTap ?? () {},
                ),
                const SizedBox(height: 8),
                const ErwinPastelCard(
                  tone: ErwinPastelTone.purple,
                  title: 'Equities',
                  value: r'$48,920',
                ),
                const SizedBox(height: 8),
                const ErwinPastelCard(
                  tone: ErwinPastelTone.yellow,
                  title: 'Dividends',
                  value: r'$1,280',
                ),
                const SizedBox(height: 8),
                const ErwinStateView.loading(
                  title: 'Syncing',
                  message: 'Fetching latest prices',
                  progress: 0.5,
                ),
                const SizedBox(height: 8),
                ErwinStateView.empty(
                  title: 'No holdings yet',
                  message: 'Add your first holding to begin.',
                  actionLabel: 'Add holding',
                  onAction: onEmptyAction ?? () {},
                ),
                const SizedBox(height: 8),
                ErwinStateView.error(
                  title: 'Sync failed',
                  message: 'Network unavailable.',
                  onAction: onErrorRetry ?? () {},
                ),
              ],
            ),
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();
  }

  group('Erwin core widgets responsive & theme matrix', () {
    final List<(String, ThemeData Function())> themes =
        <(String, ThemeData Function())>[
          ('light', AppTheme.light),
          ('dark', AppTheme.dark),
        ];
    final List<(String, Size)> viewports = <(String, Size)>[
      ('narrow 390x844', const Size(390, 844)),
      ('wide 1280x800', const Size(1280, 800)),
    ];

    for (final (String themeName, ThemeData Function() buildTheme) in themes) {
      for (final (String vpName, Size viewport) in viewports) {
        testWidgets(
          'renders all 4 primitives without overflow in $themeName on $vpName',
          (WidgetTester tester) async {
            await pumpShowcase(tester, theme: buildTheme(), viewport: viewport);

            expect(tester.takeException(), isNull);
            expect(find.byType(ErwinSectionHeader), findsOneWidget);
            expect(find.byType(ErwinPanelCard), findsOneWidget);
            expect(find.byType(ErwinPastelCard), findsNWidgets(3));
            expect(find.byType(ErwinStateView), findsNWidgets(3));
          },
        );
      }
    }
  });

  group('Erwin core widgets interactions & tap targets', () {
    testWidgets(
      'interactive controls enforce >= 48x48dp targets and fire callbacks',
      (WidgetTester tester) async {
        int panelTaps = 0;
        int pastelTaps = 0;
        int headerTaps = 0;
        int emptyTaps = 0;
        int errorTaps = 0;

        await pumpShowcase(
          tester,
          theme: AppTheme.light(),
          viewport: const Size(390, 1400),
          onPanelTap: () => panelTaps++,
          onPastelTap: () => pastelTaps++,
          onHeaderAction: () => headerTaps++,
          onEmptyAction: () => emptyTaps++,
          onErrorRetry: () => errorTaps++,
        );

        final Finder headerButton = find.widgetWithText(TextButton, 'Manage');
        final Finder panelCard = find.byType(ErwinPanelCard);
        final Finder tealPastel = find.ancestor(
          of: find.text('Cash Reserve'),
          matching: find.byType(ErwinPastelCard),
        );
        final Finder emptyButton = find.widgetWithText(
          OutlinedButton,
          'Add holding',
        );
        final Finder retryButton = find.widgetWithText(FilledButton, 'Retry');

        for (final Finder finder in <Finder>[
          headerButton,
          panelCard,
          tealPastel,
          emptyButton,
          retryButton,
        ]) {
          final Size size = tester.getSize(finder);
          expect(size.width, greaterThanOrEqualTo(48.0));
          expect(size.height, greaterThanOrEqualTo(48.0));
        }

        await tester.tap(headerButton);
        await tester.tap(panelCard);
        await tester.tap(tealPastel);
        await tester.tap(emptyButton);
        await tester.tap(retryButton);
        await tester.pumpAndSettle();

        expect(headerTaps, 1);
        expect(panelTaps, 1);
        expect(pastelTaps, 1);
        expect(emptyTaps, 1);
        expect(errorTaps, 1);
      },
    );

    testWidgets('ErwinPastelCard applies ErwinTokens colors for each tone', (
      WidgetTester tester,
    ) async {
      for (final (ThemeData theme, ErwinTokens expectedTokens)
          in <(ThemeData, ErwinTokens)>[
            (AppTheme.light(), ErwinTokens.light),
            (AppTheme.dark(), ErwinTokens.dark),
          ]) {
        await pumpShowcase(
          tester,
          theme: theme,
          viewport: const Size(390, 1000),
        );

        final Material tealMaterial = tester.widget<Material>(
          find.descendant(
            of: find.ancestor(
              of: find.text('Cash Reserve'),
              matching: find.byType(ErwinPastelCard),
            ),
            matching: find.byType(Material),
          ),
        );
        final Material purpleMaterial = tester.widget<Material>(
          find.descendant(
            of: find.ancestor(
              of: find.text('Equities'),
              matching: find.byType(ErwinPastelCard),
            ),
            matching: find.byType(Material),
          ),
        );
        final Material yellowMaterial = tester.widget<Material>(
          find.descendant(
            of: find.ancestor(
              of: find.text('Dividends'),
              matching: find.byType(ErwinPastelCard),
            ),
            matching: find.byType(Material),
          ),
        );

        expect(tealMaterial.color, expectedTokens.pastelTeal);
        expect(purpleMaterial.color, expectedTokens.pastelPurple);
        expect(yellowMaterial.color, expectedTokens.pastelYellow);
      }
    });

    testWidgets(
      'desktop platforms preserve >= 48x48dp rendered button sizes',
      (WidgetTester tester) async {
        for (final ThemeData theme in <ThemeData>[
          AppTheme.light(),
          AppTheme.dark(),
        ]) {
          await tester.pumpWidget(
            MaterialApp(
              theme: theme,
              home: Scaffold(
                body: Wrap(
                  spacing: 8,
                  children: <Widget>[
                    FilledButton(onPressed: () {}, child: const Text('OK')),
                    OutlinedButton(onPressed: () {}, child: const Text('OK')),
                    TextButton(onPressed: () {}, child: const Text('OK')),
                  ],
                ),
              ),
            ),
          );
          await tester.pumpAndSettle();

          for (final Finder finder in <Finder>[
            find.byType(FilledButton),
            find.byType(OutlinedButton),
            find.byType(TextButton),
          ]) {
            final Size size = tester.getSize(finder);
            expect(
              size.width,
              greaterThanOrEqualTo(48.0),
              reason: '${theme.brightness} $finder width was ${size.width}',
            );
            expect(
              size.height,
              greaterThanOrEqualTo(48.0),
              reason: '${theme.brightness} $finder height was ${size.height}',
            );
          }
        }
      },
      variant: const TargetPlatformVariant(<TargetPlatform>{
        TargetPlatform.linux,
        TargetPlatform.macOS,
        TargetPlatform.windows,
      }),
    );

    testWidgets(
      'ErwinSectionHeader handles narrow 390dp viewport at 1.5x text scale with long action label',
      (WidgetTester tester) async {
        tester.view.physicalSize = const Size(390, 844);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(tester.view.resetPhysicalSize);
        addTearDown(tester.view.resetDevicePixelRatio);

        int actionTaps = 0;
        await tester.pumpWidget(
          MaterialApp(
            theme: AppTheme.light(),
            home: MediaQuery(
              data: const MediaQueryData(
                size: Size(390, 844),
                textScaler: TextScaler.linear(1.5),
              ),
              child: Scaffold(
                body: Padding(
                  padding: const EdgeInsets.all(16),
                  child: ErwinSectionHeader(
                    title: 'Recent Portfolio Activity',
                    actionLabel: 'View all portfolio holdings',
                    onActionPressed: () => actionTaps++,
                  ),
                ),
              ),
            ),
          ),
        );
        await tester.pumpAndSettle();

        expect(tester.takeException(), isNull);
        expect(find.text('Recent Portfolio Activity'), findsOneWidget);
        final Finder actionButton = find.widgetWithText(
          TextButton,
          'View all portfolio holdings',
        );
        expect(actionButton, findsOneWidget);
        final Size buttonSize = tester.getSize(actionButton);
        expect(buttonSize.width, greaterThanOrEqualTo(48.0));
        expect(buttonSize.height, greaterThanOrEqualTo(48.0));

        await tester.tap(actionButton);
        await tester.pumpAndSettle();
        expect(actionTaps, 1);
      },
    );

    testWidgets(
      'ErwinStateView scrolls cleanly in short 160dp parent and Retry remains tappable',
      (WidgetTester tester) async {
        tester.view.physicalSize = const Size(390, 844);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(tester.view.resetPhysicalSize);
        addTearDown(tester.view.resetDevicePixelRatio);

        int retryTaps = 0;
        await tester.pumpWidget(
          MaterialApp(
            theme: AppTheme.light(),
            home: Scaffold(
              body: SizedBox(
                width: 390,
                height: 160,
                child: ErwinStateView.error(
                  title: 'Unable to sync quotes',
                  message:
                      'Check your network connection and try refreshing again.',
                  onAction: () => retryTaps++,
                ),
              ),
            ),
          ),
        );
        await tester.pumpAndSettle();

        expect(tester.takeException(), isNull);
        final Finder retryButton = find.widgetWithText(FilledButton, 'Retry');
        await tester.ensureVisible(retryButton);
        await tester.pumpAndSettle();
        await tester.tap(retryButton);
        await tester.pumpAndSettle();
        expect(retryTaps, 1);
      },
    );

    testWidgets(
      'ErwinStateView renders cleanly as a non-flex child inside an unbounded-width Row',
      (WidgetTester tester) async {
        await tester.pumpWidget(
          MaterialApp(
            theme: AppTheme.light(),
            home: const Scaffold(
              body: SingleChildScrollView(
                scrollDirection: Axis.horizontal,
                child: Row(
                  children: <Widget>[
                    ErwinStateView.empty(
                      title: 'No items',
                      message: 'Nothing to show here.',
                    ),
                  ],
                ),
              ),
            ),
          ),
        );
        await tester.pumpAndSettle();

        expect(tester.takeException(), isNull);
        expect(find.text('No items'), findsOneWidget);
        expect(find.text('Nothing to show here.'), findsOneWidget);
      },
    );

    testWidgets(
      'ErwinStateView rendered semantics tree carries liveRegion status updates while Retry retains its tap action',
      (WidgetTester tester) async {
        final SemanticsHandle handle = tester.ensureSemantics();
        try {
          int retryTaps = 0;
          bool showError = false;
          late StateSetter setHostState;

          await tester.pumpWidget(
            MaterialApp(
              theme: AppTheme.light(),
              home: Scaffold(
                body: StatefulBuilder(
                  builder: (BuildContext context, StateSetter setState) {
                    setHostState = setState;
                    if (!showError) {
                      return const ErwinStateView.loading(
                        title: 'Refreshing portfolio',
                        progress: 0.4,
                      );
                    }
                    return ErwinStateView.error(
                      title: 'Sync failed',
                      message: 'Network unavailable.',
                      onAction: () => retryTaps++,
                    );
                  },
                ),
              ),
            ),
          );
          await tester.pumpAndSettle();

          final CircularProgressIndicator indicator = tester.widget(
            find.byType(CircularProgressIndicator),
          );
          expect(indicator.semanticsLabel, 'Refreshing portfolio');

          final Finder liveRegionFinder = find.byWidgetPredicate(
            (Widget widget) =>
                widget is Semantics && widget.properties.liveRegion == true,
          );
          expect(liveRegionFinder, findsOneWidget);

          final SemanticsNode loadingNode = tester.getSemantics(
            liveRegionFinder,
          );
          expect(
            loadingNode.getSemanticsData().flagsCollection.isLiveRegion,
            isTrue,
          );
          expect(loadingNode.label, contains('Refreshing portfolio'));

          setHostState(() => showError = true);
          await tester.pumpAndSettle();

          final SemanticsNode errorNode = tester.getSemantics(liveRegionFinder);
          expect(
            errorNode.getSemanticsData().flagsCollection.isLiveRegion,
            isTrue,
          );
          expect(errorNode.label, contains('Sync failed'));
          expect(errorNode.label, contains('Network unavailable.'));

          final Finder retryButton = find.widgetWithText(FilledButton, 'Retry');
          final SemanticsNode retryNode = tester.getSemantics(retryButton);
          expect(
            retryNode.getSemanticsData().hasAction(SemanticsAction.tap),
            isTrue,
          );
          expect(retryNode.id, isNot(errorNode.id));

          await tester.tap(retryButton);
          await tester.pumpAndSettle();
          expect(retryTaps, 1);
        } finally {
          handle.dispose();
        }
      },
    );

    testWidgets(
      'ErwinStateView.error renders visible disabled Retry button when onAction is null',
      (WidgetTester tester) async {
        await tester.pumpWidget(
          MaterialApp(
            theme: AppTheme.light(),
            home: const Scaffold(
              body: ErwinStateView.error(
                title: 'Sync unavailable',
                message: 'Service is undergoing maintenance.',
              ),
            ),
          ),
        );
        await tester.pumpAndSettle();

        final Finder retryFinder = find.widgetWithText(FilledButton, 'Retry');
        expect(retryFinder, findsOneWidget);
        final FilledButton retryButton = tester.widget<FilledButton>(
          retryFinder,
        );
        expect(retryButton.onPressed, isNull);
      },
    );
  });

  group('Design token discipline guard', () {
    test('lib/core/widgets/ and lib/features/ contain zero hardcoded Color(0x...) or fontSize: literals', () {
      final List<Directory> directories = <Directory>[
        Directory('lib/core/widgets'),
        Directory('lib/features'),
      ];
      final RegExp forbiddenColor = RegExp(r'Color\(0x');
      final RegExp forbiddenFontSize = RegExp(r'fontSize\s*:');
      final RegExp forbiddenMaterialImport = RegExp(
        r'package:flutter/material\.dart',
      );

      int scannedFiles = 0;
      for (final Directory dir in directories) {
        expect(
          dir.existsSync(),
          isTrue,
          reason: 'Expected directory ${dir.path} to exist',
        );
        for (final FileSystemEntity entity in dir.listSync(recursive: true)) {
          if (entity is! File || !entity.path.endsWith('.dart')) {
            continue;
          }
          scannedFiles++;
          final String source = entity.readAsStringSync();
          expect(
            forbiddenColor.hasMatch(source),
            isFalse,
            reason: 'Found hardcoded Color(0x...) literal in ${entity.path}',
          );
          expect(
            forbiddenFontSize.hasMatch(source),
            isFalse,
            reason: 'Found ad-hoc fontSize: literal in ${entity.path}',
          );
          expect(
            forbiddenMaterialImport.hasMatch(source),
            isFalse,
            reason:
                'Found forbidden package:flutter/material.dart import in ${entity.path}',
          );
        }
      }
      expect(scannedFiles, greaterThanOrEqualTo(6));
    });
  });
}
