import 'package:erwin/core/l10n/l10n.dart';
import 'package:erwin/core/navigation/navigation.dart';
import 'package:erwin/core/theme/app_theme.dart';
import 'package:erwin/core/widgets/widgets.dart';
import 'package:material_ui/material_ui.dart';

/// Visual catalogue of Erwin's Material 3 tokens and baseline UI components.
///
/// Used by golden screenshot tests (`app/test/golden/`) and UI reviewers to
/// verify light/dark visual consistency across features.
class ComponentCatalogScreen extends StatelessWidget {
  const ComponentCatalogScreen({super.key});

  @override
  Widget build(BuildContext context) {
    final ThemeData theme = Theme.of(context);
    final ColorScheme colors = theme.colorScheme;
    final TextTheme text = theme.textTheme;
    final ErwinTokens tokens = ErwinTokens.of(context);

    return Scaffold(
      appBar: AppBar(title: const Text('Erwin Component Catalog')),
      body: ListView(
        padding: EdgeInsets.all(tokens.spacingMd),
        children: <Widget>[
          const ErwinSectionHeader(title: 'Color Tokens'),
          SizedBox(height: tokens.spacingSm),
          Wrap(
            spacing: tokens.spacingSm,
            runSpacing: tokens.spacingSm,
            children: <Widget>[
              _ColorSwatchChip(
                label: 'Primary',
                background: colors.primary,
                foreground: colors.onPrimary,
              ),
              _ColorSwatchChip(
                label: 'Secondary',
                background: colors.secondary,
                foreground: colors.onSecondary,
              ),
              _ColorSwatchChip(
                label: 'Tertiary',
                background: colors.tertiary,
                foreground: colors.onTertiary,
              ),
              _ColorSwatchChip(
                label: 'Surface',
                background: colors.surfaceContainerHighest,
                foreground: colors.onSurface,
              ),
              _ColorSwatchChip(
                label: 'Error',
                background: colors.error,
                foreground: colors.onError,
              ),
            ],
          ),
          SizedBox(height: tokens.spacingMd),
          Text('Pastel & Financial Delta Tokens', style: text.titleSmall),
          SizedBox(height: tokens.spacingSm),
          Wrap(
            spacing: tokens.spacingSm,
            runSpacing: tokens.spacingSm,
            children: <Widget>[
              _ColorSwatchChip(
                label: 'Pastel Teal',
                background: tokens.pastelTeal,
                foreground: tokens.onPastelTeal,
              ),
              _ColorSwatchChip(
                label: 'Pastel Purple',
                background: tokens.pastelPurple,
                foreground: tokens.onPastelPurple,
              ),
              _ColorSwatchChip(
                label: 'Pastel Yellow',
                background: tokens.pastelYellow,
                foreground: tokens.onPastelYellow,
              ),
              _ColorSwatchChip(
                label: '+4.2% Positive',
                background: tokens.positiveSurface,
                foreground: tokens.onPositiveSurface,
              ),
              _ColorSwatchChip(
                label: '-1.8% Negative',
                background: tokens.negativeSurface,
                foreground: tokens.onNegativeSurface,
              ),
              _ColorSwatchChip(
                label: '0.0% Neutral',
                background: tokens.neutral,
                foreground: tokens.onNeutral,
              ),
            ],
          ),
          SizedBox(height: tokens.spacingLg),
          const ErwinSectionHeader(title: 'Typography'),
          SizedBox(height: tokens.spacingSm),
          Text('Headline Small', style: text.headlineSmall),
          SizedBox(height: tokens.spacingXs),
          Text('Title Medium', style: text.titleMedium),
          SizedBox(height: tokens.spacingXs),
          Text('Body Medium — Primary readable copy.', style: text.bodyMedium),
          SizedBox(height: tokens.spacingXs),
          Text(
            'Label Small — Supporting metadata',
            style: text.labelSmall?.copyWith(color: colors.onSurfaceVariant),
          ),
          SizedBox(height: tokens.spacingLg),
          ErwinSectionHeader(
            title: 'Actions & Panel Cards',
            actionLabel: 'See all',
            onActionPressed: () {},
          ),
          SizedBox(height: tokens.spacingSm),
          Wrap(
            spacing: tokens.spacingSm,
            runSpacing: tokens.spacingSm,
            children: <Widget>[
              FilledButton(onPressed: () {}, child: const Text('Primary')),
              OutlinedButton(onPressed: () {}, child: const Text('Secondary')),
              TextButton(onPressed: () {}, child: const Text('Tertiary')),
            ],
          ),
          SizedBox(height: tokens.spacingMd),
          ErwinPanelCard(
            onTap: () {},
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: <Widget>[
                Text('Rounded Outlined Panel', style: text.titleSmall),
                SizedBox(height: tokens.spacingXs),
                Text(
                  'Uses ErwinTokens panel radius, border width, and 48dp minimum tap target.',
                  style: text.bodyMedium?.copyWith(
                    color: colors.onSurfaceVariant,
                  ),
                ),
              ],
            ),
          ),
          SizedBox(height: tokens.spacingLg),
          const ErwinSectionHeader(title: 'Pastel Summary Cards'),
          SizedBox(height: tokens.spacingSm),
          _PastelCardsGrid(spacing: tokens.spacingSm),
          SizedBox(height: tokens.spacingLg),
          const ErwinSectionHeader(title: 'State Views'),
          SizedBox(height: tokens.spacingSm),
          ErwinPanelCard(
            padding: EdgeInsets.zero,
            child: ErwinStateView.empty(
              title: 'No holdings yet',
              message: 'Add your first position to start tracking performance.',
              actionLabel: 'Add holding',
              onAction: () {},
            ),
          ),
          SizedBox(height: tokens.spacingSm),
          ErwinPanelCard(
            padding: EdgeInsets.zero,
            child: ErwinStateView.error(
              title: 'Unable to sync quotes',
              message: 'Check your connection and try again.',
              onAction: () {},
            ),
          ),
          SizedBox(height: tokens.spacingSm),
          const ErwinPanelCard(
            padding: EdgeInsets.zero,
            child: ErwinStateView.loading(
              title: 'Refreshing portfolio',
              message: 'Fetching latest market prices…',
              progress: 0.65,
            ),
          ),
          SizedBox(height: tokens.spacingLg),
          const ErwinSectionHeader(title: 'Master / Detail Layout'),
          SizedBox(height: tokens.spacingSm),
          const ErwinMasterDetailPane(
            master: ErwinPanelCard(
              padding: EdgeInsets.zero,
              child: ErwinStateView.empty(
                title: 'Master pane',
                message: 'Primary list or summary workspace content.',
              ),
            ),
            emptyDetail: ErwinPanelCard(
              padding: EdgeInsets.zero,
              child: ErwinStateView.empty(
                title: 'Detail inspector',
                message: 'Displays side by side on wide canvases.',
              ),
            ),
          ),
          SizedBox(height: tokens.spacingLg),
          const ErwinSectionHeader(title: 'Localization'),
          SizedBox(height: tokens.spacingSm),
          ErwinPanelCard(
            child: ErwinLocaleSelector(
              selectedOption: ErwinLocaleOption.en,
              resolvedSystemLocale: ErwinLocaleOption.en.uiLocale,
              onSelected: (_) {},
            ),
          ),
        ],
      ),
    );
  }
}

