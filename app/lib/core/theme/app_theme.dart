import 'dart:ui' show lerpDouble;

import 'package:material_ui/material_ui.dart';

/// Typed design tokens for Erwin's warm-orange visual language, pastel summary
/// cards, semantic financial delta indicators, and rounded panel geometry.
@immutable
class ErwinTokens extends ThemeExtension<ErwinTokens> {
  const ErwinTokens({
    required this.pastelTeal,
    required this.onPastelTeal,
    required this.pastelPurple,
    required this.onPastelPurple,
    required this.pastelYellow,
    required this.onPastelYellow,
    required this.positive,
    required this.onPositive,
    required this.positiveSurface,
    required this.onPositiveSurface,
    required this.negative,
    required this.onNegative,
    required this.negativeSurface,
    required this.onNegativeSurface,
    required this.neutral,
    required this.onNeutral,
    this.panelRadius = 16.0,
    this.cardRadius = 16.0,
    this.panelBorderWidth = 1.0,
    this.spacingXs = 4.0,
    this.spacingSm = 8.0,
    this.spacingMd = 16.0,
    this.spacingLg = 24.0,
    this.minTapTarget = 48.0,
  });

  final Color pastelTeal;
  final Color onPastelTeal;
  final Color pastelPurple;
  final Color onPastelPurple;
  final Color pastelYellow;
  final Color onPastelYellow;

  final Color positive;
  final Color onPositive;
  final Color positiveSurface;
  final Color onPositiveSurface;
  final Color negative;
  final Color onNegative;
  final Color negativeSurface;
  final Color onNegativeSurface;
  final Color neutral;
  final Color onNeutral;

  final double panelRadius;
  final double cardRadius;
  final double panelBorderWidth;
  final double spacingXs;
  final double spacingSm;
  final double spacingMd;
  final double spacingLg;
  final double minTapTarget;

  static const ErwinTokens light = ErwinTokens(
    pastelTeal: Color(0xFFD9F2EC),
    onPastelTeal: Color(0xFF0E3F37),
    pastelPurple: Color(0xFFECE6FB),
    onPastelPurple: Color(0xFF331F5C),
    pastelYellow: Color(0xFFFEF3C7),
    onPastelYellow: Color(0xFF4A2F05),
    positive: Color(0xFF157A3E),
    onPositive: Color(0xFFFFFFFF),
    positiveSurface: Color(0xFFDCFCE7),
    onPositiveSurface: Color(0xFF14532D),
    negative: Color(0xFFC81E1E),
    onNegative: Color(0xFFFFFFFF),
    negativeSurface: Color(0xFFFEE2E2),
    onNegativeSurface: Color(0xFF7F1D1D),
    neutral: Color(0xFF57534E),
    onNeutral: Color(0xFFFFFFFF),
  );

  static const ErwinTokens dark = ErwinTokens(
    pastelTeal: Color(0xFF14352F),
    onPastelTeal: Color(0xFFC8F5EC),
    pastelPurple: Color(0xFF281F42),
    onPastelPurple: Color(0xFFE7DDFD),
    pastelYellow: Color(0xFF382A10),
    onPastelYellow: Color(0xFFFDECB8),
    positive: Color(0xFF4ADE80),
    onPositive: Color(0xFF052E16),
    positiveSurface: Color(0xFF113521),
    onPositiveSurface: Color(0xFFBBF7D0),
    negative: Color(0xFFF87171),
    onNegative: Color(0xFF450A0A),
    negativeSurface: Color(0xFF3F1515),
    onNegativeSurface: Color(0xFFFECACA),
    neutral: Color(0xFFD6D3D1),
    onNeutral: Color(0xFF1C1917),
  );

  /// Retrieves [ErwinTokens] from the nearest [Theme], falling back to the
  /// brightness-matched default token set when not explicitly attached.
  static ErwinTokens of(BuildContext context) {
    final ThemeData theme = Theme.of(context);
    return theme.extension<ErwinTokens>() ??
        (theme.brightness == Brightness.dark ? dark : light);
  }

