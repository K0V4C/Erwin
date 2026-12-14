import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/widgets.dart';
import 'package:material_ui/material_ui.dart' show GlobalMaterialLocalizations;
import 'package:intl/intl.dart' as intl;

import 'app_localizations_en.dart';
import 'app_localizations_sr.dart';

// ignore_for_file: type=lint

/// Callers can lookup localized strings with an instance of AppLocalizations
/// returned by `AppLocalizations.of(context)`.
///
/// Applications need to include `AppLocalizations.delegate()` in their app's
/// `localizationDelegates` list, and the locales they support in the app's
/// `supportedLocales` list. For example:
///
/// ```dart
/// import 'l10n/app_localizations.dart';
///
/// return MaterialApp(
///   localizationsDelegates: AppLocalizations.localizationsDelegates,
///   supportedLocales: AppLocalizations.supportedLocales,
///   home: MyApplicationHome(),
/// );
/// ```
///
/// ## Update pubspec.yaml
///
/// Please make sure to update your pubspec.yaml to include the following
/// packages:
///
/// ```yaml
/// dependencies:
///   # Internationalization support.
///   flutter_localizations:
///     sdk: flutter
///   intl: any # Use the pinned version from flutter_localizations
///
///   # Rest of dependencies
/// ```
///
/// ## iOS Applications
///
/// iOS applications define key application metadata, including supported
/// locales, in an Info.plist file that is built into the application bundle.
/// To configure the locales supported by your app, you’ll need to edit this
/// file.
///
/// First, open your project’s ios/Runner.xcworkspace Xcode workspace file.
/// Then, in the Project Navigator, open the Info.plist file under the Runner
/// project’s Runner folder.
///
/// Next, select the Information Property List item, select Add Item from the
/// Editor menu, then select Localizations from the pop-up menu.
///
/// Select and expand the newly-created Localizations item then, for each
/// locale your application supports, add a new item and select the locale
/// you wish to add from the pop-up menu in the Value field. This list should
/// be consistent with the languages listed in the AppLocalizations.supportedLocales
/// property.
abstract class AppLocalizations {
  AppLocalizations(String locale)
    : localeName = intl.Intl.canonicalizedLocale(locale.toString());

  final String localeName;

  static AppLocalizations? of(BuildContext context) {
    return Localizations.of<AppLocalizations>(context, AppLocalizations);
  }

  static const LocalizationsDelegate<AppLocalizations> delegate =
      _AppLocalizationsDelegate();

  /// A list of this localizations delegate along with the default localizations
  /// delegates.
  ///
  /// Returns a list of localizations delegates containing this delegate along with
  /// GlobalMaterialLocalizations.delegates.
  ///
  /// Additional delegates can be added by appending to this list in
  /// MaterialApp. This list does not have to be used at all if a custom list
  /// of delegates is preferred or required.
  static const List<LocalizationsDelegate<dynamic>> localizationsDelegates =
      <LocalizationsDelegate<dynamic>>[
        delegate,
        ...GlobalMaterialLocalizations.delegates,
      ];

  /// A list of this localizations delegate's supported locales.
  static const List<Locale> supportedLocales = <Locale>[
    Locale('en'),
    Locale('sr'),
    Locale.fromSubtags(languageCode: 'sr', scriptCode: 'Latn'),
  ];

  /// Application title shown in window title and desktop sidebar header.
  ///
  /// In en, this message translates to:
  /// **'Erwin'**
  String get appTitle;

  /// Short subtitle shown below the application title in the desktop sidebar.
  ///
  /// In en, this message translates to:
  /// **'Personal finance'**
  String get appSubtitle;

  /// Footer status label shown at the bottom of the desktop sidebar.
  ///
  /// In en, this message translates to:
  /// **'Offline-first workspace'**
  String get offlineFirstWorkspace;

  /// Navigation label for the Home destination.
  ///
  /// In en, this message translates to:
  /// **'Home'**
  String get navHome;

  /// Navigation label for the Savings destination.
  ///
  /// In en, this message translates to:
  /// **'Savings'**
  String get navSavings;

  /// Navigation label for the Budgets destination.
  ///
  /// In en, this message translates to:
  /// **'Budgets'**
  String get navBudgets;

  /// Navigation label for the Investments destination.
  ///
  /// In en, this message translates to:
  /// **'Investments'**
  String get navInvestments;

  /// Navigation label for the Profile destination.
  ///
  /// In en, this message translates to:
  /// **'Profile'**
  String get navProfile;

  /// Empty-state title for the Home destination placeholder.
  ///
  /// In en, this message translates to:
  /// **'Your financial overview'**
  String get homePlaceholderTitle;

