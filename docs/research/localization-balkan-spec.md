# English & Balkan Localization, Formatting, and Unicode Search Specification

**Issue:** `#13`  
**Status:** Approved Research Specification (feeds `#20` Phase A and `#39` Phase B)  
**Verified Against:** Flutter `3.50.3` (`flutter_localizations`), Dart `3.14.3`, `intl 0.20.3` (CLDR `48.0`)

---

## 1. Target Locale & Script Inventory (BCP-47 + Flutter/CLDR Support Matrix)

Erwin targets **English** as the canonical source locale (`en`) plus **Balkan languages and scripts** across Latin, Cyrillic, and Greek writing systems. Every supported tag below was checked directly against Flutter `3.50.3` (`GlobalMaterialLocalizations`, `GlobalCupertinoLocalizations`, `GlobalWidgetsLocalizations`) and `intl 0.20.3` (`plural_rules.dart`, `number_symbols_data.dart`, `date_time_patterns.dart`).

### 1.1 Support Matrix

| Language / Script | BCP-47 Tag | Flutter `Locale` / ARB Suffix | `flutter_localizations` Native Support | `intl 0.20.3` (CLDR 48) Support | Script | Notes |
| --- | --- | --- | --- | --- | --- | --- |
| English (Baseline) | `en` | `Locale('en')` / `en` | Yes (`en`, plus `en_AU/CA/GB/IE/IN/NZ/SG/ZA`) | Yes (`en`, `en_US`, `en_GB`, …) | Latin | Canonical source ARB (`app_en.arb`). |
| Serbian (Latin) | `sr-Latn` | `Locale.fromSubtags(languageCode: 'sr', scriptCode: 'Latn')` / `sr_Latn` | Yes (`MaterialLocalizationSrLatn`, `material_sr_Latn.arb`) | Yes (`sr_Latn` symbols & date patterns; `sr` plural rule) | Latin | Preferred default for Serbian Latin users (`sr-Latn-RS`, `sr-Latn-BA`, `sr-Latn-ME`). |
| Serbian (Cyrillic) | `sr-Cyrl` (`sr`) | `Locale.fromSubtags(languageCode: 'sr', scriptCode: 'Cyrl')` / `sr_Cyrl` (or `sr`) | Yes (`MaterialLocalizationSr` & `MaterialLocalizationSrCyrl`; bare `sr` defaults to **Cyrillic**) | Partial key mapping: `sr` exists (Cyrillic); `sr_Cyrl` key is **absent** in `numberFormatSymbols` & `dateTimePatternMap` | Cyrillic | `FormatService` **must** normalize `sr_Cyrl` -> `'sr'` when calling `NumberFormat` / `DateFormat` so `intl` does not throw or fall back to `en`. |
| Croatian | `hr` | `Locale('hr')` / `hr` | Yes (`MaterialLocalizationHr`) | Yes (`hr`) | Latin | Eurozone (`EUR`). |
| Bosnian | `bs` | `Locale('bs')` / `bs` | Yes (`MaterialLocalizationBs`) | Yes (`bs`) | Latin (primary) | `bs-Latn` is default; `bs-Cyrl` falls back to `sr-Cyrl` -> `sr` -> `en`. |
| Montenegrin | `sr-ME` / `cnr` | Mapped via fallback (not a native Flutter locale) | **No** for `cnr` (`GlobalMaterialLocalizations`, `GlobalCupertinoLocalizations`, and `GlobalWidgetsLocalizations` have zero `cnr` entries). `sr_Latn_ME` / `sr_Cyrl_ME` resolve natively via `sr_Latn` / `sr_Cyrl`. | **No** for `cnr` (absent from `plural_rules.dart`, `number_symbols_data.dart`, and `date_time_patterns.dart`). | Latin / Cyrillic | Never list `cnr` directly in `MaterialApp.supportedLocales` without custom delegates. Resolve `cnr` / `cnr-Latn` / `sr-Latn-ME` -> `sr-Latn` and `cnr-Cyrl` / `sr-Cyrl-ME` -> `sr-Cyrl`. Default currency for region `ME` is `EUR`. |
| Slovenian | `sl` | `Locale('sl')` / `sl` | Yes (`MaterialLocalizationSl`) | Yes (`sl`) | Latin | 4-form Slavic plural rule; Eurozone (`EUR`). |
| Macedonian | `mk` | `Locale('mk')` / `mk` | Yes (`MaterialLocalizationMk`) | Yes (`mk`) | Cyrillic | 2-form plural rule with modulo-10 `one` (`1, 21, 31…`). |
| Bulgarian | `bg` | `Locale('bg')` / `bg` | Yes (`MaterialLocalizationBg`) | Yes (`bg`) | Cyrillic | NBSP thousands separator; CLDR 48 default currency is `EUR` (see §3.1). |
| Albanian | `sq` | `Locale('sq')` / `sq` | Yes (`MaterialLocalizationSq`) | Yes (`sq`) | Latin | NBSP thousands separator; `ALL` in `AL`, `EUR` in `XK`/`ME`. |
| Romanian | `ro` | `Locale('ro')` / `ro` | Yes (`MaterialLocalizationRo`) | Yes (`ro`) | Latin | 3-form plural rule (`one` / `few` / `other` with `de` preposition). |
| Greek | `el` | `Locale('el')` / `el` | Yes (`MaterialLocalizationEl`) | Yes (`el`) | Greek | Monotonic Greek (`tonos`); Eurozone (`EUR`). |