class _PastelCardsGrid extends StatelessWidget {
  const _PastelCardsGrid({required this.spacing});

  final double spacing;

  @override
  Widget build(BuildContext context) {
    final List<Widget> cards = <Widget>[
      ErwinPastelCard(
        tone: ErwinPastelTone.teal,
        icon: Icons.account_balance_wallet_outlined,
        title: 'Cash Reserve',
        value: r'$12,450',
        subtitle: '+2.4% this month',
        onTap: () {},
      ),
      ErwinPastelCard(
        tone: ErwinPastelTone.purple,
        icon: Icons.show_chart,
        title: 'Equities',
        value: r'$48,920',
        subtitle: '14 active holdings',
        onTap: () {},
      ),
      ErwinPastelCard(
        tone: ErwinPastelTone.yellow,
        icon: Icons.savings_outlined,
        title: 'Dividends',
        value: r'$1,280',
        subtitle: 'Annualized yield 2.6%',
        onTap: () {},
      ),
    ];

    return LayoutBuilder(
      builder: (BuildContext context, BoxConstraints constraints) {
        if (constraints.maxWidth >= 600) {
          return Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              Expanded(child: cards[0]),
              SizedBox(width: spacing),
              Expanded(child: cards[1]),
              SizedBox(width: spacing),
              Expanded(child: cards[2]),
            ],
          );
        }
        return Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: <Widget>[
            cards[0],
            SizedBox(height: spacing),
            cards[1],
            SizedBox(height: spacing),
            cards[2],
          ],
        );
      },
    );
  }
}

class _ColorSwatchChip extends StatelessWidget {
  const _ColorSwatchChip({
    required this.label,
    required this.background,
    required this.foreground,
  });

  final String label;
  final Color background;
  final Color foreground;

  @override
  Widget build(BuildContext context) {
    final ErwinTokens tokens = ErwinTokens.of(context);
    return Container(
      padding: EdgeInsets.symmetric(
        horizontal: tokens.spacingMd - tokens.spacingXs,
        vertical: tokens.spacingSm,
      ),
      decoration: BoxDecoration(
        color: background,
        borderRadius: BorderRadius.circular(tokens.spacingSm),
      ),
      child: Text(
        label,
        style: Theme.of(context).textTheme.labelMedium
            ?.copyWith(color: foreground),
      ),
    );
  }
}