  /// Empty-state message for the Home destination placeholder.
  ///
  /// In en, this message translates to:
  /// **'Accounts, cash flow, and recent activity will appear here once you add your first entry.'**
  String get homePlaceholderMessage;

  /// Empty detail-pane title for the Home destination placeholder.
  ///
  /// In en, this message translates to:
  /// **'Activity details'**
  String get homeDetailPlaceholderTitle;

  /// Empty detail-pane message for the Home destination placeholder.
  ///
  /// In en, this message translates to:
  /// **'Select an account or transaction on the left to inspect its breakdown.'**
  String get homeDetailPlaceholderMessage;

  /// Empty-state title for the Savings destination placeholder.
  ///
  /// In en, this message translates to:
  /// **'No savings goals yet'**
  String get savingsPlaceholderTitle;

  /// Empty-state message for the Savings destination placeholder.
  ///
  /// In en, this message translates to:
  /// **'Create emergency funds or target milestones to track progress over time.'**
  String get savingsPlaceholderMessage;

  /// Empty detail-pane title for the Savings destination placeholder.
  ///
  /// In en, this message translates to:
  /// **'Goal inspector'**
  String get savingsDetailPlaceholderTitle;

  /// Empty detail-pane message for the Savings destination placeholder.
  ///
  /// In en, this message translates to:
  /// **'Select a savings goal to view contribution history and projections.'**
  String get savingsDetailPlaceholderMessage;

  /// Empty-state title for the Budgets destination placeholder.
  ///
  /// In en, this message translates to:
  /// **'No budgets configured'**
  String get budgetsPlaceholderTitle;

  /// Empty-state message for the Budgets destination placeholder.
  ///
  /// In en, this message translates to:
  /// **'Set monthly spending envelopes to keep recurring bills and categories on track.'**
  String get budgetsPlaceholderMessage;

  /// Empty detail-pane title for the Budgets destination placeholder.
  ///
  /// In en, this message translates to:
  /// **'Category breakdown'**
  String get budgetsDetailPlaceholderTitle;

  /// Empty detail-pane message for the Budgets destination placeholder.
  ///
  /// In en, this message translates to:
  /// **'Select a budget category to review transactions and remaining balance.'**
  String get budgetsDetailPlaceholderMessage;

  /// Empty-state title for the Investments destination placeholder.
  ///
  /// In en, this message translates to:
  /// **'No holdings tracked yet'**
  String get investmentsPlaceholderTitle;

  /// Empty-state message for the Investments destination placeholder.
  ///
  /// In en, this message translates to:
  /// **'Add stocks, ETFs, or funds to monitor allocation and long-term performance.'**
  String get investmentsPlaceholderMessage;

  /// Empty detail-pane title for the Investments destination placeholder.
  ///
  /// In en, this message translates to:
  /// **'Position details'**
  String get investmentsDetailPlaceholderTitle;

  /// Empty detail-pane message for the Investments destination placeholder.
  ///
  /// In en, this message translates to:
  /// **'Select a holding to inspect cost basis, allocation, and return metrics.'**
  String get investmentsDetailPlaceholderMessage;

  /// Empty-state title for the Profile destination placeholder.
  ///
  /// In en, this message translates to:
  /// **'Workspace preferences'**
  String get profilePlaceholderTitle;

  /// Empty-state message for the Profile destination placeholder.
  ///
  /// In en, this message translates to:
  /// **'Manage currency defaults, appearance, and local backup settings for Erwin.'**
  String get profilePlaceholderMessage;

  /// Empty detail-pane title for the Profile destination placeholder.
  ///
  /// In en, this message translates to:
  /// **'Setting details'**
  String get profileDetailPlaceholderTitle;

  /// Empty detail-pane message for the Profile destination placeholder.
  ///
  /// In en, this message translates to:
  /// **'Choose a preference group to configure your local Erwin workspace.'**
  String get profileDetailPlaceholderMessage;

  /// Label and tooltip for the primary Quick add action.
  ///
  /// In en, this message translates to:
  /// **'Quick add'**
  String get actionQuickAdd;

  /// Title of the Quick entry dialog and bottom sheet.
  ///
  /// In en, this message translates to:
  /// **'Quick entry'**
  String get quickEntryTitle;

  /// Body description shown in the Quick entry dialog and bottom sheet.
  ///
  /// In en, this message translates to:
  /// **'Quickly log transactions, transfers, or savings updates from anywhere in Erwin.'**
  String get quickEntryMessage;

  /// Generic Close button label.
  ///
  /// In en, this message translates to:
  /// **'Close'**
  String get actionClose;

  /// Generic Cancel button label.
  ///
  /// In en, this message translates to:
  /// **'Cancel'**
  String get actionCancel;

  /// Generic Save button label.
  ///
  /// In en, this message translates to:
  /// **'Save'**
  String get actionSave;

