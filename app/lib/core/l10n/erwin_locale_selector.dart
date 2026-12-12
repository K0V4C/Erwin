import 'package:erwin/core/l10n/erwin_locale_option.dart';
import 'package:erwin/core/theme/app_theme.dart';
import 'package:erwin/l10n/app_localizations.dart';
import 'package:material_ui/material_ui.dart';

/// Reusable Material 3 selector for Erwin's shipped Phase A locales plus
/// `System default`.
class ErwinLocaleSelector extends StatelessWidget {
  const ErwinLocaleSelector({
    super.key,
    required this.selectedOption,
    required this.onSelected,
    this.resolvedSystemLocale,
  });

  static const Key systemDefaultOptionKey = ValueKey<String>(
    'erwin_locale_option_system',
  );

  static Key optionKey(ErwinLocaleOption option) =>
      ValueKey<String>('erwin_locale_option_${option.tag}');

  /// Currently selected explicit locale, or `null` when following system.
  final ErwinLocaleOption? selectedOption;

  /// Invoked when the user selects a locale option (`null` = system default).
  final ValueChanged<ErwinLocaleOption?> onSelected;

  /// Optional resolved UI locale when following system, used to show the
  /// resolved language label next to "System default".
  final Locale? resolvedSystemLocale;

  @override
  Widget build(BuildContext context) {
    final AppLocalizations l10n = ErwinL10n.of(context);
    final ErwinTokens tokens = ErwinTokens.of(context);

    final String systemLabel = resolvedSystemLocale != null
        ? l10n.languageSystemDefaultResolved(
            ErwinLocaleOption.fromUiLocale(resolvedSystemLocale!).nativeLabel,
          )
        : l10n.languageSystemDefault;

    return Column(
      mainAxisSize: MainAxisSize.min,
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: <Widget>[
        _LocaleOptionTile(
          key: systemDefaultOptionKey,
          label: systemLabel,
          selected: selectedOption == null,
          onTap: () => onSelected(null),
        ),
        for (final ErwinLocaleOption option
            in ErwinLocaleOption.values) ...<Widget>[
          SizedBox(height: tokens.spacingXs),
          _LocaleOptionTile(
            key: optionKey(option),
            label: option.nativeLabel,
            selected: selectedOption == option,
            onTap: () => onSelected(option),
          ),
        ],
      ],
    );
  }
}

class _LocaleOptionTile extends StatelessWidget {
  const _LocaleOptionTile({
    super.key,
    required this.label,
    required this.selected,
    required this.onTap,
  });

  final String label;
  final bool selected;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final ColorScheme colors = Theme.of(context).colorScheme;
    final TextTheme text = Theme.of(context).textTheme;
    final ErwinTokens tokens = ErwinTokens.of(context);
    final BorderRadius radius = BorderRadius.circular(
      tokens.spacingSm + tokens.spacingXs,
    );
    final Color background = selected
        ? colors.primaryContainer
        : colors.surfaceContainerLow;
    final Color foreground = selected
        ? colors.onPrimaryContainer
        : colors.onSurface;
    final Color borderColor = selected ? colors.primary : colors.outlineVariant;

    return Semantics(
      selected: selected,
      button: true,
      child: Material(
        color: background,
        shape: RoundedRectangleBorder(
          borderRadius: radius,
          side: BorderSide(color: borderColor, width: tokens.panelBorderWidth),
        ),
        clipBehavior: Clip.antiAlias,
        child: InkWell(
          onTap: onTap,
          borderRadius: radius,
          child: ConstrainedBox(
            constraints: BoxConstraints(
              minWidth: tokens.minTapTarget,
              minHeight: tokens.minTapTarget,
            ),
            child: Padding(
              padding: EdgeInsets.symmetric(
                horizontal: tokens.spacingMd,
                vertical: tokens.spacingSm,
              ),
              child: Row(
                children: <Widget>[
                  Icon(
                    selected
                        ? Icons.radio_button_checked
                        : Icons.radio_button_unchecked,
                    color: selected ? colors.primary : colors.onSurfaceVariant,
                  ),
                  SizedBox(width: tokens.spacingSm + tokens.spacingXs),
                  Expanded(
                    child: Text(
                      label,
                      style: text.bodyLarge?.copyWith(
                        color: foreground,
                        fontWeight: selected
                            ? FontWeight.w600
                            : FontWeight.w400,
                      ),
                    ),
                  ),
                  if (selected) Icon(Icons.check, color: colors.primary),
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }
}