  @override
  ErwinTokens copyWith({
    Color? pastelTeal,
    Color? onPastelTeal,
    Color? pastelPurple,
    Color? onPastelPurple,
    Color? pastelYellow,
    Color? onPastelYellow,
    Color? positive,
    Color? onPositive,
    Color? positiveSurface,
    Color? onPositiveSurface,
    Color? negative,
    Color? onNegative,
    Color? negativeSurface,
    Color? onNegativeSurface,
    Color? neutral,
    Color? onNeutral,
    double? panelRadius,
    double? cardRadius,
    double? panelBorderWidth,
    double? spacingXs,
    double? spacingSm,
    double? spacingMd,
    double? spacingLg,
    double? minTapTarget,
  }) {
    return ErwinTokens(
      pastelTeal: pastelTeal ?? this.pastelTeal,
      onPastelTeal: onPastelTeal ?? this.onPastelTeal,
      pastelPurple: pastelPurple ?? this.pastelPurple,
      onPastelPurple: onPastelPurple ?? this.onPastelPurple,
      pastelYellow: pastelYellow ?? this.pastelYellow,
      onPastelYellow: onPastelYellow ?? this.onPastelYellow,
      positive: positive ?? this.positive,
      onPositive: onPositive ?? this.onPositive,
      positiveSurface: positiveSurface ?? this.positiveSurface,
      onPositiveSurface: onPositiveSurface ?? this.onPositiveSurface,
      negative: negative ?? this.negative,
      onNegative: onNegative ?? this.onNegative,
      negativeSurface: negativeSurface ?? this.negativeSurface,
      onNegativeSurface: onNegativeSurface ?? this.onNegativeSurface,
      neutral: neutral ?? this.neutral,
      onNeutral: onNeutral ?? this.onNeutral,
      panelRadius: panelRadius ?? this.panelRadius,
      cardRadius: cardRadius ?? this.cardRadius,
      panelBorderWidth: panelBorderWidth ?? this.panelBorderWidth,
      spacingXs: spacingXs ?? this.spacingXs,
      spacingSm: spacingSm ?? this.spacingSm,
      spacingMd: spacingMd ?? this.spacingMd,
      spacingLg: spacingLg ?? this.spacingLg,
      minTapTarget: minTapTarget ?? this.minTapTarget,
    );
  }

  @override
  ErwinTokens lerp(covariant ThemeExtension<ErwinTokens>? other, double t) {
    if (other is! ErwinTokens) {
      return this;
    }
    return ErwinTokens(
      pastelTeal: Color.lerp(pastelTeal, other.pastelTeal, t)!,
      onPastelTeal: Color.lerp(onPastelTeal, other.onPastelTeal, t)!,
      pastelPurple: Color.lerp(pastelPurple, other.pastelPurple, t)!,
      onPastelPurple: Color.lerp(onPastelPurple, other.onPastelPurple, t)!,
      pastelYellow: Color.lerp(pastelYellow, other.pastelYellow, t)!,
      onPastelYellow: Color.lerp(onPastelYellow, other.onPastelYellow, t)!,
      positive: Color.lerp(positive, other.positive, t)!,
      onPositive: Color.lerp(onPositive, other.onPositive, t)!,
      positiveSurface: Color.lerp(positiveSurface, other.positiveSurface, t)!,
      onPositiveSurface: Color.lerp(
        onPositiveSurface,
        other.onPositiveSurface,
        t,
      )!,
      negative: Color.lerp(negative, other.negative, t)!,
      onNegative: Color.lerp(onNegative, other.onNegative, t)!,
      negativeSurface: Color.lerp(negativeSurface, other.negativeSurface, t)!,
      onNegativeSurface: Color.lerp(
        onNegativeSurface,
        other.onNegativeSurface,
        t,
      )!,
      neutral: Color.lerp(neutral, other.neutral, t)!,
      onNeutral: Color.lerp(onNeutral, other.onNeutral, t)!,
      panelRadius: lerpDouble(panelRadius, other.panelRadius, t)!,
      cardRadius: lerpDouble(cardRadius, other.cardRadius, t)!,
      panelBorderWidth: lerpDouble(
        panelBorderWidth,
        other.panelBorderWidth,
        t,
      )!,
      spacingXs: lerpDouble(spacingXs, other.spacingXs, t)!,
      spacingSm: lerpDouble(spacingSm, other.spacingSm, t)!,
      spacingMd: lerpDouble(spacingMd, other.spacingMd, t)!,
      spacingLg: lerpDouble(spacingLg, other.spacingLg, t)!,
      minTapTarget: lerpDouble(minTapTarget, other.minTapTarget, t)!,
    );
  }

  @override
  bool operator ==(Object other) {
    if (identical(this, other)) {
      return true;
    }
    return other is ErwinTokens &&
        other.pastelTeal == pastelTeal &&
        other.onPastelTeal == onPastelTeal &&
        other.pastelPurple == pastelPurple &&
        other.onPastelPurple == onPastelPurple &&
        other.pastelYellow == pastelYellow &&
        other.onPastelYellow == onPastelYellow &&
        other.positive == positive &&
        other.onPositive == onPositive &&
        other.positiveSurface == positiveSurface &&
        other.onPositiveSurface == onPositiveSurface &&
        other.negative == negative &&
        other.onNegative == onNegative &&
        other.negativeSurface == negativeSurface &&
        other.onNegativeSurface == onNegativeSurface &&
        other.neutral == neutral &&
        other.onNeutral == onNeutral &&
        other.panelRadius == panelRadius &&
        other.cardRadius == cardRadius &&
        other.panelBorderWidth == panelBorderWidth &&
        other.spacingXs == spacingXs &&
        other.spacingSm == spacingSm &&
        other.spacingMd == spacingMd &&
        other.spacingLg == spacingLg &&
        other.minTapTarget == minTapTarget;
  }