  /// Default Retry button label in error state views.
  ///
  /// In en, this message translates to:
  /// **'Retry'**
  String get actionRetry;

  /// Default title in loading state views.
  ///
  /// In en, this message translates to:
  /// **'Loading'**
  String get stateLoading;

  /// Label shown in the desktop header search trigger.
  ///
  /// In en, this message translates to:
  /// **'Search Erwin'**
  String get searchErwin;

  /// Feedback snackbar message when the default search trigger is pressed.
  ///
  /// In en, this message translates to:
  /// **'Search across accounts, budgets, and holdings is ready to connect.'**
  String get searchReadyMessage;

  /// Default empty detail-pane title in ErwinMasterDetailPane.
  ///
  /// In en, this message translates to:
  /// **'Nothing selected'**
  String get masterDetailNothingSelectedTitle;

  /// Default empty detail-pane message in ErwinMasterDetailPane.
  ///
  /// In en, this message translates to:
  /// **'Choose an item from the list to view its details.'**
  String get masterDetailNothingSelectedMessage;

  /// Heading for the language selection section.
  ///
  /// In en, this message translates to:
  /// **'Language'**
  String get languageSectionTitle;

  /// Supporting description below the language section heading.
  ///
  /// In en, this message translates to:
  /// **'Choose the display language and regional formatting for Erwin.'**
  String get languageSectionSubtitle;

  /// Option label for following the operating system locale.
  ///
  /// In en, this message translates to:
  /// **'System default'**
  String get languageSystemDefault;

  /// System default option label showing the currently resolved language name.
  ///
  /// In en, this message translates to:
  /// **'System default ({language})'**
  String languageSystemDefaultResolved(String language);

  /// Non-fatal error notice displayed when persisting the selected locale fails.
  ///
  /// In en, this message translates to:
  /// **'Could not save language preference. Keeping your selection for this session.'**
  String get languageSaveError;

  /// Heading for the live locale formatting preview card.
  ///
  /// In en, this message translates to:
  /// **'Formatting preview'**
  String get formattingPreviewTitle;

  /// Supporting description for the live locale formatting preview card.
  ///
  /// In en, this message translates to:
  /// **'Live sample of currency, percentage, and date formatting for the active locale.'**
  String get formattingPreviewSubtitle;

  /// Row label for the RSD currency formatting sample.
  ///
  /// In en, this message translates to:
  /// **'Serbian dinar (RSD)'**
  String get formattingPreviewRsdLabel;

  /// Row label for the EUR currency formatting sample.
  ///
  /// In en, this message translates to:
  /// **'Euro (EUR)'**
  String get formattingPreviewEurLabel;

  /// Row label for the percentage formatting sample.
  ///
  /// In en, this message translates to:
  /// **'Monthly change'**
  String get formattingPreviewPercentLabel;

  /// Row label for the date and time formatting sample.
  ///
  /// In en, this message translates to:
  /// **'Date & time'**
  String get formattingPreviewDateLabel;

  /// Number of transactions in a list or period summary.
  ///
  /// In en, this message translates to:
  /// **'{count, plural, =0{No transactions} one{{count} transaction} other{{count} transactions}}'**
  String transactionCount(int count);

  /// Number of generic items in a list or summary.
  ///
  /// In en, this message translates to:
  /// **'{count, plural, =0{No items} one{{count} item} other{{count} items}}'**
  String itemCount(int count);
}

class _AppLocalizationsDelegate
    extends LocalizationsDelegate<AppLocalizations> {
  const _AppLocalizationsDelegate();

  @override
  Future<AppLocalizations> load(Locale locale) {
    return SynchronousFuture<AppLocalizations>(lookupAppLocalizations(locale));
  }

  @override
  bool isSupported(Locale locale) =>
      <String>['en', 'sr'].contains(locale.languageCode);

  @override
  bool shouldReload(_AppLocalizationsDelegate old) => false;
}

AppLocalizations lookupAppLocalizations(Locale locale) {
  // Lookup logic when language+script codes are specified.
  switch (locale.languageCode) {
    case 'sr':
      {
        switch (locale.scriptCode) {
          case 'Latn':
            return AppLocalizationsSrLatn();
        }
        break;
      }
  }

  // Lookup logic when only language code is specified.
  switch (locale.languageCode) {
    case 'en':
      return AppLocalizationsEn();
    case 'sr':
      return AppLocalizationsSr();
  }

  throw FlutterError(
    'AppLocalizations.delegate failed to load unsupported locale "$locale". This is likely '
    'an issue with the localizations generation tool. Please file an issue '
    'on GitHub with a reproducible sample app and the gen-l10n configuration '
    'that was used.',
  );
}