### 1.2 Explicit Locale Fallback Chains

Erwin's `localeListResolutionCallback` must resolve user-selected or OS-reported locales deterministically and never throw on unrecognized tags or script subtags:

| Incoming OS / User Tag | Resolution & Fallback Chain | Resulting UI ARB | Resulting `intl` Formatting Locale |
| --- | --- | --- | --- |
| `en`, `en-US`, `en-GB`, `en-*` | `en-*` -> `en` | `en` | Preserve region (`en_GB`, `en_US`) if in `intl`, else `en` |
| `sr-Latn`, `sr-Latn-RS`, `sr-Latn-BA` | `sr-Latn-*` -> `sr-Latn` -> `en` | `sr_Latn` | `sr_Latn` |
| `sr-Cyrl`, `sr-Cyrl-RS`, `sr-Cyrl-BA`, `sr`, `sr-RS` | `sr-Cyrl-*` -> `sr-Cyrl` -> `sr` -> `en` | `sr_Cyrl` (or `sr`) | `sr` (Cyrillic) |
| `sr-Latn-ME`, `sr-ME` (defaulting to Latin for ME UI unless `Cyrl` is set) | `sr-Latn-ME` -> `sr-Latn` -> `en` | `sr_Latn` | `sr_Latn` (with `EUR` default for region `ME`) |
| `sr-Cyrl-ME` | `sr-Cyrl-ME` -> `sr-Cyrl` -> `sr` -> `en` | `sr_Cyrl` | `sr` (with `EUR` default for region `ME`) |
| `cnr`, `cnr-Latn`, `cnr-ME` | `cnr` -> `sr-Latn` -> `en` | `sr_Latn` | `sr_Latn` (with `EUR` default for region `ME`) |
| `cnr-Cyrl`, `cnr-Cyrl-ME` | `cnr-Cyrl` -> `sr-Cyrl` -> `sr` -> `en` | `sr_Cyrl` | `sr` (with `EUR` default for region `ME`) |
| `hr`, `hr-HR`, `hr-BA` | `hr-*` -> `hr` -> `en` | `hr` | `hr` |
| `bs`, `bs-Latn`, `bs-BA` | `bs-*` -> `bs` -> `en` | `bs` | `bs` |
| `bs-Cyrl`, `bs-Cyrl-BA` | `bs-Cyrl` -> `sr-Cyrl` -> `sr` -> `en` | `sr_Cyrl` | `sr` |
| `sl`, `sl-SI` | `sl-*` -> `sl` -> `en` | `sl` | `sl` |
| `mk`, `mk-MK` | `mk-*` -> `mk` -> `en` | `mk` | `mk` |
| `bg`, `bg-BG` | `bg-*` -> `bg` -> `en` | `bg` | `bg` |
| `sq`, `sq-AL`, `sq-XK`, `sq-MK` | `sq-*` -> `sq` -> `en` | `sq` | `sq` |
| `ro`, `ro-RO`, `ro-MD` | `ro-*` -> `ro` -> `en` | `ro` | `ro` |
| `el`, `el-GR`, `el-CY` | `el-*` -> `el` -> `en` | `el` | `el` |
| Any unshipped or unsupported locale | `<unshipped>` -> `en` | `en` | `en` |

