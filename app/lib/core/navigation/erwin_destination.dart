import 'package:erwin/l10n/app_localizations.dart';
import 'package:material_ui/material_ui.dart';

/// Top-level navigation destinations for Erwin's adaptive shell.
///
/// The canonical order is preserved across both the 5-destination mobile
/// bottom bar and the persistent desktop sidebar.
enum ErwinDestination {
  home(icon: Icons.home_outlined, selectedIcon: Icons.home),
  savings(icon: Icons.savings_outlined, selectedIcon: Icons.savings),
  budgets(icon: Icons.pie_chart_outline, selectedIcon: Icons.pie_chart),
  investments(icon: Icons.analytics_outlined, selectedIcon: Icons.analytics),
  profile(icon: Icons.person_outline, selectedIcon: Icons.person);

  const ErwinDestination({required this.icon, required this.selectedIcon});

  final IconData icon;
  final IconData selectedIcon;

  String localizedLabel(AppLocalizations l10n) => switch (this) {
    ErwinDestination.home => l10n.navHome,
    ErwinDestination.savings => l10n.navSavings,
    ErwinDestination.budgets => l10n.navBudgets,
    ErwinDestination.investments => l10n.navInvestments,
    ErwinDestination.profile => l10n.navProfile,
  };

  String localizedPlaceholderTitle(AppLocalizations l10n) => switch (this) {
    ErwinDestination.home => l10n.homePlaceholderTitle,
    ErwinDestination.savings => l10n.savingsPlaceholderTitle,
    ErwinDestination.budgets => l10n.budgetsPlaceholderTitle,
    ErwinDestination.investments => l10n.investmentsPlaceholderTitle,
    ErwinDestination.profile => l10n.profilePlaceholderTitle,
  };

  String localizedPlaceholderMessage(AppLocalizations l10n) => switch (this) {
    ErwinDestination.home => l10n.homePlaceholderMessage,
    ErwinDestination.savings => l10n.savingsPlaceholderMessage,
    ErwinDestination.budgets => l10n.budgetsPlaceholderMessage,
    ErwinDestination.investments => l10n.investmentsPlaceholderMessage,
    ErwinDestination.profile => l10n.profilePlaceholderMessage,
  };

  String localizedDetailPlaceholderTitle(AppLocalizations l10n) =>
      switch (this) {
        ErwinDestination.home => l10n.homeDetailPlaceholderTitle,
        ErwinDestination.savings => l10n.savingsDetailPlaceholderTitle,
        ErwinDestination.budgets => l10n.budgetsDetailPlaceholderTitle,
        ErwinDestination.investments => l10n.investmentsDetailPlaceholderTitle,
        ErwinDestination.profile => l10n.profileDetailPlaceholderTitle,
      };

  String localizedDetailPlaceholderMessage(AppLocalizations l10n) =>
      switch (this) {
        ErwinDestination.home => l10n.homeDetailPlaceholderMessage,
        ErwinDestination.savings => l10n.savingsDetailPlaceholderMessage,
        ErwinDestination.budgets => l10n.budgetsDetailPlaceholderMessage,
        ErwinDestination.investments =>
          l10n.investmentsDetailPlaceholderMessage,
        ErwinDestination.profile => l10n.profileDetailPlaceholderMessage,
      };
}
