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

    return Scaffold(
      appBar: AppBar(title: const Text('Erwin Component Catalog')),
      body: ListView(
        padding: const EdgeInsets.all(16),
        children: <Widget>[
          Text('Color Tokens', style: text.titleMedium),
          const SizedBox(height: 8),
          Wrap(
            spacing: 8,
            runSpacing: 8,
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
          const SizedBox(height: 24),
          Text('Typography', style: text.titleMedium),
          const SizedBox(height: 8),
          Text('Headline Small', style: text.headlineSmall),
          const SizedBox(height: 4),
          Text('Title Medium', style: text.titleMedium),
          const SizedBox(height: 4),
          Text('Body Medium — Primary readable copy.', style: text.bodyMedium),
          const SizedBox(height: 4),
          Text(
            'Label Small — Supporting metadata',
            style: text.labelSmall?.copyWith(color: colors.onSurfaceVariant),
          ),
          const SizedBox(height: 24),
          Text('Actions & Surfaces', style: text.titleMedium),
          const SizedBox(height: 8),
          Wrap(
            spacing: 12,
            runSpacing: 8,
            children: <Widget>[
              FilledButton(onPressed: () {}, child: const Text('Primary')),
              OutlinedButton(onPressed: () {}, child: const Text('Secondary')),
              TextButton(onPressed: () {}, child: const Text('Tertiary')),
            ],
          ),
          const SizedBox(height: 16),
          Card(
            child: Padding(
              padding: const EdgeInsets.all(16),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: <Widget>[
                  Text('Empty & Status Pattern', style: text.titleSmall),
                  const SizedBox(height: 4),
                  Text(
                    'Every feature screen must explicitly handle loading, empty, and error states.',
                    style: text.bodyMedium?.copyWith(
                      color: colors.onSurfaceVariant,
                    ),
                  ),
                ],
              ),
            ),
          ),
        ],
      ),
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
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
      decoration: BoxDecoration(
        color: background,
        borderRadius: BorderRadius.circular(8),
      ),
      child: Text(
        label,
        style: Theme.of(context).textTheme.labelMedium
            ?.copyWith(color: foreground),
      ),
    );
  }
}