> **Important Rule for Phased Rollout:** Until a Phase B pack (for example `hr` or `sl`) is verified and shipped, its chain terminates cleanly at `en` — never silently fall back `hr` -> `sr-Latn` or `mk` -> `bg` without explicit user selection, as cross-language substitution produces culturally jarring terminology. The sole intentional language-code alias is Montenegrin (`cnr` -> `sr-Latn` / `sr-Cyrl`) because `flutter_localizations` and `intl` do not ship `cnr`.

---

## 2. ICU Pluralization & Grammar Guidelines (ARB)

All pluralized strings in Erwin's ARB files **must** use valid ICU MessageFormat syntax (`{count, plural, ...}`) verified by Flutter's `gen-l10n` tool and automated unit tests.

### 2.1 Exact CLDR / `intl 0.20.3` Plural Categories

Let `n` = absolute value of the number, `i` = integer digits, `v` = count of visible fraction digits, `f` = visible fractional digits.

| Locale(s) | `intl` Rule | Categories | Exact Integer Condition (`v == 0`) | Example Counts |
| --- | --- | --- | --- | --- |
| `en` | `_ast_rule` | `one`, `other` | `one`: `i == 1` | `one`: 1; `other`: 0, 2–999 |
| `sr`, `hr`, `bs` | `_bs_rule` | `one`, `few`, `other` | `one`: `i % 10 == 1 && i % 100 != 11`<br>`few`: `i % 10 in 2..4 && i % 100 not in 12..14`<br>`other`: all remaining | `one`: 1, 21, 31, 101<br>`few`: 2, 3, 4, 22, 23, 24<br>`other`: 0, 5–20, 25–30, 111–114 |
| `sl` | `_sl_rule` | `one`, `two`, `few`, `other` | `one`: `i % 100 == 1`<br>`two`: `i % 100 == 2`<br>`few`: `i % 100 in 3..4` (or `v != 0`)<br>`other`: all remaining | `one`: 1, 101, 201<br>`two`: 2, 102, 202<br>`few`: 3, 4, 103, 104, 1.5<br>`other`: 0, 5–100, 105–200 |
| `mk` | `_mk_rule` | `one`, `other` | `one`: `i % 10 == 1 && i % 100 != 11`<br>`other`: all remaining | `one`: 1, 21, 31, 101<br>`other`: 0, 2–20, 11, 22 |
| `bg`, `sq`, `el` | `_af_rule` | `one`, `other` | `one`: `n == 1`<br>`other`: all remaining | `one`: 1; `other`: 0, 2, 21 |
| `ro` | `_mo_rule` | `one`, `few`, `other` | `one`: `i == 1`<br>`few`: `n == 0 \|\| (n != 1 && n % 100 in 1..19)` (or `v != 0`)<br>`other`: `n % 100 == 0` or `n % 100 >= 20` | `one`: 1<br>`few`: 0, 2–19, 101–119<br>`other`: 20–100, 120–199 (requires `de`) |

### 2.2 Concrete ARB Plural Examples

Always include `=0` when zero has a natural empty-state phrase, and always include `other` (required by ICU):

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

**Serbian Latin (`app_sr_Latn.arb`) — 3-form (`one`, `few`, `other`):**
```json
{
  "transactionCount": "{count, plural, =0{Nema transakcija} one{{count} transakcija} few{{count} transakcije} other{{count} transakcija}}"
}
```