  @override
  int get hashCode => Object.hashAll(<Object?>[
    pastelTeal,
    onPastelTeal,
    pastelPurple,
    onPastelPurple,
    pastelYellow,
    onPastelYellow,
    positive,
    onPositive,
    positiveSurface,
    onPositiveSurface,
    negative,
    onNegative,
    negativeSurface,
    onNegativeSurface,
    neutral,
    onNeutral,
    panelRadius,
    cardRadius,
    panelBorderWidth,
    spacingXs,
    spacingSm,
    spacingMd,
    spacingLg,
    minTapTarget,
  ]);
}

abstract final class AppTheme {
  static const Color seedColor = Color(0xFFEA580C);
  static const Color _lightPrimary = Color(0xFFC2410C);
  static const Color _lightOnPrimary = Color(0xFFFFFFFF);
  static const Color _lightOutline = Color(0xFF8A7268);
  static const Color _darkPrimary = Color(0xFFFB923C);
  static const Color _darkOnPrimary = Color(0xFF2B1100);
  static const Color _darkOutline = Color(0xFFA08C82);

  static ThemeData light() {
    final ColorScheme colorScheme =
        ColorScheme.fromSeed(
          seedColor: seedColor,
          brightness: Brightness.light,
        ).copyWith(
          primary: _lightPrimary,
          onPrimary: _lightOnPrimary,
          outline: _lightOutline,
        );
    return _buildTheme(colorScheme: colorScheme, tokens: ErwinTokens.light);
  }

  static ThemeData dark() {
    final ColorScheme colorScheme =
        ColorScheme.fromSeed(
          seedColor: seedColor,
          brightness: Brightness.dark,
        ).copyWith(
          primary: _darkPrimary,
          onPrimary: _darkOnPrimary,
          outline: _darkOutline,
        );
    return _buildTheme(colorScheme: colorScheme, tokens: ErwinTokens.dark);
  }

  static ThemeData _buildTheme({
    required ColorScheme colorScheme,
    required ErwinTokens tokens,
  }) {
    final RoundedRectangleBorder buttonShape = RoundedRectangleBorder(
      borderRadius: BorderRadius.circular(tokens.panelRadius),
    );
    final Size minButtonSize = Size(tokens.minTapTarget, tokens.minTapTarget);

    return ThemeData(
      useMaterial3: true,
      colorScheme: colorScheme,
      visualDensity: VisualDensity.standard,
      materialTapTargetSize: MaterialTapTargetSize.padded,
      extensions: <ThemeExtension<dynamic>>[tokens],
      cardTheme: CardThemeData(
        elevation: 0,
        margin: EdgeInsets.zero,
        color: colorScheme.surfaceContainerLow,
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(tokens.cardRadius),
          side: BorderSide(
            color: colorScheme.outline,
            width: tokens.panelBorderWidth,
          ),
        ),
      ),
      filledButtonTheme: FilledButtonThemeData(
        style: FilledButton.styleFrom(
          minimumSize: minButtonSize,
          visualDensity: VisualDensity.standard,
          tapTargetSize: MaterialTapTargetSize.padded,
          shape: buttonShape,
          padding: EdgeInsets.symmetric(
            horizontal: tokens.spacingMd,
            vertical: tokens.spacingSm,
          ),
        ),
      ),
      outlinedButtonTheme: OutlinedButtonThemeData(
        style: OutlinedButton.styleFrom(
          minimumSize: minButtonSize,
          visualDensity: VisualDensity.standard,
          tapTargetSize: MaterialTapTargetSize.padded,
          shape: buttonShape,
          side: BorderSide(
            color: colorScheme.outline,
            width: tokens.panelBorderWidth,
          ),
          padding: EdgeInsets.symmetric(
            horizontal: tokens.spacingMd,
            vertical: tokens.spacingSm,
          ),
        ),
      ),
      textButtonTheme: TextButtonThemeData(
        style: TextButton.styleFrom(
          minimumSize: minButtonSize,
          visualDensity: VisualDensity.standard,
          tapTargetSize: MaterialTapTargetSize.padded,
          shape: buttonShape,
          padding: EdgeInsets.symmetric(
            horizontal: tokens.spacingMd,
            vertical: tokens.spacingSm,
          ),
        ),
      ),
      navigationBarTheme: NavigationBarThemeData(
        elevation: 0,
        height: 68,
        backgroundColor: colorScheme.surfaceContainerLow,
        indicatorColor: colorScheme.primaryContainer,
        labelBehavior: NavigationDestinationLabelBehavior.alwaysShow,
        iconTheme: WidgetStateProperty.resolveWith<IconThemeData>((
          Set<WidgetState> states,
        ) {
          final bool selected = states.contains(WidgetState.selected);
          return IconThemeData(
            color: selected
                ? colorScheme.onPrimaryContainer
                : colorScheme.onSurfaceVariant,
          );
        }),
      ),
      floatingActionButtonTheme: FloatingActionButtonThemeData(
        elevation: 0,
        focusElevation: 0,
        hoverElevation: 1,
        highlightElevation: 0,
        backgroundColor: colorScheme.primary,
        foregroundColor: colorScheme.onPrimary,
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(tokens.panelRadius),
        ),
      ),
    );
  }
}
