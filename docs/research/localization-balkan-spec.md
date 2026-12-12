# English & Balkan Localization, Formatting, and Unicode Search Specification

**Issue:** `#13`  
**Status:** Proposed Research Specification (pending approval; feeds `#20` Phase A and `#39` Phase B)  
**Verified Against:** Flutter `3.50.3` (`flutter_localizations`, `material_ui ^1.1.0`), Dart `3.14.3`, `intl 0.20.3` (CLDR `48.0`)

---

## 1. Target Locale & Script Inventory (BCP-47 + CLDR / Flutter / `intl` Matrix)

Erwin targets **English** as the canonical source locale (`en`) plus **Balkan languages and scripts** across Latin, Cyrillic, and Greek writing systems. Because **upstream CLDR**, **Flutter localization delegates**, and **packaged `intl` data tables** do not always agree 1:1 on script subtags and aliases, all three layers are documented separately below.

> **Flutter `3.50.3` Delegate Note for `#20`:** In Flutter `3.50.3`, `GlobalMaterialLocalizations` exported from `package:flutter_localizations/flutter_localizations.dart` is deprecated in favor of `package:material_ui/material_ui.dart` (already declared in `app/pubspec.yaml`). `#20` should import Material localization delegates from `package:material_ui/material_ui.dart` (alongside `GlobalWidgetsLocalizations` and `GlobalCupertinoLocalizations` from `flutter_localizations`) to stay clean under `flutter analyze --fatal-infos`.

### 1.1 Three-Layer Support Matrix (CLDR 48 vs Flutter `3.50.3` vs `intl 0.20.3`)

| Language / Script | BCP-47 Tag | Upstream CLDR 48 Status | Flutter `3.50.3` Delegate Behavior | Exact `intl 0.20.3` Data Keys | Script |
| --- | --- | --- | --- | --- | --- |
| English (Baseline) | `en` | Standard locale (`en`, `en-US`, `en-GB`, …) | Native delegates (`en`, plus `en_AU/CA/GB/IE/IN/NZ/SG/ZA`) | Present in `plural_rules` (`en`), `numberFormatSymbols`, `dateTimePatternMap` (`en`, `en_US`, `en_GB`, …) | Latin |
| Serbian (Latin) | `sr-Latn` | Standard script-qualified locale (`sr-Latn`, `sr-Latn-RS`, `sr-Latn-BA`, `sr-Latn-ME`) | Native delegates (`MaterialLocalizationSrLatn`, `material_sr_Latn.arb`). Note: `sr-Latn-ME` selects Latin widget strings in Flutter delegates, **but** falls back to `sr` (Cyrillic) for `intl` date/number data unless normalized to `sr_Latn`. | Present in `plural_rules` (`'sr_Latn': _bs_rule`), `numberFormatSymbols['sr_Latn']`, `dateTimePatternMap()['sr_Latn']`. | Latin |
| Serbian (Cyrillic) | `sr-Cyrl` (`sr`) | Standard locale (`sr` defaults to Cyrillic via CLDR likely-subtags `sr -> sr-Cyrl-RS`) | Native delegates (`MaterialLocalizationSr` & `MaterialLocalizationSrCyrl`; bare `sr` is Cyrillic). | `sr` is present in all 3 tables (Cyrillic). `sr_Cyrl` key is **absent**: `DateFormat.localeExists('sr_Cyrl') == false`, `NumberFormat.localeExists('sr_Cyrl') == false`, `numberFormatSymbols['sr_Cyrl'] == null`, and absent from `plural_rules`. `Intl.verifiedLocale('sr_Cyrl', ...)` falls back via `languageOnlyLocale` to `'sr'` once date data is initialized; `FormatService` should explicitly normalize `sr_Cyrl -> 'sr'` defensively. | Cyrillic |
| Croatian | `hr` | Standard locale (`hr`, `hr-HR`, `hr-BA`) | Native delegates (`MaterialLocalizationHr`) | Present in all 3 tables (`hr`) | Latin |
| Bosnian | `bs` | Standard locale (`bs` defaults to Latin; `bs-Cyrl` exists in CLDR) | Native delegates (`MaterialLocalizationBs`, Latin only). No `bs_Cyrl` delegate. | `bs` present in all 3 tables. `bs_Cyrl` absent from all 3 tables. | Latin (primary) / Cyrillic |
| Montenegrin | `sr-ME` / `cnr` | Upstream CLDR `supplementalMetadata.xml` defines `cnr` as a language alias to `sr-Latn-ME` (with `sr-Latn-ME` / `sr-Cyrl-ME` regional locale data in CLDR). | **`cnr` is NOT supported** (zero entries in Material/Cupertino/Widgets delegates). Bare `sr-ME` is accepted by language code `sr` and defaults to **Cyrillic** `sr` unless Erwin's resolver explicitly routes `sr-ME` to `sr-Latn`. `sr-Latn-ME` / `sr-Cyrl-ME` select `SrLatn` / `SrCyrl` widget strings. | **`cnr` is NOT supported** (absent from `plural_rules`, `numberFormatSymbols`, `dateTimePatternMap`). `sr_Latn_ME` / `sr_Cyrl_ME` are not standalone keys and fall back to `'sr'` unless Erwin normalizes to `'sr_Latn'` / `'sr'`. | Latin / Cyrillic |
| Slovenian | `sl` | Standard locale (`sl`, `sl-SI`) | Native delegates (`MaterialLocalizationSl`) | Present in all 3 tables (`sl`) | Latin |
| Macedonian | `mk` | Standard locale (`mk`, `mk-MK`) | Native delegates (`MaterialLocalizationMk`) | Present in all 3 tables (`mk`) | Cyrillic |
| Bulgarian | `bg` | Standard locale (`bg`, `bg-BG`; CLDR 48 default currency `EUR`) | Native delegates (`MaterialLocalizationBg`) | Present in all 3 tables (`bg`) | Cyrillic |
| Albanian | `sq` | Standard locale (`sq`, `sq-AL`, `sq-XK`, `sq-MK`) | Native delegates (`MaterialLocalizationSq`) | Present in all 3 tables (`sq`) | Latin |
| Romanian | `ro` | Standard locale (`ro`, `ro-RO`, `ro-MD`) | Native delegates (`MaterialLocalizationRo`) | Present in all 3 tables (`ro`) | Latin |
| Greek | `el` | Standard locale (`el`, `el-GR`, `el-CY`) | Native delegates (`MaterialLocalizationEl`) | Present in all 3 tables (`el`) | Greek |

