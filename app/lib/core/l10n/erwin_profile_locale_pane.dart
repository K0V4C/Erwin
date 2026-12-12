import 'dart:async' show unawaited;

import 'package:erwin/core/domain/currency.dart';
import 'package:erwin/core/domain/money.dart';
import 'package:erwin/core/l10n/erwin_locale_option.dart';
import 'package:erwin/core/l10n/erwin_locale_selector.dart';
import 'package:erwin/core/l10n/erwin_localization_scope.dart';
import 'package:erwin/core/l10n/format_service.dart';
import 'package:erwin/core/l10n/locale_controller.dart';
import 'package:erwin/core/navigation/erwin_master_detail_pane.dart';
import 'package:erwin/core/theme/app_theme.dart';
import 'package:erwin/core/widgets/widgets.dart';
import 'package:erwin/l10n/app_localizations.dart';
import 'package:material_ui/material_ui.dart';

/// Minimal Profile workspace pane providing interactive runtime locale
/// switching alongside a live [FormatService] preview.
class ErwinProfileLocalePane extends StatelessWidget {
  const ErwinProfileLocalePane({super.key});

  static const Money sampleRsdAmount = Money(
    minorUnits: 123456,
    currency: CurrencyCode.rsd,
  );
  static const Money sampleEurAmount = Money(
    minorUnits: 123456,
    currency: CurrencyCode.eur,
  );
  static const double sampleMonthlyDelta = 0.042;
  static final DateTime sampleDateTime = DateTime(2026, 12, 5, 14, 30);

  @override
  Widget build(BuildContext context) {
    final LocaleController controller = ErwinLocalizationScope.controllerOf(
      context,
    );
    final FormatService formatService = controller.formatService;
    final ErwinTokens tokens = ErwinTokens.of(context);

    final Widget selectorCard = _LanguageSelectorCard(controller: controller);
    final Widget previewCard = _FormattingPreviewCard(
      formatService: formatService,
    );

    return LayoutBuilder(
      builder: (BuildContext context, BoxConstraints constraints) {
        final bool isTwoPane = constraints.maxWidth >= kErwinTwoPaneMinWidth;
        if (isTwoPane) {
          return ErwinMasterDetailPane(
            master: SingleChildScrollView(child: selectorCard),
            detail: SingleChildScrollView(child: previewCard),
          );
        }

        return ErwinMasterDetailPane(
          master: SingleChildScrollView(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: <Widget>[
                selectorCard,
                SizedBox(height: tokens.spacingMd),
                previewCard,
              ],
            ),
          ),
          detail: previewCard,
        );
      },
    );
  }
}

class _LanguageSelectorCard extends StatelessWidget {
  const _LanguageSelectorCard({required this.controller});

  final LocaleController controller;

  @override
  Widget build(BuildContext context) {
    final AppLocalizations l10n = ErwinL10n.of(context);
    final ColorScheme colors = Theme.of(context).colorScheme;
    final TextTheme text = Theme.of(context).textTheme;
    final ErwinTokens tokens = ErwinTokens.of(context);

    return ErwinPanelCard(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        mainAxisSize: MainAxisSize.min,
        children: <Widget>[
          ErwinSectionHeader(title: l10n.languageSectionTitle),
          SizedBox(height: tokens.spacingXs),
          Text(
            l10n.languageSectionSubtitle,
            style: text.bodyMedium?.copyWith(color: colors.onSurfaceVariant),
          ),
          SizedBox(height: tokens.spacingMd),
          ErwinLocaleSelector(
            selectedOption: controller.preferredOption,
            resolvedSystemLocale: controller.resolvedSystemLocale.uiLocale,
            onSelected: (ErwinLocaleOption? option) {
              unawaited(controller.setLocaleOption(option));
            },
          ),
          if (controller.lastPersistenceError != null) ...<Widget>[
            SizedBox(height: tokens.spacingMd),
            Semantics(
              liveRegion: true,
              child: Container(
                padding: EdgeInsets.all(tokens.spacingSm + tokens.spacingXs),
                decoration: BoxDecoration(
                  color: colors.errorContainer,
                  borderRadius: BorderRadius.circular(tokens.spacingSm),
                ),
                child: Row(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: <Widget>[
                    Icon(
                      Icons.warning_amber_rounded,
                      color: colors.onErrorContainer,
                    ),
                    SizedBox(width: tokens.spacingSm),
                    Expanded(
                      child: Text(
                        l10n.languageSaveError,
                        style: text.bodySmall?.copyWith(
                          color: colors.onErrorContainer,
                        ),
                      ),
                    ),
                  ],
                ),
              ),
            ),
          ],
        ],
      ),
    );
  }
}

