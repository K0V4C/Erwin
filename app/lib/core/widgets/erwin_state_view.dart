import 'package:erwin/core/theme/app_theme.dart';
import 'package:material_ui/material_ui.dart';

enum _ErwinStateKind { loading, empty, error }

/// Reusable state view for explicit loading, empty, and error UI states.
class ErwinStateView extends StatelessWidget {
  const ErwinStateView.loading({
    super.key,
    this.title = 'Loading',
    this.message,
    this.progress,
  }) : _kind = _ErwinStateKind.loading,
       icon = null,
       actionLabel = null,
       onAction = null;

  const ErwinStateView.empty({
    super.key,
    required this.title,
    this.message,
    this.icon = Icons.inbox_outlined,
    this.actionLabel,
    this.onAction,
  }) : _kind = _ErwinStateKind.empty,
       progress = null;

  const ErwinStateView.error({
    super.key,
    required this.title,
    this.message,
    this.icon = Icons.error_outline,
    this.actionLabel = 'Retry',
    this.onAction,
  }) : _kind = _ErwinStateKind.error,
       progress = null;

  final _ErwinStateKind _kind;
  final String title;
  final String? message;
  final IconData? icon;
  final String? actionLabel;
  final VoidCallback? onAction;
  final double? progress;

  @override
  Widget build(BuildContext context) {
    final ColorScheme colors = Theme.of(context).colorScheme;
    final TextTheme text = Theme.of(context).textTheme;
    final ErwinTokens tokens = ErwinTokens.of(context);

    final Widget indicator = switch (_kind) {
      _ErwinStateKind.loading => SizedBox(
        width: tokens.spacingLg,
        height: tokens.spacingLg,
        child: CircularProgressIndicator(value: progress, strokeWidth: 3),
      ),
      _ErwinStateKind.empty => Icon(
        icon ?? Icons.inbox_outlined,
        size: tokens.spacingLg + tokens.spacingSm,
        color: colors.onSurfaceVariant,
      ),
      _ErwinStateKind.error => Icon(
        icon ?? Icons.error_outline,
        size: tokens.spacingLg + tokens.spacingSm,
        color: colors.error,
      ),
    };

    return Center(
      child: Padding(
        padding: EdgeInsets.all(tokens.spacingLg),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: <Widget>[
            indicator,
            SizedBox(height: tokens.spacingMd),
            Text(title, style: text.titleMedium, textAlign: TextAlign.center),
            if (message != null) ...<Widget>[
              SizedBox(height: tokens.spacingXs),
              Text(
                message!,
                style: text.bodyMedium?.copyWith(
                  color: colors.onSurfaceVariant,
                ),
                textAlign: TextAlign.center,
              ),
            ],
            if (actionLabel != null && onAction != null) ...<Widget>[
              SizedBox(height: tokens.spacingMd),
              if (_kind == _ErwinStateKind.error)
                FilledButton(onPressed: onAction, child: Text(actionLabel!))
              else
                OutlinedButton(onPressed: onAction, child: Text(actionLabel!)),
            ],
          ],
        ),
      ),
    );
  }
}