### 1.2 Locale Resolver, Alias Policy & Separate Region Preservation

Erwin's locale resolver separates three outputs rather than collapsing everything into one `Locale` object:

1. **`uiLocale`** — one of the currently **shipped, verified** ARB bundles in `ErwinApp.supportedLocales`.
2. **`intlLocale`** — the exact verified key passed to `NumberFormat` / `DateFormat` (e.g., `'sr_Latn'` for `sr-Latn-ME`, `'sr'` for `sr-Cyrl-RS`).
3. **`regionCode`** — optional ISO 3166-1 alpha-2 country/region preserved from the incoming OS or user locale (e.g., `ME`, `XK`, `BA`, `RS`, `GB`), used to pick default account currency (`ME -> EUR`, `XK -> EUR`, `BA -> BAM`, `AL -> ALL`, `HR -> EUR`, `RS -> RSD`) without losing regional context when collapsing to a base language ARB.

#### Resolution Precedence

1. **Explicit in-app user selection:** The Profile language picker lists **only** currently shipped, verified locales. Selecting a locale sets `uiLocale` and `intlLocale` directly while keeping the user's chosen account currency independent.
2. **Ordered OS locale list (`localeListResolutionCallback`):** Iterate the OS-provided `preferredLocales` list in priority order:
   - Extract `regionCode` from the highest-priority OS locale (if present) for initial default-currency suggestion only.
   - Normalize the candidate tag using only **currently enabled** aliases (see below) and check whether the resulting target locale is in the currently shipped `supportedLocales`.
   - Select the **first** candidate in the OS list that matches a shipped locale.
   - If **no** OS locale matches a shipped locale, fall back cleanly to `uiLocale = Locale('en')`, `intlLocale = 'en'`.

#### Explicit Cross-Tag Alias Policy (Complete List of Allowed Exceptions)

Erwin **never** silently substitutes one distinct language for another (e.g., never route unshipped `hr` -> `sr-Latn` or unshipped `mk` -> `bg`). Exactly **two** intentional script/language-code aliases are permitted, and each activates **only** at its designated rollout gate:

| Alias Exception | Mapping | Reason | Earliest Phase Permitted |
| --- | --- | --- | --- |
| **Montenegrin (`cnr` & scriptless `sr-ME`)** | `cnr`, `cnr-Latn`, `sr-Latn-ME`, and Erwin's deliberate Latin routing for scriptless `sr-ME` -> `sr-Latn` (with `regionCode: 'ME'`); `cnr-Cyrl`, `sr-Cyrl-ME` -> `sr-Cyrl` (internal `sr`, with `regionCode: 'ME'`). | `cnr` is absent from Flutter delegates and `intl 0.20.3` (upstream CLDR aliases `cnr` -> `sr-Latn-ME`), and Flutter's default `sr-ME` -> Cyrillic `sr` disagrees with Latin usage in Montenegro. | **Phase B Wave 1** (or Phase A only if explicitly enabled by owner once `sr-Latn` & `sr-Cyrl` pass QA). |
| **Bosnian Cyrillic (`bs-Cyrl`)** | `bs-Cyrl` / `bs-Cyrl-BA` -> `sr-Cyrl` (internal `sr`, with `regionCode: 'BA'`). | Neither `flutter_localizations` nor `intl 0.20.3` ships `bs_Cyrl`. | **Phase B Wave 1** (alongside verified `bs` Latin pack). |

#### Concrete Resolution Examples (Shipped vs Unshipped Packs)

| Rollout State | Incoming Ordered OS List | Resolved `uiLocale` (ARB) | Resolved `intlLocale` | Preserved `regionCode` -> Default Currency | Why |
| --- | --- | --- | --- | --- | --- |
| **Phase A** (`en`, `sr-Latn`, `sr-Cyrl` shipped) | `[sr-Latn-RS, en-US]` | `sr_Latn` (`app_sr_Latn.arb`) | `'sr_Latn'` | `RS` -> `RSD` | Direct match on shipped Phase A pack. |
| **Phase A** | `[sr-Cyrl-RS, en-US]` | `sr` (`app_sr.arb`, exposed as `sr-Cyrl`) | `'sr'` | `RS` -> `RSD` | `sr-Cyrl` maps to Cyrillic base `app_sr.arb` and `intl` key `'sr'`. |
| **Phase A** | `[hr-BA, en-US]` | `en` (`app_en.arb`) | `'en'` | `BA` -> `BAM` | `hr` is **unshipped** in Phase A; must NOT fall back to `sr-Latn`. Next OS locale `en-US` matches `en`; region `BA` is preserved for default currency. |
| **Phase A** | `[bs-Cyrl-BA]` | `en` (`app_en.arb`) | `'en'` | `BA` -> `BAM` | `bs-Cyrl` alias is gated until Phase B Wave 1; falls back cleanly to `en`. |
| **Phase B Wave 1** (`+ hr, bs, ME/bs-Cyrl aliases`) | `[hr-BA, en-US]` | `hr` (`app_hr.arb`) | `'hr'` | `BA` -> `BAM` | `hr` is shipped; `regionCode: BA` selects `BAM` instead of `hr-HR`'s `EUR`. |
| **Phase B Wave 1** | `[cnr-ME]` or `[sr-ME]` | `sr_Latn` (`app_sr_Latn.arb`) | `'sr_Latn'` | `ME` -> `EUR` | Montenegrin alias active; `intlLocale` is explicitly `'sr_Latn'` (preventing `sr_Latn_ME -> sr` Cyrillic fallback); `regionCode: ME` selects `EUR`. |
| **Phase B Wave 1** | `[bs-Cyrl-BA]` | `sr` (`app_sr.arb`) | `'sr'` | `BA` -> `BAM` | `bs-Cyrl` alias active in Wave 1; `regionCode: BA` selects `BAM`. |
| **Phase B Wave 3** (`+ sq, ro, el`) | `[sq-XK, en-GB]` | `sq` (`app_sq.arb`) | `'sq'` | `XK` -> `EUR` | `sq` is shipped; `regionCode: XK` selects `EUR` instead of `sq-AL`'s `ALL`. |