class _FormattingPreviewCard extends StatelessWidget {
  const _FormattingPreviewCard({required this.formatService});

  final FormatService formatService;

  @override
  Widget build(BuildContext context) {
    final AppLocalizations l10n = ErwinL10n.of(context);
    final ColorScheme colors = Theme.of(context).colorScheme;
    final TextTheme text = Theme.of(context).textTheme;
    final ErwinTokens tokens = ErwinTokens.of(context);
    final bool always24h = MediaQuery.alwaysUse24HourFormatOf(context);

    final String rsdSample = formatService.formatMoney(
      ErwinProfileLocalePane.sampleRsdAmount,
    );
    final String eurSample = formatService.formatMoney(
      ErwinProfileLocalePane.sampleEurAmount,
    );
    final String percentSample = formatService.formatPercentage(
      ErwinProfileLocalePane.sampleMonthlyDelta,
      includeSign: true,
    );
    final String dateTimeSample = formatService.formatDateTime(
      ErwinProfileLocalePane.sampleDateTime,
      alwaysUse24HourFormat: always24h,
    );

    return ErwinPanelCard(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        mainAxisSize: MainAxisSize.min,
        children: <Widget>[
          ErwinSectionHeader(title: l10n.formattingPreviewTitle),
          SizedBox(height: tokens.spacingXs),
          Text(
            l10n.formattingPreviewSubtitle,
            style: text.bodyMedium?.copyWith(color: colors.onSurfaceVariant),
          ),
          SizedBox(height: tokens.spacingMd),
          _PreviewRow(label: l10n.formattingPreviewRsdLabel, value: rsdSample),
          Divider(
            height: tokens.spacingMd,
            thickness: tokens.panelBorderWidth,
            color: colors.outlineVariant,
          ),
          _PreviewRow(label: l10n.formattingPreviewEurLabel, value: eurSample),
          Divider(
            height: tokens.spacingMd,
            thickness: tokens.panelBorderWidth,
            color: colors.outlineVariant,
          ),
          _PreviewRow(
            label: l10n.formattingPreviewPercentLabel,
            value: percentSample,
            valueColor: tokens.positive,
          ),
          Divider(
            height: tokens.spacingMd,
            thickness: tokens.panelBorderWidth,
            color: colors.outlineVariant,
          ),
          _PreviewRow(
            label: l10n.formattingPreviewDateLabel,
            value: dateTimeSample,
          ),
        ],
      ),
    );
  }
}

class _PreviewRow extends StatelessWidget {
  const _PreviewRow({
    required this.label,
    required this.value,
    this.valueColor,
  });

  final String label;
  final String value;
  final Color? valueColor;

  @override
  Widget build(BuildContext context) {
    final ColorScheme colors = Theme.of(context).colorScheme;
    final TextTheme text = Theme.of(context).textTheme;
    final ErwinTokens tokens = ErwinTokens.of(context);
    final TextStyle? valueStyle = text.titleSmall?.copyWith(
      color: valueColor ?? colors.onSurface,
      fontFeatures: const <FontFeature>[FontFeature.tabularFigures()],
    );

    return Wrap(
      alignment: WrapAlignment.spaceBetween,
      crossAxisAlignment: WrapCrossAlignment.center,
      spacing: tokens.spacingSm,
      runSpacing: tokens.spacingXs,
      children: <Widget>[
        Text(
          label,
          style: text.bodyMedium?.copyWith(color: colors.onSurfaceVariant),
        ),
        Text(value, style: valueStyle),
      ],
    );
  }
}
