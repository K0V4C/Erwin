import 'package:material_ui/material_ui.dart';

/// Top-level navigation destinations for Erwin's adaptive shell.
///
/// The canonical order is preserved across both the 5-destination mobile
/// bottom bar and the persistent desktop sidebar.
enum ErwinDestination {
  home(
    label: 'Home',
    icon: Icons.home_outlined,
    selectedIcon: Icons.home,
    placeholderTitle: 'Your financial overview',
    placeholderMessage: 'Accounts, cash flow, and recent activity will appear here once you add your first entry.',
    detailPlaceholderTitle: 'Activity details',
    detailPlaceholderMessage: 'Select an account or transaction on the left to inspect its breakdown.',
  ),
  savings(
    label: 'Savings',
    icon: Icons.savings_outlined,
    selectedIcon: Icons.savings,
    placeholderTitle: 'No savings goals yet',
    placeholderMessage: 'Create emergency funds or target milestones to track progress over time.',
    detailPlaceholderTitle: 'Goal inspector',
    detailPlaceholderMessage:
        'Select a savings goal to view contribution history and projections.',
  ),
  budgets(
    label: 'Budgets',
    icon: Icons.pie_chart_outline,
    selectedIcon: Icons.pie_chart,
    placeholderTitle: 'No budgets configured',
    placeholderMessage: 'Set monthly spending envelopes to keep recurring bills and categories on track.',
    detailPlaceholderTitle: 'Category breakdown',
    detailPlaceholderMessage: 'Select a budget category to review transactions and remaining balance.',
  ),
  investments(
    label: 'Investments',
    icon: Icons.analytics_outlined,
    selectedIcon: Icons.analytics,
    placeholderTitle: 'No holdings tracked yet',
    placeholderMessage: 'Add stocks, ETFs, or funds to monitor allocation and long-term performance.',
    detailPlaceholderTitle: 'Position details',
    detailPlaceholderMessage: 'Select a holding to inspect cost basis, allocation, and return metrics.',
  ),
  profile(
    label: 'Profile',
    icon: Icons.person_outline,
    selectedIcon: Icons.person,
    placeholderTitle: 'Workspace preferences',
    placeholderMessage: 'Manage currency defaults, appearance, and local backup settings for Erwin.',
    detailPlaceholderTitle: 'Setting details',
    detailPlaceholderMessage:
        'Choose a preference group to configure your local Erwin workspace.',
  );

  const ErwinDestination({
    required this.label,
    required this.icon,
    required this.selectedIcon,
    required this.placeholderTitle,
    required this.placeholderMessage,
    required this.detailPlaceholderTitle,
    required this.detailPlaceholderMessage,
  });

  final String label;
  final IconData icon;
  final IconData selectedIcon;
  final String placeholderTitle;
  final String placeholderMessage;
  final String detailPlaceholderTitle;
  final String detailPlaceholderMessage;
}
