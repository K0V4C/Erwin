import 'package:erwin/core/theme/app_theme.dart';
import 'package:material_ui/material_ui.dart';

/// Section header with a themed title and optional trailing action control.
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
        child: Text(actionLabel!),
      );
    }

    return Row(
      crossAxisAlignment: CrossAxisAlignment.center,
      children: <Widget>[
        Expanded(
          child: Text(
            title,
            style: text.titleMedium,
            maxLines: 2,
            overflow: TextOverflow.ellipsis,
          ),
        ),
        if (resolvedTrailing != null) ...<Widget>[
          SizedBox(width: tokens.spacingSm),
          ConstrainedBox(
            constraints: BoxConstraints(
              minWidth: tokens.minTapTarget,
              minHeight: tokens.minTapTarget,
            ),
            child: Center(widthFactor: 1, child: resolvedTrailing),
          ),
        ],
      ],
    );
  }
}
