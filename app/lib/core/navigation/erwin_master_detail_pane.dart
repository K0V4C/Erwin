import 'package:erwin/core/l10n/erwin_locale_option.dart';
import 'package:erwin/core/theme/app_theme.dart';
import 'package:erwin/core/widgets/widgets.dart';
import 'package:erwin/l10n/app_localizations.dart';
import 'package:material_ui/material_ui.dart';

/// Minimum available width (in logical pixels) required to render
/// [ErwinMasterDetailPane] in side-by-side two-pane mode.
const double kErwinTwoPaneMinWidth = 720.0;

/// Reusable adaptive master/detail layout helper for Erwin feature workspaces.
///
/// Displays [master] and [detail] side by side when available width is at least
/// [minTwoPaneWidth], and collapses to a single pane on narrower canvases.
class ErwinMasterDetailPane extends StatelessWidget {
  const ErwinMasterDetailPane({
    super.key,
    required this.master,
    this.detail,
    this.emptyDetail,
    this.showDetailOnCompact = false,
    this.minTwoPaneWidth = kErwinTwoPaneMinWidth,
    this.masterFlex = 5,
    this.detailFlex = 4,
    this.paneSpacing,
  }) : assert(masterFlex > 0, 'masterFlex must be greater than zero.'),
       assert(detailFlex > 0, 'detailFlex must be greater than zero.'),
       assert(
         minTwoPaneWidth > 0,
         'minTwoPaneWidth must be greater than zero.',
       );

  final Widget master;
  final Widget? detail;
  final Widget? emptyDetail;
  final bool showDetailOnCompact;
  final double minTwoPaneWidth;
  final int masterFlex;
  final int detailFlex;
  final double? paneSpacing;

  @override
  Widget build(BuildContext context) {
    final ErwinTokens tokens = ErwinTokens.of(context);
    final double effectiveSpacing = paneSpacing ?? tokens.spacingMd;

    return LayoutBuilder(
      builder: (BuildContext context, BoxConstraints constraints) {
        final bool isTwoPane = constraints.maxWidth >= minTwoPaneWidth;
        if (!isTwoPane) {
          if (showDetailOnCompact && detail != null) {
            return detail!;
          }
          return master;
        }

        final AppLocalizations l10n = ErwinL10n.of(context);
        final Widget effectiveDetail =
            detail ??
            emptyDetail ??
            ErwinPanelCard(
              padding: EdgeInsets.zero,
              child: ErwinStateView.empty(
                title: l10n.masterDetailNothingSelectedTitle,
                message: l10n.masterDetailNothingSelectedMessage,
              ),
            );

        return Row(
          crossAxisAlignment: constraints.hasBoundedHeight
              ? CrossAxisAlignment.stretch
              : CrossAxisAlignment.start,
          children: <Widget>[
            Expanded(flex: masterFlex, child: master),
            SizedBox(width: effectiveSpacing),
            Expanded(
              flex: detailFlex,
              child: PrimaryScrollController.none(child: effectiveDetail),
            ),
          ],
        );
      },
    );
  }
}
