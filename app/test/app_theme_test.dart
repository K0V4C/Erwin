import 'dart:math' as math;

import 'package:erwin/core/theme/app_theme.dart';
import 'package:erwin/core/widgets/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';

double _linearizeChannel(double channel) {
  if (channel <= 0.04045) {
    return channel / 12.92;
  }
  return math.pow((channel + 0.055) / 1.055, 2.4).toDouble();
}

double _relativeLuminance(Color color) {
  expect(
    color.a,
    closeTo(1.0, 0.0001),
    reason: 'Contrast helper expects opaque colors (alpha == 1.0)',
  );
  final double r = _linearizeChannel(color.r);
  final double g = _linearizeChannel(color.g);
  final double b = _linearizeChannel(color.b);
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

double _wcagContrastRatio(Color foreground, Color background) {
  final double l1 = _relativeLuminance(foreground);
  final double l2 = _relativeLuminance(background);
  final double lighter = math.max(l1, l2);
  final double darker = math.min(l1, l2);
  return (lighter + 0.05) / (darker + 0.05);
}

void main() {
  group('AppTheme', () {
    test('light theme uses light brightness and attaches ErwinTokens', () {
      final ThemeData theme = AppTheme.light();
      expect(theme.brightness, Brightness.light);
      expect(theme.colorScheme.brightness, Brightness.light);
      expect(theme.extension<ErwinTokens>(), isNotNull);
      expect(AppTheme.seedColor, const Color(0xFFEA580C));
    });

    test('dark theme uses dark brightness and attaches ErwinTokens', () {
      final ThemeData theme = AppTheme.dark();
      expect(theme.brightness, Brightness.dark);
      expect(theme.colorScheme.brightness, Brightness.dark);
      expect(theme.extension<ErwinTokens>(), isNotNull);
    });

    test(
      'component themes enforce rounded corners and >= 48dp min targets',
      () {
        for (final ThemeData theme in <ThemeData>[
          AppTheme.light(),
          AppTheme.dark(),
        ]) {
          final ErwinTokens tokens = theme.extension<ErwinTokens>()!;
          expect(tokens.minTapTarget, greaterThanOrEqualTo(48.0));
          expect(theme.cardTheme.shape, isA<RoundedRectangleBorder>());

          final Size? filledMin = theme.filledButtonTheme.style?.minimumSize
              ?.resolve(<WidgetState>{});
          final Size? outlinedMin = theme.outlinedButtonTheme.style?.minimumSize
              ?.resolve(<WidgetState>{});
          expect(filledMin?.width, greaterThanOrEqualTo(48.0));
          expect(filledMin?.height, greaterThanOrEqualTo(48.0));
          expect(outlinedMin?.width, greaterThanOrEqualTo(48.0));
          expect(outlinedMin?.height, greaterThanOrEqualTo(48.0));

          expect(theme.navigationBarTheme.elevation, 0);
          expect(theme.navigationBarTheme.height, 68);
          expect(
            theme.navigationBarTheme.backgroundColor,
            theme.colorScheme.surfaceContainerLow,
          );
          expect(
            theme.navigationBarTheme.indicatorColor,
            theme.colorScheme.primaryContainer,
          );
          expect(
            theme.navigationBarTheme.iconTheme?.resolve(<WidgetState>{
              WidgetState.selected,
            })?.color,
            theme.colorScheme.onPrimaryContainer,
          );
          expect(
            theme.navigationBarTheme.iconTheme?.resolve(<WidgetState>{})?.color,
            theme.colorScheme.onSurfaceVariant,
          );

          expect(
            theme.floatingActionButtonTheme.backgroundColor,
            theme.colorScheme.primary,
          );
          expect(
            theme.floatingActionButtonTheme.foregroundColor,
            theme.colorScheme.onPrimary,
          );
          expect(
            theme.floatingActionButtonTheme.shape,
            isA<RoundedRectangleBorder>(),
          );
        }
      },
    );

    for (final (String mode, ThemeData Function() buildTheme)
        in <(String, ThemeData Function())>[
          ('light', AppTheme.light),
          ('dark', AppTheme.dark),
        ]) {
      test('$mode theme meets WCAG AA (>= 4.5:1) for all token pairs', () {
        final ThemeData theme = buildTheme();
        final ColorScheme colors = theme.colorScheme;
        final ErwinTokens tokens = theme.extension<ErwinTokens>()!;

        final Map<String, (Color, Color)> pairs = <String, (Color, Color)>{
          'onPrimary on primary': (colors.onPrimary, colors.primary),
          'onPrimaryContainer on primaryContainer': (
            colors.onPrimaryContainer,
            colors.primaryContainer,
          ),
          'onSurface on surface': (colors.onSurface, colors.surface),
          'primary on surface': (colors.primary, colors.surface),
          'onPastelTeal on pastelTeal': (
            tokens.onPastelTeal,
            tokens.pastelTeal,
          ),
          'onPastelPurple on pastelPurple': (
            tokens.onPastelPurple,
            tokens.pastelPurple,
          ),
          'onPastelYellow on pastelYellow': (
            tokens.onPastelYellow,
            tokens.pastelYellow,
          ),
          'onPositive on positive': (tokens.onPositive, tokens.positive),
          'onPositiveSurface on positiveSurface': (
            tokens.onPositiveSurface,
            tokens.positiveSurface,
          ),
          'onNegative on negative': (tokens.onNegative, tokens.negative),
          'onNegativeSurface on negativeSurface': (
            tokens.onNegativeSurface,
            tokens.negativeSurface,
          ),
          'onNeutral on neutral': (tokens.onNeutral, tokens.neutral),
        };

        for (final MapEntry<String, (Color, Color)> entry in pairs.entries) {
          final (Color fg, Color bg) = entry.value;
          final double ratio = _wcagContrastRatio(fg, bg);
          expect(
            ratio,
            greaterThanOrEqualTo(4.5),
            reason:
                '$mode ${entry.key} contrast ratio was ${ratio.toStringAsFixed(2)}:1 (< 4.5:1)',
          );
        }
      });

      test(
        '$mode theme panel and outlined button borders meet WCAG >= 3.0:1 against surface and surfaceContainerLow',
        () {
          final ThemeData theme = buildTheme();
          final ColorScheme colors = theme.colorScheme;
          final RoundedRectangleBorder cardShape =
              theme.cardTheme.shape! as RoundedRectangleBorder;
          final BorderSide outlinedSide = theme.outlinedButtonTheme.style!.side!
              .resolve(<WidgetState>{})!;

          final Map<String, (Color, Color)> borderPairs =
              <String, (Color, Color)>{
                'outline on surface': (colors.outline, colors.surface),
                'outline on surfaceContainerLow': (
                  colors.outline,
                  colors.surfaceContainerLow,
                ),
                'cardTheme border on surface': (
                  cardShape.side.color,
                  colors.surface,
                ),
                'cardTheme border on surfaceContainerLow': (
                  cardShape.side.color,
                  colors.surfaceContainerLow,
                ),
                'outlinedButton border on surface': (
                  outlinedSide.color,
                  colors.surface,
                ),
                'outlinedButton border on surfaceContainerLow': (
                  outlinedSide.color,
                  colors.surfaceContainerLow,
                ),
              };

          for (final MapEntry<String, (Color, Color)> entry
              in borderPairs.entries) {
            final (Color border, Color bg) = entry.value;
            final double ratio = _wcagContrastRatio(border, bg);
            expect(
              ratio,
              greaterThanOrEqualTo(3.0),
              reason:
                  '$mode ${entry.key} contrast ratio was ${ratio.toStringAsFixed(2)}:1 (< 3.0:1)',
            );
          }
        },
      );

      testWidgets(
        '$mode ErwinPanelCard rendered Material stroke meets WCAG >= 3.0:1 against fill and surface',
        (WidgetTester tester) async {
          final ThemeData theme = buildTheme();
          await tester.pumpWidget(
            MaterialApp(
              theme: theme,
              home: const Scaffold(
                body: ErwinPanelCard(child: Text('Panel stroke test')),
              ),
            ),
          );

          final Material panelMaterial = tester.widget<Material>(
            find.descendant(
              of: find.byType(ErwinPanelCard),
              matching: find.byType(Material),
            ),
          );
          final RoundedRectangleBorder shape =
              panelMaterial.shape! as RoundedRectangleBorder;
          final Color stroke = shape.side.color;
          final Color fill = panelMaterial.color!;
          final Color surface = theme.colorScheme.surface;

          expect(
            _wcagContrastRatio(stroke, fill),
            greaterThanOrEqualTo(3.0),
            reason: '$mode ErwinPanelCard stroke vs fill contrast < 3.0:1',
          );
          expect(
            _wcagContrastRatio(stroke, surface),
            greaterThanOrEqualTo(3.0),
            reason: '$mode ErwinPanelCard stroke vs surface contrast < 3.0:1',
          );
        },
      );
    }
  });

  group('ErwinTokens', () {
    test('copyWith overrides selected fields and preserves others', () {
      final ErwinTokens updated = ErwinTokens.light.copyWith(
        panelRadius: 20.0,
        spacingMd: 12.0,
      );
      expect(updated.panelRadius, 20.0);
      expect(updated.spacingMd, 12.0);
      expect(updated.pastelTeal, ErwinTokens.light.pastelTeal);
      expect(updated.minTapTarget, ErwinTokens.light.minTapTarget);
      expect(ErwinTokens.light.copyWith(), equals(ErwinTokens.light));
    });

    test('lerp interpolates smoothly between light and dark tokens', () {
      expect(
        ErwinTokens.light.lerp(ErwinTokens.dark, 0.0),
        equals(ErwinTokens.light),
      );
      expect(
        ErwinTokens.light.lerp(ErwinTokens.dark, 1.0),
        equals(ErwinTokens.dark),
      );
      expect(ErwinTokens.light.lerp(null, 0.5), equals(ErwinTokens.light));

      final ErwinTokens customTarget = ErwinTokens.dark.copyWith(
        panelRadius: 24.0,
      );
      final ErwinTokens mid = ErwinTokens.light.lerp(customTarget, 0.5);
      expect(mid.panelRadius, closeTo(20.0, 0.001));
      expect(
        mid.pastelTeal,
        Color.lerp(ErwinTokens.light.pastelTeal, customTarget.pastelTeal, 0.5),
      );
    });
  });
}
