import 'package:erwin/core/theme/app_theme.dart';
import 'package:material_ui/material_ui.dart';

/// Semantic pastel tone options backed by [ErwinTokens].
enum ErwinPastelTone { teal, purple, yellow }

/// Pastel summary card rendering a label, primary value, optional subtitle,
/// optional leading icon, and optional tap interaction.
class ErwinPastelCard extends StatelessWidget {
  const ErwinPastelCard({
    super.key,
    required this.tone,
    required this.title,
    required this.value,
    this.subtitle,
    this.icon,
    this.onTap,
  });

  final ErwinPastelTone tone;
  final String title;
  final String value;
  final String? subtitle;
  final IconData? icon;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    final TextTheme text = Theme.of(context).textTheme;
    final ErwinTokens tokens = ErwinTokens.of(context);
    final (Color background, Color foreground) = switch (tone) {
      ErwinPastelTone.teal => (tokens.pastelTeal, tokens.onPastelTeal),
      ErwinPastelTone.purple => (tokens.pastelPurple, tokens.onPastelPurple),
      ErwinPastelTone.yellow => (tokens.pastelYellow, tokens.onPastelYellow),
    };
    final BorderRadius radius = BorderRadius.circular(tokens.cardRadius);

    Widget body = Padding(
      padding: EdgeInsets.all(tokens.spacingMd),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        mainAxisSize: MainAxisSize.min,
        children: <Widget>[
          Row(
            children: <Widget>[
              if (icon != null) ...<Widget>[
                Icon(icon, color: foreground),
                SizedBox(width: tokens.spacingSm),
              ],
              Expanded(
                child: Text(
                  title,
                  style: text.labelLarge?.copyWith(color: foreground),
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                ),
              ),
            ],
          ),
          SizedBox(height: tokens.spacingSm),
          Text(
            value,
            style: text.headlineSmall?.copyWith(color: foreground),
            maxLines: 1,
            overflow: TextOverflow.ellipsis,
          ),
          if (subtitle != null) ...<Widget>[
            SizedBox(height: tokens.spacingXs),
            Text(
              subtitle!,
              style: text.bodySmall?.copyWith(color: foreground),
              maxLines: 2,
              overflow: TextOverflow.ellipsis,
            ),
          ],
        ],
      ),
    );

    if (onTap != null) {
      body = InkWell(
        onTap: onTap,
        borderRadius: radius,
        child: ConstrainedBox(
          constraints: BoxConstraints(
            minWidth: tokens.minTapTarget,
            minHeight: tokens.minTapTarget,
          ),
          child: body,
        ),
      );
    }

    return Material(
      color: background,
      borderRadius: radius,
      clipBehavior: Clip.antiAlias,
      child: body,
    );
  }
}