**Serbian Cyrillic (`app_sr_Cyrl.arb` / `app_sr.arb`) — 3-form (`one`, `few`, `other`):**
```json
{
  "transactionCount": "{count, plural, =0{Нема трансакција} one{{count} трансакција} few{{count} трансакције} other{{count} трансакција}}"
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

**Romanian (`app_ro.arb`) — 3-form (`one`, `few`, `other` with `de`):**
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

### 2.3 Grammar & Inflection Guidelines (Avoiding Brittle Concatenation)

Slavic languages (`sr`, `hr`, `bs`, `sl`), Greek (`el`), Albanian (`sq`), and Romanian (`ro`) inflect nouns, adjectives, and articles by **grammatical case** (up to 7 cases in Serbian/Croatian/Bosnian) and **grammatical gender** (masculine, feminine, neuter). To prevent ungrammatical UI strings:

1. **Never concatenate fragments in Dart.** Do not write `'${l10n.spent} $amount ${l10n.inWord} $category'`. Word order, prepositions, and noun endings shift across languages. Always define a single complete ICU sentence with named placeholders:
   - Good: `"spentInCategory": "Spent {amount} on {category}"` -> `sr_Latn`: `"Potrošeno {amount} na: {category}"` (colon cleanly isolates an arbitrary user-defined category name so it does not require accusative/locative inflection).
2. **Isolate user-entered nouns (account names, categories, merchants) with neutral punctuation or appositives** (e.g., `Kategorija: {category}` or `Račun „{account}“`) whenever a sentence would otherwise force a specific grammatical case on an uninflectable user string.
3. **Never reuse a single noun key for both standalone labels and mid-sentence slots.** A standalone tab label (`Budžet` — nominative) cannot be spliced after a preposition requiring genitive/locative (`u budžetu`). Create distinct keys with clear `@description` context.
4. **Use `{count}` inside every plural branch** rather than prepending `'$count ' + l10n.items(count)` — languages like Romanian (`{count} de tranzacții`) and empty-state `=0` branches (`Nema transakcija`) require full control over placement.
5. **Prefer gender-neutral phrasing** for user-facing status messages (e.g., passive/impersonal `Sačuvano` / `Transakcija je dodata` instead of gendered past participles referring to the user).

---

## 3. Regional Currency, Number & Date/Time Conventions

### 3.1 Currency & Number Formatting Matrix

All Balkan locales use the **comma (`,`)** as the decimal separator and place the **currency symbol/code after the amount** separated by a non-breaking space (`\u00A0`), whereas English uses the **dot (`.`)** as decimal separator and prefixes the symbol.

| Currency (ISO 4217) | Primary Region(s) | Primary Locale(s) | Decimal Sep | Thousands Sep | Symbol / Placement | Formatted Example (`1234.56`) | Notes |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `RSD` | Serbia | `sr-Latn`, `sr-Cyrl` | `,` | `.` | Suffix + NBSP (`RSD` / `РСД` or `din.` / `дин.`) | `1.234,56 RSD` (`sr-Latn`)<br>`1.234,56 РСД` (`sr-Cyrl`) | Standard 2 decimal places (`para`); allow compact 0-decimal display in tight charts when fractional part is `.00`. |
| `EUR` | Croatia, Slovenia, Montenegro, Greece, Kosovo, Bulgaria (from 2026) | `hr`, `sl`, `sr-Latn-ME`, `el`, `sq-XK`, `bg` | `,` | `.` (`hr`/`sl`/`sr`/`el`)<br>NBSP `\u00A0` (`bg`/`sq`) | Suffix + NBSP (`€`) in Balkans; prefix (`€`) in `en` | `1.234,56 €` (`hr`/`sl`/`el`)<br>`1 234,56 €` (`bg`)<br>`€1,234.56` (`en`) | Most widely held secondary/savings currency across the entire Balkan region. |
| `BAM` | Bosnia & Herzegovina | `bs`, `sr-Latn-BA`, `hr-BA` | `,` | `.` | Suffix + NBSP (`KM` / `КМ`) | `1.234,56 KM` | Convertible Mark; locally displayed as `KM` (ISO code `BAM`). |
| `MKD` | North Macedonia | `mk` | `,` | `.` | Suffix + NBSP (`ден` / `MKD`) | `1.234,56 ден` | Macedonian Denar. |
| `BGN` | Bulgaria (legacy / historical) | `bg` | `,` | NBSP (`\u00A0`) | Suffix + NBSP (`лв.` / `BGN`) | `1 234,56 лв.` | **Eurozone Transition Note:** Bulgaria adopted `EUR` effective **2026-01-01** at the fixed ERM II rate (`1 EUR = 1.95583 BGN`), and CLDR 48 / `intl 0.20.3` already sets `bg` default currency to `EUR`. Erwin defaults new `bg` accounts to `EUR` while retaining full `BGN` formatting and conversion support for historical records and fallback. |
| `ALL` | Albania | `sq` | `,` | NBSP (`\u00A0`) | Suffix + NBSP (`Lek` / `ALL`) | `1 234,56 Lek` | Albanian Lek. |
| `RON` | Romania | `ro` | `,` | `.` | Suffix + NBSP (`RON` / `lei`) | `1.234,56 RON` | Romanian Leu. |
| `USD` / `GBP` | English reference | `en`, `en-US`, `en-GB` | `.` | `,` | Prefix, no space (`$`, `£`) | `$1,234.56` / `£1,234.56` | Reference formatting when user selects `en`. |

**Implementation Notes for `FormatService` (`#20`):**
- Always use `NumberFormat.currency(locale: intlLocale, name: isoCode, symbol: localizedSymbol)` with explicit `isoCode` so formatting a `RSD` transaction while the UI is in `en` renders `RSD 1,234.56` (English separators, explicit currency) and formatting an `EUR` transaction while the UI is in `sr-Latn` renders `1.234,56 €` (Serbian separators, Euro symbol).
- Never use raw ASCII space between amount and suffix currency symbol — always use NBSP (`\u00A0`) so Flutter never wraps `€` or `RSD` onto an orphan second line.
- Use `tabularFigures` (`FontFeature.tabularFigures()`) on numeric columns and ledger rows so `,` and `.` align vertically.

