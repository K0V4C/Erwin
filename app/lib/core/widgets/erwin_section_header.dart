import 'package:erwin/core/theme/app_theme.dart';
import 'package:material_ui/material_ui.dart';

/// Section header with a themed title and optional trailing action control.
///
/// Wraps the trailing action onto a second line when horizontal space is tight
/// (e.g., narrow mobile viewports or large accessibility text scales).
/// Callers supplying a custom [trailing] interactive control should ensure it
/// meets the 48x48dp minimum tap target.
class ErwinSectionHeader extends StatelessWidget {
  const ErwinSectionHeader({
    super.key,
    required this.title,
    this.actionLabel,
    this.onActionPressed,
    this.trailing,
  });

  final String title;
  final String? actionLabel;
  final VoidCallback? onActionPressed;
  final Widget? trailing;

  @override
  Widget build(BuildContext context) {
    final TextTheme text = Theme.of(context).textTheme;
    final ErwinTokens tokens = ErwinTokens.of(context);

    Widget? resolvedTrailing = trailing;
    if (resolvedTrailing == null &&
        actionLabel != null &&
        onActionPressed != null) {
      resolvedTrailing = TextButton(
        onPressed: onActionPressed,
        child: Text(actionLabel!, maxLines: 2, overflow: TextOverflow.ellipsis),
      );
    }

    return SizedBox(
      width: double.infinity,
      child: Wrap(
        alignment: WrapAlignment.spaceBetween,
        crossAxisAlignment: WrapCrossAlignment.center,
        spacing: tokens.spacingSm,
        runSpacing: tokens.spacingXs,
        children: <Widget>[
          Text(
            title,
            style: text.titleMedium,
            maxLines: 2,
            overflow: TextOverflow.ellipsis,
          ),
          if (resolvedTrailing != null)
            ConstrainedBox(
              constraints: BoxConstraints(
                minWidth: tokens.minTapTarget,
                minHeight: tokens.minTapTarget,
              ),
              child: resolvedTrailing,
            ),
        ],
      ),
    );
  }
}