---

## 2. ICU Pluralization, ARB Bundle Layout & Grammar Guidelines

All pluralized strings in Erwin's ARB files **must** use valid ICU MessageFormat syntax (`{count, plural, ...}`) verified by Flutter's `gen-l10n` tool and automated unit tests.

### 2.1 Mandatory Base `app_sr.arb` Rule (`gen_l10n`)

Flutter's `gen_l10n_types.dart` **rejects** script-qualified ARB bundles (`app_sr_Latn.arb` or `app_sr_Cyrl.arb`) unless a language-only base bundle (`app_sr.arb`) also exists.

To satisfy `gen_l10n` without duplicating Cyrillic translations:
- **`app_sr.arb`** is the verified **Serbian Cyrillic** base bundle (matching CLDR and Flutter delegates where bare `sr` is Cyrillic).
- **`app_sr_Latn.arb`** is the verified **Serbian Latin** script-qualified bundle (`Locale.fromSubtags(languageCode: 'sr', scriptCode: 'Latn')`).
- **No duplicate `app_sr_Cyrl.arb` is required:**
  - **Exposed UI labels (Profile picker):** `English` (`en`), `Srpski (latinica)` (`sr-Latn`), `Српски (ћирилица)` (`sr-Cyrl`).
  - **Internal ARB / `intl` keys:** `sr-Cyrl` resolves internally to `Locale('sr')` (`app_sr.arb`) and `intlLocale: 'sr'`; `sr-Latn` resolves to `Locale.fromSubtags(languageCode: 'sr', scriptCode: 'Latn')` (`app_sr_Latn.arb`) and `intlLocale: 'sr_Latn'`.

### 2.2 Exact CLDR 48 / `intl 0.20.3` Plural Categories

Let `n` = absolute value of the number, `i` = integer digits, `v` = count of visible fraction digits, `f` = visible fractional digits.

| Locale(s) | `intl` Rule | Categories | Exact Condition | Example Integer Counts |
| --- | --- | --- | --- | --- |
| `en` | `_ast_rule` | `one`, `other` | `one`: `i == 1 && v == 0`<br>`other`: remainder | `one`: 1<br>`other`: 0, 2–999 |
| `sr`, `sr_Latn`, `hr`, `bs` | `_bs_rule` | `one`, `few`, `other` | `one`: `(v == 0 && i % 10 == 1 && i % 100 != 11) \|\| (f % 10 == 1 && f % 100 != 11)`<br>`few`: `(v == 0 && i % 10 in 2..4 && i % 100 not in 12..14) \|\| (f % 10 in 2..4 && f % 100 not in 12..14)`<br>`other`: remainder | `one`: 1, 21, 31, 101<br>`few`: 2, 3, 4, 22, 23, 24<br>`other`: 0, 5–20, 25–30, 111–114 |
| `sl` | `_sl_rule` | `one`, `two`, `few`, `other` | `one`: `v == 0 && i % 100 == 1`<br>`two`: `v == 0 && i % 100 == 2`<br>`few`: `(v == 0 && i % 100 in 3..4) \|\| v != 0`<br>`other`: remainder | `one`: 1, 101, 201<br>`two`: 2, 102, 202<br>`few`: 3, 4, 103, 104, 1.5<br>`other`: 0, 5–100, 105–200 |
| `mk` | `_mk_rule` | `one`, `other` | `one`: `(v == 0 && i % 10 == 1 && i % 100 != 11) \|\| (f % 10 == 1 && f % 100 != 11)`<br>`other`: remainder | `one`: 1, 21, 31, 101<br>`other`: 0, 2–20, 11, 22 |
| `bg`, `sq`, `el` | `_af_rule` | `one`, `other` | `one`: `n == 1`<br>`other`: remainder | `one`: 1<br>`other`: 0, 2, 21 |
| `ro` | `_mo_rule` | `one`, `few`, `other` | `one`: `i == 1 && v == 0`<br>`few`: `v != 0 \|\| n == 0 \|\| (n != 1 && n % 100 in 1..19)`<br>`other`: strictly the remainder after `one` and `few` (i.e., integers `n >= 20` with `n % 100 == 0` or `n % 100 >= 20`; **`0` is NOT in `other` — CLDR selects `few` for `0`**) | `one`: 1<br>`few`: **0**, 2–19, 101–119<br>`other`: 20–100, 120–199 (requires `de`) |

> **CLDR Category vs Explicit `=0` Override:** In ICU MessageFormat, an explicit exact-match branch such as `=0{Nicio tranzacție}` takes precedence over the CLDR plural category (`few` for Romanian `0`, `other` for Slavic/English `0`). When `=0` is omitted, `0` falls through to the locale's CLDR category (`few` in Romanian -> `0 tranzacții`, `other` in Serbian -> `0 transakcija`).

### 2.3 Concrete ARB Plural Examples

**English (`app_en.arb`):**
```json
{
  "transactionCount": "{count, plural, =0{No transactions} one{{count} transaction} other{{count} transactions}}",
  "@transactionCount": {
    "description": "Number of transactions in a list or period summary.",
    "placeholders": {
      "count": { "type": "int" }
    }
  }
}
```

**Serbian Cyrillic base (`app_sr.arb`) — 3-form (`one`, `few`, `other`):**
```json
{
  "transactionCount": "{count, plural, =0{Нема трансакција} one{{count} трансакција} few{{count} трансакције} other{{count} трансакција}}"
}
```