### 3.2 Date & Time Formatting Matrix

| Locale | CLDR 48 Short Date (`yMd`) | Compact Tabular Date | Default Clock | CLDR 48 `jm` Pattern | Example (2026-12-12 14:30) |
| --- | --- | --- | --- | --- | --- |
| `en` (`en_US`) | `M/d/y` | `MM/dd/yyyy` | 12h (OS-configurable) | `h:mm a` | `12/12/2026, 2:30 PM` |
| `en_GB` | `dd/MM/y` | `dd/MM/yyyy` | 24h | `HH:mm` | `12/12/2026, 14:30` |
| `sr-Latn`, `sr-Cyrl` (`sr`) | `d. M. y.` | `dd.MM.yyyy.` | **24h** | `HH:mm` | `12. 12. 2026. 14:30` / `12.12.2026.` |
| `hr` | `dd. MM. y.` | `dd.MM.yyyy.` | **24h** | `HH:mm` | `12. 12. 2026. 14:30` / `12.12.2026.` |
| `bs` | `d. M. y.` | `dd.MM.yyyy.` | **24h** | `HH:mm` | `12. 12. 2026. 14:30` / `12.12.2026.` |
| `sl` | `d. M. y` | `dd.MM.yyyy` (or `dd.MM.yyyy.`) | **24h** | `HH:mm` | `12. 12. 2026 14:30` |
| `mk` | `d.M.y 'г'.` | `dd.MM.yyyy` | **24h** | `HH:mm` | `12.12.2026 г. 14:30` |
| `bg` | `d.MM.y 'г'.` | `dd.MM.yyyy` | **24h** | `HH:mm 'ч'.` | `12.12.2026 г. 14:30 ч.` |
| `sq` | `d.M.y` | `dd.MM.yyyy` | **24h** (note: CLDR `jm` uses `h:mm a`; default to 24h unless OS requests 12h) | `h:mm a` | `12.12.2026 14:30` |
| `ro` | `dd.MM.y` | `dd.MM.yyyy` | **24h** | `HH:mm` | `12.12.2026 14:30` |
| `el` | `d/M/y` | `dd/MM/yyyy` | **24h** (financial default; respect OS `alwaysUse24HourFormat`) | `h:mm a` | `12/12/2026 14:30` |

**Trailing-Dot Convention:**
- In Serbian (`sr-Latn`, `sr-Cyrl`), Croatian (`hr`), and Bosnian (`bs`), ordinal dates carry a **trailing period after the year** (`12.12.2026.` / `12. 12. 2026.`). In Slovenian (`sl`), CLDR omits the trailing dot (`d. M. y`), though `dd.MM.yyyy.` also appears in legacy tabular forms; `FormatService` should follow CLDR `DateFormat.yMd(intlLocale)` for prose/labels and use fixed-width `dd.MM.yyyy.` for `sr`/`hr`/`bs` (and `dd.MM.yyyy` for `sl`/`mk`/`bg`/`sq`/`ro`) in dense ledger tables.
- **24-Hour Clock:** Default to 24-hour (`HH:mm`) for all Balkan locales and `en_GB`; respect `MediaQuery.alwaysUse24HourFormatOf(context)` when running inside Flutter widgets so user OS overrides always win.

---

## 4. Unicode Search Normalization & Script Transliteration Rules

