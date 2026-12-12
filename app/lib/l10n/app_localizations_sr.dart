// ignore: unused_import
import 'package:intl/intl.dart' as intl;

import 'app_localizations.dart';

// ignore_for_file: type=lint

/// The translations for Serbian (`sr`).
class AppLocalizationsSr extends AppLocalizations {
  AppLocalizationsSr([String locale = 'sr']) : super(locale);

  @override
  String get appTitle => 'Erwin';

  @override
  String get appSubtitle => 'Личне финансије';

  @override
  String get offlineFirstWorkspace => 'Локални радни простор';

  @override
  String get navHome => 'Почетна';

  @override
  String get navSavings => 'Штедња';

  @override
  String get navBudgets => 'Буџети';

  @override
  String get navInvestments => 'Инвестиције';

  @override
  String get navProfile => 'Профил';

  @override
  String get homePlaceholderTitle => 'Ваш финансијски преглед';

  @override
  String get homePlaceholderMessage =>
      'Рачуни, новчани ток и недавне активности појавиће се овде чим додате први унос.';

  @override
  String get homeDetailPlaceholderTitle => 'Детаљи активности';

  @override
  String get homeDetailPlaceholderMessage =>
      'Изаберите рачун или трансакцију са леве стране за преглед детаља.';

  @override
  String get savingsPlaceholderTitle => 'Још нема циљева штедње';

  @override
  String get savingsPlaceholderMessage =>
      'Креирајте фонд за хитне случајеве или циљеве штедње да бисте пратили напредак кроз време.';

  @override
  String get savingsDetailPlaceholderTitle => 'Преглед циља';

  @override
  String get savingsDetailPlaceholderMessage =>
      'Изаберите циљ штедње да бисте видели историју уплата и пројекције.';

  @override
  String get budgetsPlaceholderTitle => 'Буџети још нису подешени';

  @override
  String get budgetsPlaceholderMessage =>
      'Поставите месечне буџете да бисте држали редовне рачуне и категорије под контролом.';

  @override
  String get budgetsDetailPlaceholderTitle => 'Преглед категорије';

  @override
  String get budgetsDetailPlaceholderMessage =>
      'Изаберите категорију буџета да бисте прегледали трансакције и преостали износ.';

  @override
  String get investmentsPlaceholderTitle => 'Још нема праћених позиција';

  @override
  String get investmentsPlaceholderMessage =>
      'Додајте акције, ETF-ове или фондове да бисте пратили расподелу и дугорочни учинак.';

  @override
  String get investmentsDetailPlaceholderTitle => 'Детаљи позиције';

  @override
  String get investmentsDetailPlaceholderMessage =>
      'Изаберите позицију да бисте прегледали набавну вредност, расподелу и принос.';

  @override
  String get profilePlaceholderTitle => 'Подешавања радног простора';

  @override
  String get profilePlaceholderMessage =>
      'Управљајте подразумеваном валутом, изгледом и локалним резервним копијама за Erwin.';

  @override
  String get profileDetailPlaceholderTitle => 'Детаљи подешавања';

  @override
  String get profileDetailPlaceholderMessage =>
      'Изаберите групу подешавања да бисте прилагодили свој локални Erwin радни простор.';

  @override
  String get actionQuickAdd => 'Брзи унос';

  @override
  String get quickEntryTitle => 'Брзи унос';

  @override
  String get quickEntryMessage =>
      'Брзо забележите трансакције, преносе или уплате штедње са било ког места у апликацији Erwin.';

  @override
  String get actionClose => 'Затвори';

  @override
  String get actionCancel => 'Откажи';

  @override
  String get actionSave => 'Сачувај';

  @override
  String get actionRetry => 'Покушај поново';

  @override
  String get stateLoading => 'Учитавање';

  @override
  String get searchErwin => 'Претражи Erwin';

  @override
  String get searchReadyMessage =>
      'Претрага рачуна, буџета и позиција је спремна за повезивање.';

  @override
  String get masterDetailNothingSelectedTitle => 'Ништа није изабрано';

  @override
  String get masterDetailNothingSelectedMessage =>
      'Изаберите ставку са листе да бисте видели њене детаље.';

  @override
  String get languageSectionTitle => 'Језик';

  @override
  String get languageSectionSubtitle =>
      'Изаберите језик приказа и регионално форматирање за Erwin.';

  @override
  String get languageSystemDefault => 'Системски подразумевани';

  @override
  String languageSystemDefaultResolved(String language) {
    return 'Системски подразумевани ($language)';
  }

  @override
  String get languageSaveError =>
      'Није могуће сачувати избор језика. Избор остаје активан током ове сесије.';

  @override
  String get formattingPreviewTitle => 'Преглед форматирања';

  @override
  String get formattingPreviewSubtitle =>
      'Приказ уживо форматирања валута, процената и датума за активни језик.';

  @override
  String get formattingPreviewRsdLabel => 'Српски динар (РСД)';

  @override
  String get formattingPreviewEurLabel => 'Евро (EUR)';

  @override
  String get formattingPreviewPercentLabel => 'Месечна промена';

  @override
  String get formattingPreviewDateLabel => 'Датум и време';

  @override
  String transactionCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count трансакција',
      few: '$count трансакције',
      one: '$count трансакција',
      zero: 'Нема трансакција',
    );
    return '$_temp0';
  }

  @override
  String itemCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count ставки',
      few: '$count ставке',
      one: '$count ставка',
      zero: 'Нема ставки',
    );
    return '$_temp0';
  }
}