**Serbian Latin (`app_sr_Latn.arb`) — 3-form (`one`, `few`, `other`):**
```json
{
  "transactionCount": "{count, plural, =0{Nema transakcija} one{{count} transakcija} few{{count} transakcije} other{{count} transakcija}}"
}
```

**Croatian (`app_hr.arb`) & Bosnian (`app_bs.arb`) — 3-form (`one`, `few`, `other`):**
```json
{
  "transactionCount": "{count, plural, =0{Nema transakcija} one{{count} transakcija} few{{count} transakcije} other{{count} transakcija}}"
}
```

**Slovenian (`app_sl.arb`) — 4-form (`one`, `two`, `few`, `other`):**
```json
{
  "transactionCount": "{count, plural, =0{Ni transakcij} one{{count} transakcija} two{{count} transakciji} few{{count} transakcije} other{{count} transakcij}}"
}
```

**Macedonian (`app_mk.arb`) — 2-form (`one` on `1, 21, 31…`, `other`):**
```json
{
  "transactionCount": "{count, plural, =0{Нема трансакции} one{{count} трансакција} other{{count} трансакции}}"
}
```

**Bulgarian (`app_bg.arb`) — 2-form (`one`, `other`):**
```json
{
  "transactionCount": "{count, plural, =0{Няма транзакции} one{{count} транзакция} other{{count} транзакции}}"
}
```

**Albanian (`app_sq.arb`) — 2-form (`one`, `other`):**
```json
{
  "transactionCount": "{count, plural, =0{Asnjë transaksion} one{{count} transaksion} other{{count} transaksione}}"
}
```

**Romanian (`app_ro.arb`) — 3-form (`one`, `few`, `other` with `de`, plus explicit `=0` override):**
```json
{
  "transactionCount": "{count, plural, =0{Nicio tranzacție} one{{count} tranzacție} few{{count} tranzacții} other{{count} de tranzacții}}"
}
```

**Greek (`app_el.arb`) — 2-form (`one`, `other`):**
```json
{
  "transactionCount": "{count, plural, =0{Καμία συναλλαγή} one{{count} συναλλαγή} other{{count} συναλλαγές}}"
}
```

### 2.4 Grammar & Inflection Guidelines (Avoiding Brittle Concatenation)

Slavic languages (`sr`, `hr`, `bs`, `sl`), Greek (`el`), Albanian (`sq`), and Romanian (`ro`) inflect nouns, adjectives, and articles by **grammatical case** (up to 7 cases in Serbian/Croatian/Bosnian) and **grammatical gender** (masculine, feminine, neuter).

1. **Never concatenate fragments in Dart.** Do not write `'${l10n.spent} $amount ${l10n.inWord} $category'`. Always define a single complete ICU sentence with named placeholders:
   - Good: `"spentInCategory": "Spent {amount} on {category}"` -> `sr_Latn`: `"Potrošeno {amount} na: {category}"` (colon isolates arbitrary user-defined category names so they do not require accusative/locative inflection).
2. **Isolate user-entered nouns (account names, categories, merchants) with neutral punctuation or appositives** (e.g., `Kategorija: {category}` or `Račun „{account}“`) whenever a sentence would otherwise force grammatical case inflection onto an uninflectable user string.
3. **Never reuse a single noun key for both standalone labels and mid-sentence slots.** A standalone nominative tab label (`Budžet`) cannot be spliced after a preposition requiring locative (`u budžetu`). Create distinct keys with clear `@description` context.
4. **Place `{count}` inside every numeric plural branch (`one`, `two`, `few`, `other`)** rather than prepending `'$count ' + l10n.items(count)` — languages like Romanian (`{count} de tranzacții`) require full control over placement. Numberless empty-state `=0` branches (e.g., `=0{No transactions}` / `=0{Nema transakcija}`) intentionally omit `{count}`.
5. **Prefer gender-neutral phrasing** for status messages (e.g., passive/impersonal `Sačuvano` / `Transakcija je dodata` instead of gendered past participles referring to the user).

---

## 3. Regional Currency, Number & Date/Time Conventions

### 3.1 Currency & Number Formatting Matrix

All Balkan locales use the **comma (`,`)** as decimal separator and place the **currency symbol/code after the amount** separated by a non-breaking space (`\u00A0`). Standard English locales (`en`, `en_US`, `en_GB`, `en_AU`, `en_CA`, `en_IE`, `en_NZ`) use **dot (`.`)** decimal and **comma (`,`)** grouping, **except `en_ZA`** (South Africa), which uses `,` decimal and `\u00A0` grouping in `intl 0.20.3`.

| Currency (ISO 4217) | Primary Region(s) | Primary Locale(s) | Decimal Sep | Thousands Sep | Symbol / Placement | Formatted Example (`1234.56`) | Notes |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `RSD` | Serbia | `sr-Latn`, `sr-Cyrl` (`sr`) | `,` | `.` | Suffix + NBSP (`RSD` / `РСД`) | `1.234,56\u00A0RSD` (`sr_Latn`)<br>`1.234,56\u00A0РСД` (`sr`) | 2 decimal places (`para`); allow compact 0-decimal display in charts when `.00`. |
| `EUR` | Croatia, Slovenia, Montenegro, Greece, Kosovo, Bulgaria (from 2026) | `hr`, `sl`, `sr-Latn-ME`, `el`, `sq-XK`, `bg` | `,` | `.` (`hr`/`sl`/`sr`/`el`)<br>NBSP `\u00A0` (`bg`/`sq`) | Suffix + NBSP (`€`) in Balkans; prefix (`€`) in `en` | `1.234,56\u00A0€` (`hr`/`sl`/`el`)<br>`1\u00A0234,56\u00A0€` (`bg`)<br>`€1,234.56` (`en`) | Widely held secondary/savings currency across the entire Balkan region. |
| `BAM` | Bosnia & Herzegovina | `bs`, `sr-Latn-BA`, `hr-BA` | `,` | `.` | Suffix + NBSP (`KM` / `КМ`) | `1.234,56\u00A0KM` | Convertible Mark; locally displayed as `KM` (ISO code `BAM`). |
| `MKD` | North Macedonia | `mk` | `,` | `.` | Suffix + NBSP (`ден` / `MKD`) | `1.234,56\u00A0ден` | Macedonian Denar. |
| `BGN` | Bulgaria (legacy / historical) | `bg` | `,` | NBSP (`\u00A0`) | Suffix + NBSP (`лв.` / `BGN`) | `1\u00A0234,56\u00A0лв.` | **Eurozone Transition Note:** Bulgaria adopted `EUR` on **2026-01-01**, and CLDR 48 / `intl 0.20.3` already defaults `bg` to `EUR`. Erwin defaults new `bg` accounts to `EUR` while retaining `BGN` display formatting for historical ledger records and fallback. |
| `ALL` | Albania | `sq` (`sq-AL`) | `,` | NBSP (`\u00A0`) | Suffix + NBSP (`Lek` / `ALL`) | `1\u00A0234,56\u00A0Lek` | Albanian Lek (`sq-XK` defaults to `EUR` via `regionCode: XK`). |
| `RON` | Romania | `ro` | `,` | `.` | Suffix + NBSP (`RON` / `lei`) | `1.234,56\u00A0RON` | Romanian Leu. |
| `USD` / `GBP` | English reference | `en`, `en-US`, `en-GB` | `.` | `,` | Prefix, no space (`$`, `£`) | `$1,234.56` / `£1,234.56` | Reference formatting for `en` (note `en_ZA` uses `,` decimal and `\u00A0` grouping if regional `en_*` is preserved). |