Balkan users routinely search financial records (merchants, categories, notes, accounts) without typing diacritics (e.g., typing `cevapi` for `ćevapi` or `djordje` for `Đorđe`) and frequently mix **Latin** and **Cyrillic** scripts across bank imports, receipts, and manual entries (e.g., bank statement says `КАФА` while the user types `kafa`).

### 4.1 Deterministic Normalization Pipeline

Apply the following **pure, deterministic, cross-platform** pipeline to both indexed target text and user search queries (no platform-specific ICU C-library dependency required):

1. **Trim & Collapse Whitespace:** Collapse runs of Unicode whitespace (`\s+`) to a single ASCII space and trim ends.
2. **Case Fold:** Lowercase (`toLowerCase()`), plus normalize Greek final sigma `ς` (`U+03C2`) -> `σ` (`U+03C3`).
3. **Cyrillic -> Latin Canonical Transliteration (for cross-script matching):** Map Cyrillic characters (Serbian, Macedonian, Bulgarian) to canonical ASCII Latin equivalents (see §4.2). This makes **both** directions work seamlessly:
   - Target `"кафа"` -> `"kafa"`, Query `"kafa"` -> `"kafa"` (match).
   - Target `"kafa"` -> `"kafa"`, Query `"кафа"` -> `"kafa"` (match).
   - Target `"ћевапи"` -> `"cevapi"`, Query `"ćevapi"` -> `"cevapi"` (match).
4. **Special Non-Decomposing Letter Replacements (before/after NFKD):**
   - `đ` (`U+0111`) -> `dj` (primary canonical form). **Optional `d` fallback:** generate a secondary search token with `đ -> d` so users who type `dordje` or `dinar` / `dukan` (for `Đorđe`, `đuvec`) also match without penalizing `djordje`!
   - `dž` -> `dz` (already handled after diacritic stripping of `ž -> z`).
5. **NFKD Decomposition & Combining-Mark Stripping:**
   - Apply Unicode **NFKD** decomposition (or equivalent canonical decomposition table in pure Dart) and strip all Unicode non-spacing combining marks (`\p{Mn}`, code points `U+0300..U+036F`, `U+0483..U+0489`, etc.).
   - Resulting folds:
     - **Serbian / Croatian / Bosnian / Slovenian:** `č/ć -> c`, `ž -> z`, `š -> s`, `đ -> dj` (and fallback `d`), `dž -> dz`
     - **Romanian:** `ă/â -> a`, `î -> i`, `ș/ş -> s`, `ț/ţ -> t` (explicitly handles both modern comma-below `U+0219`/`U+021B` and legacy cedilla `U+015F`/`U+0163`!)
     - **Albanian:** `ç -> c`, `ë -> e`
     - **Greek:** strip monotonic `tonos` and `dialytika` (`ά -> α`, `έ -> ε`, `ή -> η`, `ί/ϊ/ΐ -> ι`, `ό -> ο`, `ύ/ϋ/ΰ -> υ`, `ώ -> ω`) and fold final sigma (`ς -> σ`).

### 4.2 Cyrillic <-> Latin Transliteration Mapping

For **search indexing**, normalize all Cyrillic letters to ASCII Latin (diacritic-free) so Cyrillic and Latin queries share a single unified search key. For **UI/display transliteration** (e.g., if Erwin ever offers script conversion between `sr-Cyrl` and `sr-Latn`), preserve full diacritics (`č, ć, đ, š, ž, dž, lj, nj`).

| Script | Cyrillic -> Diacritic Latin (Display) | Cyrillic -> Search-Normalized ASCII |
| --- | --- | --- |
| **Serbian (Full 30-letter)** | `а->a`, `б->b`, `в->v`, `г->g`, `д->d`, `ђ->đ`, `е->e`, `ж->ž`, `з->z`, `и->i`, `ј->j`, `к->k`, `л->l`, `љ->lj`, `м->m`, `н->n`, `њ->nj`, `о->o`, `п->p`, `р->r`, `с->s`, `т->t`, `ћ->ć`, `у->u`, `ф->f`, `х->h`, `ц->c`, `ч->č`, `џ->dž`, `ш->š` | `ђ->dj` (fallback `d`), `ж->z`, `љ->lj`, `њ->nj`, `ћ->c`, `ч->c`, `џ->dz`, `ш->s`, remaining 1:1 ASCII |
| **Macedonian Additions** | `ѓ->ǵ`, `ѕ->dz`, `ќ->ḱ` (plus shared `љ->lj`, `њ->nj`, `џ->dž`, `ј->j`) | `ѓ->gj` (fallback `g`), `ѕ->dz`, `ќ->kj` (fallback `k`) |
| **Bulgarian Additions** | `й->y`, `щ->sht`, `ъ->a`, `ь->y`, `ю->yu`, `я->ya` (plus shared `ж->zh/z`, `ч->ch/c`, `ш->sh/s`) | `й->y`, `щ->sht` (fallback `st`), `ъ->a`, `ь->""`, `ю->yu`, `я->ya`; for Bulgarian search queries allow both `zh/ch/sh` and `z/c/s` dual-token matching |

