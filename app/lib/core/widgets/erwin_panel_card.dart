import 'package:erwin/core/theme/app_theme.dart';
import 'package:material_ui/material_ui.dart';

/// Rounded outlined panel container aligned with Erwin's surface & border tokens.
class ErwinPanelCard extends StatelessWidget {
  const ErwinPanelCard({
    super.key,
    required this.child,
    this.padding,
    this.onTap,
    this.semanticLabel,
  });

  final Widget child;
  final EdgeInsetsGeometry? padding;
  final VoidCallback? onTap;
  final String? semanticLabel;

  @override
  Widget build(BuildContext context) {
    final ColorScheme colors = Theme.of(context).colorScheme;
    final ErwinTokens tokens = ErwinTokens.of(context);
    final BorderRadius radius = BorderRadius.circular(tokens.panelRadius);
    final EdgeInsetsGeometry effectivePadding =
        padding ?? EdgeInsets.all(tokens.spacingMd);

    Widget content = Padding(padding: effectivePadding, child: child);

    if (onTap != null) {
      content = InkWell(
        onTap: onTap,
        borderRadius: radius,
        child: ConstrainedBox(
          constraints: BoxConstraints(
            minWidth: tokens.minTapTarget,
            minHeight: tokens.minTapTarget,
          ),
          child: content,
        ),
      );
    }

    final Widget surface = Material(
      color: colors.surfaceContainerLow,
      shape: RoundedRectangleBorder(
        borderRadius: radius,
        side: BorderSide(
          color: colors.outlineVariant,
          width: tokens.panelBorderWidth,
        ),
      ),
      clipBehavior: Clip.antiAlias,
      child: content,
    );

    if (semanticLabel != null) {
      return Semantics(
        label: semanticLabel,
        button: onTap != null,
        child: surface,
      );
    }
    return surface;
  }
}