#### Reproducible `FormatService` Rules (`#20`)

1. **English prefix-code spacing:** In `intl 0.20.3`, `en`'s `CURRENCY_PATTERN` is `\u00A4#,##0.00` (no space). Calling `NumberFormat.currency(locale: 'en', name: 'RSD', symbol: 'RSD')` renders `RSD1,234.56` (no space). To produce readable `RSD\u00A01,234.56` (`RSD 1,234.56`) for multi-letter alphabetic codes (`RSD`, `BAM`, `MKD`, `BGN`, `ALL`, `RON`) under `en`, `FormatService` **must** pass a trailing NBSP in `symbol` (e.g., `symbol: 'RSD\u00A0'`) or use `customPattern: '\u00A4\u00A0#,##0.00'`. Single-glyph prefix symbols (`€`, `$`, `£`) remain unspaced (`€1,234.56`).
2. **Non-breaking space for suffix symbols:** Always use NBSP (`\u00A0`) before suffix symbols/codes (`1.234,56\u00A0RSD`, `1.234,56\u00A0€`) so Flutter never wraps the currency symbol onto an orphan line.
3. **Unicode minus sign in `hr` and `sl`:** In `intl 0.20.3`, `hr` and `sl` set `MINUS_SIGN: '\u2212'` (Unicode minus `−`, not ASCII `-`). Negative amount tests and parsers for `hr` and `sl` must expect/accept `\u2212`.
4. **English regional locale caveat:** Either map `en` UI formatting strictly to `'en_US'` / `'en_GB'` (avoiding `en_ZA`'s comma decimal) or explicitly document and test `en_ZA` separately if arbitrary `en_*` OS regions are passed to `intl`.
5. **Tabular numerals:** Apply `FontFeature.tabularFigures()` on numeric columns and ledger rows so `,` and `.` align vertically.

### 3.2 Date & Time Formatting Matrix (Native CLDR 48 vs Erwin Policy)

Exact native `intl 0.20.3` / CLDR 48 skeleton output is listed separately from Erwin's compact tabular and clock policies so automated assertions never fail on invisible Unicode spaces (`U+202F` narrow no-break space):

| Locale | Exact `intl 0.20.3` `yMd` Skeleton (CLDR 48) | Exact `intl 0.20.3` `jm` Skeleton (CLDR 48) | Erwin Compact Tabular Date Policy | Erwin Default Clock Policy |
| --- | --- | --- | --- | --- |
| `en` (`en_US`) | `M/d/y` (`12/12/2026`) | `h:mm\u202fa` (`2:30\u202fPM`) | `MM/dd/yyyy` | 12h (`h:mm\u202fa`), or 24h if OS `alwaysUse24HourFormat == true` |
| `en_GB` | `dd/MM/y` (`12/12/2026`) | `HH:mm` (`14:30`) | `dd/MM/yyyy` | 24h (`HH:mm`) |
| `sr`, `sr_Latn` | `d. M. y.` (`12. 12. 2026.`) | `HH:mm` (`14:30`) | `dd.MM.yyyy.` (trailing dot) | **24h** (`HH:mm`) |
| `hr` | `dd. MM. y.` (`12. 12. 2026.`) | `HH:mm` (`14:30`) | `dd.MM.yyyy.` (trailing dot) | **24h** (`HH:mm`) |
| `bs` | `d. M. y.` (`12. 12. 2026.`) | `HH:mm` (`14:30`) | `dd.MM.yyyy.` (trailing dot) | **24h** (`HH:mm`) |
| `sl` | `d. M. y` (`12. 12. 2026`) | `HH:mm` (`14:30`) | `dd.MM.yyyy` (CLDR omits trailing dot) | **24h** (`HH:mm`) |
| `mk` | `d.M.y\u202f'г'.` (`12.12.2026\u202fг.`) | `HH:mm` (`14:30`) | `dd.MM.yyyy` | **24h** (`HH:mm`) |
| `bg` | `d.MM.y\u202f'г'.` (`12.12.2026\u202fг.`) | `HH:mm 'ч'.` (`14:30 ч.`) | `dd.MM.yyyy` | **24h** (`HH:mm`) |
| `sq` | `d.M.y` (`12.12.2026`) | `h:mm\u202fa` (`2:30\u202fMD`) | `dd.MM.yyyy` | **24h** (`HH:mm`) |
| `ro` | `dd.MM.y` (`12.12.2026`) | `HH:mm` (`14:30`) | `dd.MM.yyyy` | **24h** (`HH:mm`) |
| `el` | `d/M/y` (`12/12/2026`) | `h:mm\u202fa` (`2:30\u202fμ.μ.`) | `dd/MM/yyyy` | **24h** (`HH:mm`) |

#### Hour-Cycle Precedence Policy

`MediaQuery.alwaysUse24HourFormatOf(context)` reliably signals `true` when the OS forces 24-hour time, **but `false` is NOT a portable explicit "force 12-hour" signal** across Android, iOS, macOS, Linux, Windows, and Flutter widget tests (desktop and test harnesses commonly report `false` even on 24h locales). Therefore, `FormatService` applies this exact precedence:

1. **Explicit in-app user setting (if configured):** `24h` -> `DateFormat.Hm(intlLocale)` (`HH:mm`); `12h` -> explicit `DateFormat('h:mm\u202fa', intlLocale)` (or `DateFormat.jm(intlLocale)` when the locale's `jm` is 12h).
2. **OS 24-hour override:** If `MediaQuery.alwaysUse24HourFormatOf(context) == true`, force `HH:mm` (`DateFormat.Hm(intlLocale)`).
3. **Locale default (when `alwaysUse24HourFormat == false` and no user override is set):**
   - All Balkan locales (`sr`, `sr_Latn`, `hr`, `bs`, `sl`, `mk`, `bg`, `sq`, `ro`, `el`) and `en_GB` -> **24h** (`DateFormat.Hm(intlLocale)`, `HH:mm`).
   - `en` / `en_US` -> **12h** (`DateFormat.jm(intlLocale)`, `h:mm\u202fa`).

---

## 4. Unicode Search Normalization & Script Transliteration Rules

Balkan users routinely search financial records (merchants, categories, notes, accounts) without diacritics (e.g., `cevapi` for `ćevapi`, `djordje` or `dorde` for `Đorđe`) and frequently mix **Latin** and **Cyrillic** scripts across bank statements, receipts, and manual entries.

**Cross-Script Policy:** Cross-script Cyrillic <-> Latin search normalization is **enabled by default across all locales** (not gated by the active UI locale), because users viewing Erwin in `en` or `sr-Latn` routinely import Serbian/Macedonian/Bulgarian Cyrillic bank statements and search them in Latin (and vice versa).

### 4.1 Deterministic Normalization Pipeline & Matching Predicate

Apply the following **pure, deterministic, cross-platform** pipeline (no platform-specific ICU C-library dependency) to produce normalized search forms:

- **Step 0 — Canonical Composition (NFC) / Combining-Sequence Normalization (BEFORE Transliteration):**
  - Normalize input to Unicode **NFC** (or fold Cyrillic combining sequences explicitly: `к` + `U+0301` -> `ќ`, `г` + `U+0301` -> `ѓ`, `и` + `U+0306` -> `й`, `е` + `U+0300` -> `ѐ`, `и` + `U+0300` -> `ѝ`, plus Latin combining marks) so macOS/iOS NFD text maps identically to precomposed NFC text before Step 3 runs.
- **Step 1 — Trim & Collapse Whitespace:** Collapse runs of Unicode whitespace (`\s+`) to a single ASCII space (`' '`) and trim leading/trailing spaces.
- **Step 2 — Case Fold:** Lowercase (`toLowerCase()`) and normalize Greek final sigma `ς` (`U+03C2`) -> `σ` (`U+03C3`).
- **Step 3 — Cyrillic -> Search-Normalized Latin Transliteration:** Map Serbian, Macedonian, and Bulgarian Cyrillic characters to canonical ASCII Latin (see §4.2). Both target and query pass through this step, so Latin queries match Cyrillic targets and Cyrillic queries match Latin targets symmetrically.
- **Step 4 — Non-Decomposing Letter Replacements:**
  - Primary form: `đ` (`U+0111`) -> `dj`.
  - **Required uniform alternate form (`đ -> d`):** If the input contains `đ` (or Cyrillic `ђ`), also emit **one** uniform alternate string where every `đ`/`ђ` is mapped to `d` (e.g., `Đorđe Petrović` -> primary `djordje petrovic`, alternate `dorde petrovic`). Uniform replacement runs in $O(n)$ with zero combinatorial blowup.
  - **Required Bulgarian digraph alternate form:** If the input contains Cyrillic `ж`, `ч`, `ш`, or `щ`, emit **one** uniform alternate string using English-style digraphs (`ж->zh`, `ч->ch`, `ш->sh`, `щ->sht`) alongside the primary Serbian-compatible form (`ж->z`, `ч->c`, `ш->s`, `щ->st`).
- **Step 5 — NFKD Decomposition & Combining-Mark Stripping:**
  - Decompose via **NFKD** (or pure-Dart canonical map) and strip all Unicode non-spacing combining marks (`\p{Mn}`, e.g. `U+0300..U+036F`, `U+0483..U+0489`).
  - Resulting folds:
    - **Serbian / Croatian / Bosnian / Slovenian:** `č/ć -> c`, `ž -> z`, `š -> s`, `đ -> dj` (plus uniform alternate `d`), `dž -> dz`
    - **Romanian:** `ă/â -> a`, `î -> i`, `ș/ş -> s`, `ț/ţ -> t` (handles both modern comma-below `U+0219`/`U+021B` and legacy cedilla `U+015F`/`U+0163`)
    - **Albanian:** `ç -> c`, `ë -> e`
    - **Greek:** strip monotonic `tonos` and `dialytika` (`ά -> α`, `έ -> ε`, `ή -> η`, `ί/ϊ/ΐ -> ι`, `ό -> ο`, `ύ/ϋ/ΰ -> υ`, `ώ -> ω`) and fold final sigma (`ς -> σ`).
- **Step 6 — Multi-Token Matching Predicate:**
  - Let `targetForms` be the non-empty set of normalized strings generated for `input` (`{primary}` plus any uniform alternate from Step 4).
  - Split the normalized `query` (primary form) on `' '` into non-empty tokens `q_1, q_2, ..., q_k` (an empty/whitespace-only query matches everything or returns no filter).
  - **Match predicate:** `matches(input, query)` is `true` **iff** for **every** query token `q_i`, there exists **at least one** `t` in `targetForms` such that `t.contains(q_i)`.

### 4.2 Cyrillic -> Search-Normalized ASCII Table

> **Search vs Prospective Display Transliteration:** The mapping below is designed strictly for **search indexing and query matching**. Do **not** reuse a greedy reverse Latin -> Cyrillic digraph map (`lj/nj/dj -> љ/њ/ђ`) for UI display text: Serbian reverse transliteration is not lossless without a dictionary (e.g., `injekcija` is `инјекција`, not `ињекција`; `nadživeti` is `надживети`, not `наџивети`).

| Script | Primary Search-Normalized ASCII Mapping | Uniform Alternate Form (Step 4) |
| --- | --- | --- |
| **Serbian (30 letters)** | `а->a`, `б->b`, `в->v`, `г->g`, `д->d`, `ђ->dj`, `е->e`, `ж->z`, `з->z`, `и->i`, `ј->j`, `к->k`, `л->l`, `љ->lj`, `м->m`, `н->n`, `њ->nj`, `о->o`, `п->p`, `р->r`, `с->s`, `т->t`, `ћ->c`, `у->u`, `ф->f`, `х->h`, `ц->c`, `ч->c`, `џ->dz`, `ш->s` | `ђ -> d` (matches `đ -> d`) |
| **Macedonian Additions** | `ѓ->gj`, `ѕ->dz`, `ќ->kj` (plus shared `љ->lj`, `њ->nj`, `џ->dz`, `ј->j`; `ѐ->e`, `ѝ->i` via Step 5) | `ѓ -> g`, `ќ -> k` |
| **Bulgarian Additions** | `й->y`, `щ->st`, `ъ->a`, `ь->""`, `ю->yu`, `я->ya` (plus shared `ж->z`, `ч->c`, `ш->s`) | `ж->zh`, `ч->ch`, `ш->sh`, `щ->sht` |

### 4.3 Search Normalization & Cross-Script Test Vectors (19 Cases)

Every implementation of Erwin's search normalizer **must** pass all **19** deterministic test vectors below:

| # | Indexed Target (`input`) | User Query (`query`) | Normalized `targetForms` (Primary / Alternate) | Normalized Query Tokens | `expectedMatch` | Coverage |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | `Kafa i kroasan` | `kafa` | `["kafa i kroasan"]` | `["kafa"]` | `true` | Case folding + substring |
| 2 | `Кафа и кроасан` | `kafa` | `["kafa i kroasan"]` | `["kafa"]` | `true` | Serbian Cyrillic target, Latin query |
| 3 | `Kafa i kroasan` | `кафа` | `["kafa i kroasan"]` | `["kafa"]` | `true` | Latin target, Serbian Cyrillic query |
| 4 | `Ćevapi kod Žike` | `cevapi` | `["cevapi kod zike"]` | `["cevapi"]` | `true` | Diacritic folding (`ć -> c`, `ž -> z`) |
| 5 | `Ћевапи код Жике` | `ćevapi` | `["cevapi kod zike"]` | `["cevapi"]` | `true` | Cyrillic target, diacritic Latin query |
| 6 | `Ćevapi kod Žike` | `ћевапи` | `["cevapi kod zike"]` | `["cevapi"]` | `true` | Diacritic Latin target, Cyrillic query |
| 7 | `Đorđe Petrović` | `djordje` | `["djordje petrovic", "dorde petrovic"]` | `["djordje"]` | `true` | `đ -> dj` primary form |
| 8 | `Đorđe Petrović` | `dorde` | `["djordje petrovic", "dorde petrovic"]` | `["dorde"]` | `true` | Uniform `đ -> d` alternate form |
| 9 | `Љубљана Џез Фестивал` | `ljubljana dzez` | `["ljubljana dzez festival"]` | `["ljubljana", "dzez"]` | `true` | Serbian digraphs (`љ -> lj`, `џ -> dz`) |
| 10 | `Piață și brutărie` | `piata si brutarie` | `["piata si brutarie"]` | `["piata", "si", "brutarie"]` | `true` | Romanian comma-below & breve (`ă/ț/ș`) |
| 11 | `Piaţă şi brutărie` | `piata si` | `["piata si brutarie"]` | `["piata", "si"]` | `true` | Romanian legacy cedilla (`ţ/ş`) |
| 12 | `Çaj dhe ëmbëlsirë` | `caj embelsire` | `["caj dhe embelsire"]` | `["caj", "embelsire"]` | `true` | Albanian (`ç -> c`, `ë -> e`) + multi-token AND match (Step 6) |
| 13 | `Φούρνος Αθήνας` | `φουρνος αθηνας` | `["φουρνοσ αθηνασ"]` | `["φουρνοσ", "αθηνασ"]` | `true` | Greek tonos stripping + final sigma (`ς -> σ`) |
| 14 | `Македонска кујна` | `kujna` | `["makedonska kujna"]` | `["kujna"]` | `true` | Macedonian Cyrillic -> Latin search |
| 15 | `Ѓорче ѕвезда ќерка` | `gjorce dzvezda kjerka` | `["gjorce dzvezda kjerka", "gorce dzvezda kerka"]` | `["gjorce", "dzvezda", "kjerka"]` | `true` | Macedonian-specific letters (`ѓ`, `ѕ`, `ќ`) |
| 16 | `к\u0301ерка` (NFD `к` + `U+0301`) | `kjerka` | `["kjerka", "kerka"]` | `["kjerka"]` | `true` | Step 0 NFC canonical equivalence (`к` + `U+0301` == `ќ` -> `kj`) |
| 17 | `Щастлив юли ябълка` | `shtastliv yuli yabalka` | `["stastliv yuli yabalka", "shtastliv yuli yabalka"]` | `["shtastliv", "yuli", "yabalka"]` | `true` | Bulgarian-specific letters (`щ`, `ю`, `я`, `ъ`) + alternate `щ->sht` |
| 18 | `Шоколад и чай` | `shokolad chay` | `["sokolad i cay", "shokolad i chay"]` | `["shokolad", "chay"]` | `true` | Bulgarian dual-token (`ш->sh/s`, `ч->ch/c`, `й->y`) |
| 19 | `Ćevapi kod Žike` | `burek` | `["cevapi kod zike"]` | `["burek"]` | `false` | Negative non-match control |

---

## 5. Phased Incremental Rollout Plan & Automated QA Gate

### 5.1 Rollout Policy (Zero Unverified Bulk Machine Translations)

**Hard Policy:** Erwin **never** ships unverified, bulk machine-translated ARB files and **never** lists a locale in the in-app language picker until every automated QA check and native/owner linguistic review passes. Shipping a broken or half-translated locale is worse than cleanly falling back to `en`.

### 5.2 Phase A (`#20`) — Foundation & First Verified Balkan Packs

- **Shipped ARB Bundles:**
  1. `app_en.arb` — English canonical source (`Locale('en')`, 100% key coverage).
  2. `app_sr.arb` — Verified Serbian **Cyrillic** base bundle (required by `gen_l10n_types.dart` whenever `app_sr_Latn.arb` exists; exposed in UI as `Српски (ћирилица)` / `sr-Cyrl`, mapped internally to `Locale('sr')` and `intlLocale: 'sr'`).
  3. `app_sr_Latn.arb` — Verified Serbian **Latin** bundle (exposed in UI as `Srpski (latinica)` / `sr-Latn`, mapped to `Locale.fromSubtags(languageCode: 'sr', scriptCode: 'Latn')` and `intlLocale: 'sr_Latn'`).
  4. *(Optional in Phase A only if explicitly owner-reviewed)*: `hr` / `bs` — otherwise deferred to Phase B Wave 1.
- **Core Infrastructure Delivered in `#20`:**
  - `app/lib/l10n/` ARB setup + `l10n.yaml` + `package:material_ui/material_ui.dart` & `flutter_localizations` + `intl`.
  - `FormatService` (`app/lib/core/l10n/format_service.dart`) handling currency (`RSD`, `EUR`), decimal/thousands, percentage, and date/time formatting with reproducible prefix/suffix spacing (§3.1–§3.2).
  - Reactive locale switching in `ErwinApp` with persisted preference, separate `{uiLocale, intlLocale, regionCode}` resolution, and clean fallback to `en` for all unshipped locales (§1.2).
  - Automated ARB key-parity, placeholder-parity, and ICU rendered-output tests in `app/test/`.

### 5.3 Phase B (`#39` and follow-up small PRs) — Prioritized Regional Packs

Add **strictly one verified pack at a time** (or at most 2–3 closely related owner-reviewed packs per PR, splitting larger waves into separate PRs):

1. **Wave 1 (Ex-YU Latin & Script/Region Aliases):** `hr` (Croatian), `bs` (Bosnian), plus verified Montenegrin (`cnr` / `sr-ME` -> `sr-Latn` / `sr-Cyrl` with `regionCode: ME` -> `EUR`) and Bosnian Cyrillic (`bs-Cyrl` -> `sr` with `regionCode: BA` -> `BAM`) routing.
2. **Wave 2 (4-Form Slavic & South Cyrillic):** `sl` (Slovenian — validates 4-form `one/two/few/other` pluralization and Unicode minus `\u2212`), `mk` (Macedonian), `bg` (Bulgarian — validates NBSP grouping, `EUR` default, and legacy `BGN` formatting).
3. **Wave 3 (Non-Slavic Balkan):** `sq` (Albanian — with `sq-XK -> EUR` vs `sq-AL -> ALL`), `ro` (Romanian — validates `one/few/other` with `de` and `0` -> `few` vs `=0` override), `el` (Greek — validates Greek typography and tonos/final-sigma search folding).

### 5.4 Automated QA Gate Checklist (Mandatory Before Marking Any Locale Supported)

A locale pack may only be added to `ErwinApp.supportedLocales` and the Profile language picker once **all** of the following pass in CI (`./factory/checks.sh`):

- [ ] **100% ARB Key Parity:** Automated test verifies the locale's ARB file contains every key present in `app_en.arb` with zero missing keys, zero empty values, and zero untranslated placeholder markers.
- [ ] **Zero Placeholder Mismatches:** Every `{placeholder}` name and type in the translated string matches `app_en.arb` metadata (`@key.placeholders`) exactly.
- [ ] **ICU Syntax & Rendered-Output Plural Assertions:** `flutter gen-l10n` succeeds with zero warnings/errors, and unit tests **assert the exact rendered string / selected plural form** across boundary counts (`0, 1, 2, 3, 4, 5, 11, 12, 14, 19, 20, 21, 22, 100, 101, 102, 103, 104, 111`) for the locale's CLDR rule (never merely calling getters without asserting output).
- [ ] **`FormatService` Unit Tests:** Exact string assertions for currency (`RSD`, `EUR`, and the locale's local currency), decimal separator, thousands separator (`.` vs `\u00A0` vs `,`), negative sign (`-` vs `\u2212` for `hr`/`sl`), trailing-dot date format, U+202F native skeleton handling, and hour-cycle precedence (§3.2).
- [ ] **Unicode Search Normalization Tests:** All applicable test vectors from §4.3 (19 vectors including NFC/NFD equivalence, diacritics, uniform alternates, multi-token matching, and cross-script Cyrillic/Latin/Greek) pass.
- [ ] **Layout Overflow Widget Tests (String Expansion Resilience):** Slavic, Greek, Romanian, and German-length UI copy expands **30–40%** over English. Widget smoke tests render the navigation shell and key screens in the new locale at:
  - **Standard mobile:** `390dp` width × `1.3x` `TextScaler.linear(1.3)`
  - **Narrow mobile:** `360dp` width × `1.3x` `TextScaler.linear(1.3)`
  - Assertion: **zero** `RenderFlex overflowed` errors and zero clipped primary CTA labels.
- [ ] **Linguistic Review Sign-Off:** Native speaker or project owner has reviewed the ARB diff (no unreviewed machine-translation dumps).