**Reverse Direction (Latin -> Cyrillic for Serbian display):** Match digraphs **first** (`dž -> џ`, `lj -> љ`, `nj -> њ`, and `dj -> ђ` only when unambiguous/in search mode) before single-character mappings (`č -> ч`, `ć -> ћ`, `đ -> ђ`, `š -> ш`, `ž -> ж`, etc.).

### 4.3 Search Normalization & Cross-Script Test Cases

Every implementation of Erwin's search normalizer **must** pass at least these 14 deterministic test cases:

| # | Indexed Target (`input`) | User Query (`query`) | Normalized Target (Primary) | Normalized Query | `expectedMatch` | Coverage |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | `Kafa i kroasan` | `kafa` | `kafa i kroasan` | `kafa` | `true` | Case folding + substring |
| 2 | `Кафа и кроасан` | `kafa` | `kafa i kroasan` | `kafa` | `true` | Serbian Cyrillic target, Latin query |
| 3 | `Kafa i kroasan` | `кафа` | `kafa i kroasan` | `kafa` | `true` | Latin target, Serbian Cyrillic query |
| 4 | `Ćevapi kod Žike` | `cevapi` | `cevapi kod zike` | `cevapi` | `true` | Diacritic folding (`ć -> c`, `ž -> z`) |
| 5 | `Ћевапи код Жике` | `ćevapi` | `cevapi kod zike` | `cevapi` | `true` | Cyrillic target, diacritic Latin query |
| 6 | `Ćevapi kod Žike` | `ћевапи` | `cevapi kod zike` | `cevapi` | `true` | Diacritic Latin target, Cyrillic query |
| 7 | `Đorđe Petrović` | `djordje` | `djordje petrovic` | `djordje` | `true` | `đ -> dj` primary fold |
| 8 | `Đorđe Petrović` | `dordje` | `djordje petrovic` (+ fallback `dordje petrovic`) | `dordje` | `true` | `đ -> d` fallback token |
| 9 | `Љубљана Џез Фестивал` | `ljubljana dzez` | `ljubljana dzez festival` | `ljubljana dzez` | `true` | Serbian digraphs (`љ -> lj`, `џ -> dz`) |
| 10 | `Piață și brutărie` | `piata si brutarie` | `piata si brutarie` | `piata si brutarie` | `true` | Romanian comma-below & breve (`ă/ț/ș`) |
| 11 | `Piaţă şi brutărie` | `piata si` | `piata si brutarie` | `piata si` | `true` | Romanian legacy cedilla (`ţ/ş`) |
| 12 | `Çaj dhe ëmbëlsirë` | `caj embelsire` | `caj dhe embelsire` | `caj embelsire` | `true` | Albanian (`ç -> c`, `ë -> e`) |
| 13 | `Φούρνος Αθήνας` | `φουρνος αθηνας` | `φουρνοσ αθηνασ` | `φουρνοσ αθηνασ` | `true` | Greek tonos stripping + final sigma (`ς -> σ`) |
| 14 | `Македонска кујна` | `kujna` | `makedonska kujna` | `kujna` | `true` | Macedonian Cyrillic -> Latin search |
| 15 | `Храна и напитки` | `hrana` | `hrana i napitki` | `hrana` | `true` | Bulgarian Cyrillic -> Latin search |
| 16 | `Ćevapi kod Žike` | `burek` | `cevapi kod zike` | `burek` | `false` | Negative non-match control |

---

## 5. Phased Incremental Rollout Plan & Automated QA Gate

### 5.1 Rollout Policy (Zero Unverified Bulk Machine Translations)

**Hard Policy:** Erwin **never** ships unverified, bulk machine-translated ARB files and **never** lists a locale in the in-app language picker until every automated QA check and native/owner linguistic review passes. Shipping a broken or half-translated locale is worse than cleanly falling back to `en`.

