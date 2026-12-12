// ignore: unused_import
import 'package:intl/intl.dart' as intl;

import 'app_localizations.dart';

// ignore_for_file: type=lint

/// The translations for English (`en`).
class AppLocalizationsEn extends AppLocalizations {
  AppLocalizationsEn([String locale = 'en']) : super(locale);

  @override
  String get appTitle => 'Erwin';

  @override
  String get appSubtitle => 'Personal finance';

  @override
  String get offlineFirstWorkspace => 'Offline-first workspace';

  @override
  String get navHome => 'Home';

  @override
  String get navSavings => 'Savings';

  @override
  String get navBudgets => 'Budgets';

  @override
  String get navInvestments => 'Investments';

  @override
  String get navProfile => 'Profile';

  @override
  String get homePlaceholderTitle => 'Your financial overview';

  @override
  String get homePlaceholderMessage =>
      'Accounts, cash flow, and recent activity will appear here once you add your first entry.';

  @override
  String get homeDetailPlaceholderTitle => 'Activity details';

  @override
  String get homeDetailPlaceholderMessage =>
      'Select an account or transaction on the left to inspect its breakdown.';

  @override
  String get savingsPlaceholderTitle => 'No savings goals yet';

  @override
  String get savingsPlaceholderMessage =>
      'Create emergency funds or target milestones to track progress over time.';

  @override
  String get savingsDetailPlaceholderTitle => 'Goal inspector';

  @override
  String get savingsDetailPlaceholderMessage =>
      'Select a savings goal to view contribution history and projections.';

  @override
  String get budgetsPlaceholderTitle => 'No budgets configured';

  @override
  String get budgetsPlaceholderMessage =>
      'Set monthly spending envelopes to keep recurring bills and categories on track.';

  @override
  String get budgetsDetailPlaceholderTitle => 'Category breakdown';

  @override
  String get budgetsDetailPlaceholderMessage =>
      'Select a budget category to review transactions and remaining balance.';

  @override
  String get investmentsPlaceholderTitle => 'No holdings tracked yet';

  @override
  String get investmentsPlaceholderMessage =>
      'Add stocks, ETFs, or funds to monitor allocation and long-term performance.';

  @override
  String get investmentsDetailPlaceholderTitle => 'Position details';

  @override
  String get investmentsDetailPlaceholderMessage =>
      'Select a holding to inspect cost basis, allocation, and return metrics.';

  @override
  String get profilePlaceholderTitle => 'Workspace preferences';

  @override
  String get profilePlaceholderMessage =>
      'Manage currency defaults, appearance, and local backup settings for Erwin.';

  @override
  String get profileDetailPlaceholderTitle => 'Setting details';

  @override
  String get profileDetailPlaceholderMessage =>
      'Choose a preference group to configure your local Erwin workspace.';

  @override
  String get actionQuickAdd => 'Quick add';

  @override
  String get quickEntryTitle => 'Quick entry';

  @override
  String get quickEntryMessage =>
      'Quickly log transactions, transfers, or savings updates from anywhere in Erwin.';

  @override
  String get actionClose => 'Close';

  @override
  String get actionCancel => 'Cancel';

  @override
  String get actionSave => 'Save';

  @override
  String get actionRetry => 'Retry';

  @override
  String get stateLoading => 'Loading';

  @override
  String get searchErwin => 'Search Erwin';

  @override
  String get searchReadyMessage =>
      'Search across accounts, budgets, and holdings is ready to connect.';

  @override
  String get masterDetailNothingSelectedTitle => 'Nothing selected';

  @override
  String get masterDetailNothingSelectedMessage =>
      'Choose an item from the list to view its details.';

  @override
  String get languageSectionTitle => 'Language';

  @override
  String get languageSectionSubtitle =>
      'Choose the display language and regional formatting for Erwin.';

  @override
  String get languageSystemDefault => 'System default';

  @override
  String languageSystemDefaultResolved(String language) {
    return 'System default ($language)';
  }

  @override
  String get languageSaveError =>
      'Could not save language preference. Keeping your selection for this session.';

  @override
  String get formattingPreviewTitle => 'Formatting preview';

  @override
  String get formattingPreviewSubtitle =>
      'Live sample of currency, percentage, and date formatting for the active locale.';

  @override
  String get formattingPreviewRsdLabel => 'Serbian dinar (RSD)';

  @override
  String get formattingPreviewEurLabel => 'Euro (EUR)';

  @override
  String get formattingPreviewPercentLabel => 'Monthly change';

  @override
  String get formattingPreviewDateLabel => 'Date & time';

  @override
  String transactionCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count transactions',
      one: '$count transaction',
      zero: 'No transactions',
    );
    return '$_temp0';
  }

  @override
  String itemCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count items',
      one: '$count item',
      zero: 'No items',
    );
    return '$_temp0';
  }
}
