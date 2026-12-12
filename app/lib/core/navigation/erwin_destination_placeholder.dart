import 'package:erwin/core/l10n/erwin_locale_option.dart';
import 'package:erwin/core/navigation/erwin_destination.dart';
import 'package:erwin/core/navigation/erwin_master_detail_pane.dart';
import 'package:erwin/core/widgets/widgets.dart';
import 'package:erwin/l10n/app_localizations.dart';
import 'package:material_ui/material_ui.dart';

/// Default ready-state placeholder for a destination in [ErwinNavigationShell].
///
/// Renders a single-pane empty state on compact canvases and a two-pane
/// master/detail workspace on wide canvases via [ErwinMasterDetailPane].
class ErwinDestinationPlaceholder extends StatelessWidget {
  const ErwinDestinationPlaceholder({
    super.key,
    required this.destination,
    this.onQuickAdd,
  });

  final ErwinDestination destination;
  final VoidCallback? onQuickAdd;

  @override
  Widget build(BuildContext context) {
    final AppLocalizations l10n = ErwinL10n.of(context);
    return ErwinMasterDetailPane(
      master: ErwinPanelCard(
        padding: EdgeInsets.zero,
        child: ErwinStateView.empty(
          icon: destination.icon,
          title: destination.localizedPlaceholderTitle(l10n),
          message: destination.localizedPlaceholderMessage(l10n),
          actionLabel: onQuickAdd != null ? l10n.actionQuickAdd : null,
          onAction: onQuickAdd,
        ),
      ),
      emptyDetail: ErwinPanelCard(
        padding: EdgeInsets.zero,
        child: ErwinStateView.empty(
          icon: destination.selectedIcon,
          title: destination.localizedDetailPlaceholderTitle(l10n),
          message: destination.localizedDetailPlaceholderMessage(l10n),
        ),
      ),
    );
  }
}