### 5.2 Phase A (`#20`) — Foundation & First Verified Balkan Packs

- **Shipped Locales:**
  1. `en` (English — canonical source ARB, 100% key coverage).
  2. `sr-Latn` (Serbian Latin) — first verified Balkan pack.
  3. `sr-Cyrl` (Serbian Cyrillic) — second verified Balkan pack (shares grammar/plural structure with `sr-Latn` and validates dual-script switching + `sr_Cyrl -> sr` `intl` formatting normalization from Day 1).
  4. *(Optional in Phase A only if explicitly owner-reviewed)*: `hr` / `bs` — otherwise deferred to Phase B Batch 1.
- **Core Infrastructure Delivered in `#20`:**
  - `app/lib/l10n/` ARB setup + `l10n.yaml` + `flutter_localizations` + `intl`.
  - `FormatService` (`app/lib/core/l10n/format_service.dart`) handling currency, decimal/thousands, percentage, and date/time formatting across `en`, `sr-Latn`, `sr-Cyrl`, plus `RSD` and `EUR`.
  - Reactive locale switching in `ErwinApp` with persisted preference and deterministic fallback chains (§1.2).
  - Automated ARB key-parity and ICU validation tests in `app/test/`.

### 5.3 Phase B (`#39` and follow-up small PRs) — Prioritized Regional Packs

Add **strictly one verified pack at a time** (or at most 2–3 closely related owner-reviewed packs per PR, splitting larger waves into separate PRs):

1. **Wave 1 (Ex-YU Latin & Montenegrin Fallback):** `hr` (Croatian), `bs` (Bosnian), and verified `cnr` / `sr-ME` fallback routing (`EUR` default for `ME`).
2. **Wave 2 (4-Form Slavic & South Cyrillic):** `sl` (Slovenian — validates 4-form `one/two/few/other` pluralization), `mk` (Macedonian), `bg` (Bulgarian — validates NBSP grouping and `EUR`/`BGN` formatting).
3. **Wave 3 (Non-Slavic Balkan):** `sq` (Albanian), `ro` (Romanian — validates `one/few/other` with `de`), `el` (Greek — validates Greek script typography and tonos search folding).

### 5.4 Automated QA Gate Checklist (Mandatory Before Marking Any Locale Supported)

A locale pack may only be added to `ErwinApp.supportedLocales` and the Profile language picker once **all** of the following pass in CI (`./factory/checks.sh`):

- [ ] **100% ARB Key Parity:** Automated test verifies the locale's ARB file contains every key present in `app_en.arb` with zero missing keys, zero empty values, and zero untranslated placeholder markers.
- [ ] **Zero Placeholder Mismatches:** Every `{placeholder}` name and type in the translated string matches `app_en.arb` metadata (`@key.placeholders`) exactly.
- [ ] **ICU Syntax & Plural Validation:** `flutter gen-l10n` succeeds with zero warnings/errors, and unit tests invoke every pluralized getter across boundary counts (`0, 1, 2, 3, 4, 5, 11, 12, 14, 19, 20, 21, 22, 100, 101, 102, 103, 104, 111`) for the locale's CLDR rule.
- [ ] **`FormatService` Unit Tests:** Verified assertions for currency (`RSD`, `EUR`, and the locale's local currency), decimal separator, thousands separator (`.` vs `\u00A0` vs `,`), trailing-dot date format, and 24h clock behavior.
- [ ] **Unicode Search Normalization Tests:** All applicable test cases from §4.3 (diacritics + cross-script Cyrillic/Latin/Greek) pass for the new locale's character set.
- [ ] **Layout Overflow Widget Tests (String Expansion Resilience):** Slavic, Greek, Romanian, and German-length UI copy expands **30–40%** over English. Widget smoke tests render the navigation shell and key screens in the new locale at:
  - **Standard mobile:** `390dp` width × `1.3x` `TextScaler.linear(1.3)`
  - **Narrow mobile:** `360dp` width × `1.3x` `TextScaler.linear(1.3)`
  - Assertion: **zero** `RenderFlex overflowed` errors and zero clipped primary CTA labels.
- [ ] **Linguistic Review Sign-Off:** Native speaker or project owner has reviewed the ARB diff (no unreviewed machine-translation dumps).