/// The translations for Serbian, using the Latin script (`sr_Latn`).
class AppLocalizationsSrLatn extends AppLocalizationsSr {
  AppLocalizationsSrLatn() : super('sr_Latn');

  @override
  String get appTitle => 'Erwin';

  @override
  String get appSubtitle => 'Lične finansije';

  @override
  String get offlineFirstWorkspace => 'Lokalni radni prostor';

  @override
  String get navHome => 'Početna';

  @override
  String get navSavings => 'Štednja';

  @override
  String get navBudgets => 'Budžeti';

  @override
  String get navInvestments => 'Investicije';

  @override
  String get navProfile => 'Profil';

  @override
  String get homePlaceholderTitle => 'Vaš finansijski pregled';

  @override
  String get homePlaceholderMessage =>
      'Računi, novčani tok i nedavne aktivnosti pojaviće se ovde čim dodate prvi unos.';

  @override
  String get homeDetailPlaceholderTitle => 'Detalji aktivnosti';

  @override
  String get homeDetailPlaceholderMessage =>
      'Izaberite račun ili transakciju sa leve strane za pregled detalja.';

  @override
  String get savingsPlaceholderTitle => 'Još nema ciljeva štednje';

  @override
  String get savingsPlaceholderMessage =>
      'Kreirajte fond za hitne slučajeve ili ciljeve štednje da biste pratili napredak kroz vreme.';

  @override
  String get savingsDetailPlaceholderTitle => 'Pregled cilja';

  @override
  String get savingsDetailPlaceholderMessage =>
      'Izaberite cilj štednje da biste videli istoriju uplata i projekcije.';

  @override
  String get budgetsPlaceholderTitle => 'Budžeti još nisu podešeni';

  @override
  String get budgetsPlaceholderMessage =>
      'Postavite mesečne budžete da biste držali redovne račune i kategorije pod kontrolom.';

  @override
  String get budgetsDetailPlaceholderTitle => 'Pregled kategorije';

  @override
  String get budgetsDetailPlaceholderMessage =>
      'Izaberite kategoriju budžeta da biste pregledali transakcije i preostali iznos.';

  @override
  String get investmentsPlaceholderTitle => 'Još nema praćenih pozicija';

  @override
  String get investmentsPlaceholderMessage =>
      'Dodajte akcije, ETF-ove ili fondove da biste pratili raspodelu i dugoročni učinak.';

  @override
  String get investmentsDetailPlaceholderTitle => 'Detalji pozicije';

  @override
  String get investmentsDetailPlaceholderMessage =>
      'Izaberite poziciju da biste pregledali nabavnu vrednost, raspodelu i prinos.';

  @override
  String get profilePlaceholderTitle => 'Podešavanja radnog prostora';

  @override
  String get profilePlaceholderMessage =>
      'Upravljajte podrazumevanom valutom, izgledom i lokalnim rezervnim kopijama za Erwin.';

  @override
  String get profileDetailPlaceholderTitle => 'Detalji podešavanja';

  @override
  String get profileDetailPlaceholderMessage =>
      'Izaberite grupu podešavanja da biste prilagodili svoj lokalni Erwin radni prostor.';

  @override
  String get actionQuickAdd => 'Brzi unos';

  @override
  String get quickEntryTitle => 'Brzi unos';

  @override
  String get quickEntryMessage =>
      'Brzo zabeležite transakcije, prenose ili uplate štednje sa bilo kog mesta u aplikaciji Erwin.';

  @override
  String get actionClose => 'Zatvori';

  @override
  String get actionCancel => 'Otkaži';

  @override
  String get actionSave => 'Sačuvaj';

  @override
  String get actionRetry => 'Pokušaj ponovo';

  @override
  String get stateLoading => 'Učitavanje';

  @override
  String get searchErwin => 'Pretraži Erwin';

  @override
  String get searchReadyMessage =>
      'Pretraga računa, budžeta i pozicija je spremna za povezivanje.';

  @override
  String get masterDetailNothingSelectedTitle => 'Ništa nije izabrano';

  @override
  String get masterDetailNothingSelectedMessage =>
      'Izaberite stavku sa liste da biste videli njene detalje.';

  @override
  String get languageSectionTitle => 'Jezik';

  @override
  String get languageSectionSubtitle =>
      'Izaberite jezik prikaza i regionalno formatiranje za Erwin.';

  @override
  String get languageSystemDefault => 'Sistemski podrazumevani';

  @override
  String languageSystemDefaultResolved(String language) {
    return 'Sistemski podrazumevani ($language)';
  }

  @override
  String get languageSaveError =>
      'Nije moguće sačuvati izbor jezika. Izbor ostaje aktivan tokom ove sesije.';

  @override
  String get formattingPreviewTitle => 'Pregled formatiranja';

  @override
  String get formattingPreviewSubtitle =>
      'Prikaz uživo formatiranja valuta, procenata i datuma za aktivni jezik.';

  @override
  String get formattingPreviewRsdLabel => 'Srpski dinar (RSD)';

  @override
  String get formattingPreviewEurLabel => 'Evro (EUR)';

  @override
  String get formattingPreviewPercentLabel => 'Mesečna promena';

  @override
  String get formattingPreviewDateLabel => 'Datum i vreme';

  @override
  String transactionCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count transakcija',
      few: '$count transakcije',
      one: '$count transakcija',
      zero: 'Nema transakcija',
    );
    return '$_temp0';
  }

  @override
  String itemCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count stavki',
      few: '$count stavke',
      one: '$count stavka',
      zero: 'Nema stavki',
    );
    return '$_temp0';
  }
}
