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
        child: CircularProgressIndicator(
          value: progress,
          strokeWidth: 3,
          semanticsLabel: title,
        ),
      ),
      _ErwinStateKind.empty => ExcludeSemantics(
        child: Icon(
          icon ?? Icons.inbox_outlined,
          size: tokens.spacingLg + tokens.spacingSm,
          color: colors.onSurfaceVariant,
        ),
      ),
      _ErwinStateKind.error => ExcludeSemantics(
        child: Icon(
          icon ?? Icons.error_outline,
          size: tokens.spacingLg + tokens.spacingSm,
          color: colors.error,
        ),
      ),
    };

    final bool showErrorAction =
        _kind == _ErwinStateKind.error && actionLabel != null;
    final bool showEmptyAction =
        _kind == _ErwinStateKind.empty &&
        actionLabel != null &&
        onAction != null;

    return LayoutBuilder(
      builder: (BuildContext context, BoxConstraints constraints) {
        return SingleChildScrollView(
          child: ConstrainedBox(
            constraints: BoxConstraints(
              minWidth: constraints.hasBoundedWidth ? constraints.maxWidth : 0,
              minHeight: constraints.hasBoundedHeight
                  ? constraints.maxHeight
                  : 0,
            ),
            child: Center(
              child: Padding(
                padding: EdgeInsets.all(tokens.spacingLg),
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  children: <Widget>[
                    indicator,
                    SizedBox(height: tokens.spacingMd),
                    Semantics(
                      container: true,
                      liveRegion: true,
                      label: message != null ? '$title. $message' : title,
                      child: ExcludeSemantics(
                        child: Column(
                          mainAxisSize: MainAxisSize.min,
                          children: <Widget>[
                            Text(
                              title,
                              style: text.titleMedium,
                              textAlign: TextAlign.center,
                            ),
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
                          ],
                        ),
                      ),
                    ),
                    if (showErrorAction) ...<Widget>[
                      SizedBox(height: tokens.spacingMd),
                      FilledButton(
                        onPressed: onAction,
                        child: Text(actionLabel!),
                      ),
                    ] else if (showEmptyAction) ...<Widget>[
                      SizedBox(height: tokens.spacingMd),
                      OutlinedButton(
                        onPressed: onAction,
                        child: Text(actionLabel!),
                      ),
                    ],
                  ],
                ),
              ),
            ),
          ),
        );
      },
    );
  }
}
