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
| Montenegrin | `sr-ME` / `cnr` | Upstream CLDR 48 `supplementalMetadata.xml` defines the literal language alias `cnr -> sr_ME`, and CLDR `likelySubtags.xml` expands `sr_ME -> sr_Latn_ME` (alongside regional `sr-Latn-ME` / `sr-Cyrl-ME` locale data). | **`cnr` is NOT supported** (zero entries in Material/Cupertino/Widgets delegates). Bare `sr-ME` is accepted by language code `sr` and defaults to **Cyrillic** `sr` unless Erwin's application resolver explicitly overrides scriptless `sr-ME` to `sr-Latn`. `sr-Latn-ME` / `sr-Cyrl-ME` select `SrLatn` / `SrCyrl` widget strings. | **`cnr` is NOT supported** (absent from `plural_rules`, `numberFormatSymbols`, `dateTimePatternMap`). `sr_Latn_ME` / `sr_Cyrl_ME` are not standalone keys and fall back to `'sr'` unless Erwin normalizes to `'sr_Latn'` / `'sr'`. | Latin / Cyrillic |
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

#### Resolution Precedence & Standard Reduction vs Phase-Gated Aliases

1. **Explicit in-app user selection:** The Profile language picker lists **only** currently shipped, verified locales. Selecting a locale sets `uiLocale` and `intlLocale` directly while keeping the user's chosen account currency independent. If a persisted user selection is no longer present in `supportedLocales` (e.g., after removing an experimental pack), clear/ignore the stale preference and fall through to Step 2 (ordered OS locale resolution).
2. **Ordered OS locale list (`localeListResolutionCallback`):** Iterate the OS-provided `preferredLocales` list in priority order (retaining each candidate's **original incoming BCP-47 tag** before any reduction):
   - **Preserve `regionCode` independently:** Extract `regionCode` from the highest-priority OS locale (if present) for initial default-currency suggestion only. If the highest-priority OS locale has no region subtag and matches an active alias that carries a default region (`cnr` -> `ME`, `bs-Cyrl` -> `BA`), use that alias default region.
   - **Step 2a — Enabled phase-gated aliases FIRST (evaluated against the original incoming tag before stripping region):** If an alias is enabled for the active rollout phase (e.g., Wave 1 `cnr`, `cnr-Latn`, `cnr-Cyrl`, scriptless `sr-ME`, or `bs-Cyrl` — with or without region subtags such as `cnr-ME` / `bs-Cyrl-BA`), rewrite the original tag to its mapped `(uiLocale, intlLocale)` target immediately before region stripping discards `-ME` from scriptless `sr-ME`. If an alias is disabled, leave the original tag untouched and proceed to Step 2b.
   - **Step 2b — Standard locale reduction & default-script canonicalization (always active):** Strip region subtags (`xx-Script-RR` -> `xx-Script`, `xx-RR` -> `xx`), apply internal Serbian Cyrillic mapping (`sr-Cyrl` -> `sr`), and **canonicalize an explicitly stated default script** to its corresponding language-only shipped bundle while preserving the original region (`en-Latn` -> `en`, `hr-Latn` -> `hr`, `bs-Latn` -> `bs`, `sl-Latn` -> `sl`, `sq-Latn` -> `sq`, `ro-Latn` -> `ro`, `mk-Cyrl` -> `mk`, `bg-Cyrl` -> `bg`, `el-Grek` -> `el`). Never strip non-default or unsupported scripts indiscriminately (e.g., `bs-Cyrl` MUST NOT strip to `bs` Latin — it stays strictly phase-gated in Step 2a!). For example, `sr-Latn-ME` reduces to `sr_Latn` and `sr-Cyrl-ME` reduces to `sr` in **both** Phase A and Phase B; `[en-Latn-GB]` canonicalizes its default script `Latn` to `en` while preserving region `GB` (`intlLocale: 'en_GB'`); `[bs-Latn-BA]` canonicalizes its default script `Latn` to `bs` once the verified Latin `bs` pack ships (preserving `regionCode: BA`); scriptless `sr-ME` reduces here to `sr` (Cyrillic) only when the Wave 1 alias in Step 2a is disabled.
   - **English regional formatting route (evaluated against the original matched tag):** When a candidate resolves to `uiLocale = Locale('en')`, inspect its **original matched BCP-47 tag**: if the original matched tag has region `GB` (e.g., `en-GB` or `en-Latn-GB`), set `intlLocale = 'en_GB'` (24h clock, `dd/MM/y`, `.` decimal, `,` grouping); for **all other** matched English tags (bare `en`, `en-US`, `en-AU`, `en-ZA`, etc., avoiding comma-decimal surprises), set **`intlLocale = 'en_US'`**.
   - Select the **first** candidate in the OS list that matches a shipped locale in `supportedLocales`. If **no** OS locale matches, fall back cleanly to `uiLocale = Locale('en')`, `intlLocale = 'en_US'`.

#### Explicit Cross-Tag Alias Policy (Complete List of Allowed Exceptions)

Erwin **never** silently substitutes one distinct language for another (e.g., never route unshipped `hr` -> `sr-Latn` or unshipped `mk` -> `bg`). Exactly **two** intentional cross-tag/script-override aliases are permitted, and each activates **only** at its designated rollout gate (note: `sr-Latn-ME` and `sr-Cyrl-ME` already resolve via Step 2b standard region stripping and are **not** gated by the alias below):

| Alias Exception | Mapping | Default Region (if OS omits region) | Earliest Phase Permitted |
| --- | --- | --- | --- |
| **Montenegrin (`cnr` & scriptless `sr-ME` Latin override)** | `cnr`, `cnr-Latn`, and scriptless `sr-ME` -> `sr-Latn` (`intlLocale: 'sr_Latn'`); `cnr-Cyrl` -> `sr` Cyrillic (`intlLocale: 'sr'`). (Erwin application override evaluated in Step 2a before region stripping; separate from upstream CLDR's `cnr -> sr_ME` alias + `sr_ME -> sr_Latn_ME` likely-subtag expansion.) | `ME` (`EUR`) | **Phase B Wave 1** (or Phase A only if explicitly enabled by owner). |
| **Bosnian Cyrillic (`bs-Cyrl`)** | `bs-Cyrl` -> `sr` Cyrillic (`intlLocale: 'sr'`). | `BA` (`BAM`) | **Phase B Wave 1** (alongside verified `bs` Latin pack). |

#### Concrete Resolution Examples (Phase A vs Phase B Wave 1 & Wave 3)

| Rollout State | Incoming Ordered OS List | Resolved `uiLocale` (ARB) | Resolved `intlLocale` | Preserved `regionCode` -> Default Currency | Why |
| --- | --- | --- | --- | --- | --- |
| **Phase A** (`en`, `sr`, `sr_Latn` shipped; aliases OFF) | `[sr-Latn-RS, en-US]` | `sr_Latn` (`app_sr_Latn.arb`) | `'sr_Latn'` | `RS` -> `RSD` | Standard region stripping (Step 2b) matches shipped `sr_Latn`. |
| **Phase A** | `[sr-Cyrl-RS, en-US]` | `sr` (`app_sr.arb`, exposed as `sr-Cyrl`) | `'sr'` | `RS` -> `RSD` | Standard region stripping (Step 2b) + internal `sr-Cyrl -> sr`. |
| **Phase A** | `[sr-Latn-ME]` / `[sr-Cyrl-ME]` | `sr_Latn` / `sr` | `'sr_Latn'` / `'sr'` | `ME` -> `EUR` | Standard region stripping (Step 2b) matches shipped Serbian packs even with aliases OFF; `regionCode: ME` preserved. |
| **Phase A** | `[sr-ME]` (scriptless) | `sr` (`app_sr.arb`, Cyrillic) | `'sr'` | `ME` -> `EUR` | With Wave 1 alias OFF in Step 2a, Step 2b strips `-ME` and reduces `sr-ME` -> `sr` (Cyrillic). |
| **Phase A** | `[cnr-ME, en-GB]` | `en` (`app_en.arb`) | `'en_GB'` | `ME` -> `EUR` | With Wave 1 alias OFF in Step 2a, `cnr-ME` is skipped; next OS locale `en-GB` matches `en` and retains original tag `en-GB` -> `'en_GB'`; top OS region `ME` preserved. |
| **Phase A** | `[hr-BA, en-US]` | `en` (`app_en.arb`) | `'en_US'` | `BA` -> `BAM` | `hr` is **unshipped** in Phase A; must NOT fall back to `sr_Latn`. Next OS locale `en-US` matches `en` -> `'en_US'`; `BA` preserved. |
| **Phase A** | `[en-Latn-GB]` | `en` (`app_en.arb`) | `'en_GB'` | `GB` -> `GBP` | Step 2b canonicalizes explicit default script `en-Latn -> en` while retaining original matched region `GB` -> `'en_GB'`. |
| **Phase A** | `[bs-Cyrl-BA]` | `en` (`app_en.arb`) | `'en_US'` | `BA` -> `BAM` | `bs-Cyrl` alias is OFF in Phase A (non-default script is never stripped); falls back cleanly to `en` with canonical `'en_US'`. |
| **Phase B Wave 1** (`+ hr, bs`, aliases ON) | `[cnr]` or `[cnr-ME]` or `[sr-ME]` | `sr_Latn` (`app_sr_Latn.arb`) | `'sr_Latn'` | `ME` -> `EUR` | Step 2a evaluates Montenegrin alias on original tag BEFORE region stripping; bare `cnr` takes alias default `ME`; `intlLocale` is explicitly `'sr_Latn'`. |
| **Phase B Wave 1** | `[bs-Latn-BA]` | `bs` (`app_bs.arb`) | `'bs'` | `BA` -> `BAM` | Step 2b canonicalizes explicit default script `bs-Latn -> bs` once the verified Latin `bs` pack ships, preserving `regionCode: BA`. |
| **Phase B Wave 1** | `[hr-BA, en-US]` | `hr` (`app_hr.arb`) | `'hr'` | `BA` -> `BAM` | `hr` is shipped; `regionCode: BA` selects `BAM` instead of `hr-HR`'s `EUR`. |
| **Phase B Wave 1** | `[bs-Cyrl]` or `[bs-Cyrl-BA]` | `sr` (`app_sr.arb`) | `'sr'` | `BA` -> `BAM` | Step 2a evaluates `bs-Cyrl` alias ON; bare `bs-Cyrl` takes alias default `BA` -> `BAM`. |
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

1. **Mandatory `decimalDigits: 2` for `RSD` and `ALL`:** In `intl 0.20.3`, both `RSD` and `ALL` default to **0 fraction digits** (so `NumberFormat.currency(locale: 'en', name: 'RSD', symbol: 'RSD').format(1234.56)` rounds to `RSD1,235`, not `RSD1,234.56`). To match Erwin's 2-minor-unit ledger model (`#18` `Money`) and the matrix above, `FormatService` **must** pass explicit `decimalDigits: 2` to `NumberFormat.currency(...)` for `RSD`, `ALL`, and all 2-decimal currencies (unless a compact chart explicitly requests `decimalDigits: 0` when fractional minor units are zero).
2. **English prefix-code spacing:** In `intl 0.20.3`, `en`'s `CURRENCY_PATTERN` is `\u00A4#,##0.00` (no space). To produce readable `RSD\u00A01,234.56` for multi-letter alphabetic codes (`RSD`, `BAM`, `MKD`, `BGN`, `ALL`, `RON`) under `en`, `FormatService` **must** pass both `decimalDigits: 2` and a trailing NBSP in `symbol` (e.g., `NumberFormat.currency(locale: 'en_US', name: 'RSD', symbol: 'RSD\u00A0', decimalDigits: 2)`) or `customPattern: '\u00A4\u00A0#,##0.00'`. Single-glyph prefix symbols (`€`, `$`, `£`) remain unspaced (`€1,234.56`).
3. **Non-breaking space for suffix symbols:** Always use NBSP (`\u00A0`) before suffix symbols/codes (`1.234,56\u00A0RSD`, `1.234,56\u00A0€`) so Flutter never wraps the currency symbol onto an orphan line.
4. **Unicode minus sign in `hr` and `sl`:** In `intl 0.20.3`, `hr` and `sl` set `MINUS_SIGN: '\u2212'` (Unicode minus `−`, not ASCII `-`). Negative amount tests and parsers for `hr` and `sl` must expect/accept `\u2212`.
5. **English regional locale caveat:** Per §1.2, map `en` formatting strictly to `'en_GB'` (for `en-GB`) or `'en_US'` (for all other `en-*`, preventing `en_ZA`'s comma decimal from surprising `en` assertions).
6. **Tabular numerals:** Apply `FontFeature.tabularFigures()` on numeric columns and ledger rows so `,` and `.` align vertically.

### 3.2 Date & Time Formatting Matrix (Native CLDR 48 vs Erwin Policy)

Exact native `intl 0.20.3` / CLDR 48 skeleton output is listed separately from Erwin's compact tabular and clock policies so automated assertions never fail on invisible Unicode spaces (`U+202F` narrow no-break space) or native suffixes (`ч.` in `bg`):

| Locale | Exact `intl 0.20.3` `yMd` Skeleton (CLDR 48) | Exact `intl 0.20.3` `jm` / `Hm` Skeleton (CLDR 48) | Erwin Compact Tabular Date Policy | Erwin Compact 24h/12h Clock Policy |
| --- | --- | --- | --- | --- |
| `en` (`en_US`) | `M/d/y` (`12/12/2026`) | `jm`: `h:mm\u202fa` (`2:30\u202fPM`); `Hm`: `HH:mm` (`14:30`) | `MM/dd/yyyy` | 12h (`h:mm\u202fa`), or `HH:mm` if OS `alwaysUse24HourFormat == true` |
| `en_GB` | `dd/MM/y` (`12/12/2026`) | `jm`/`Hm`: `HH:mm` (`14:30`) | `dd/MM/yyyy` | 24h (`DateFormat('HH:mm', intlLocale)` -> `14:30`) |
| `sr`, `sr_Latn` | `d. M. y.` (`12. 12. 2026.`) | `jm`/`Hm`: `HH:mm` (`14:30`) | `dd.MM.yyyy.` (trailing dot) | **24h** (`DateFormat('HH:mm', intlLocale)` -> `14:30`) |
| `hr` | `dd. MM. y.` (`12. 12. 2026.`) | `jm`/`Hm`: `HH:mm` (`14:30`) | `dd.MM.yyyy.` (trailing dot) | **24h** (`DateFormat('HH:mm', intlLocale)` -> `14:30`) |
| `bs` | `d. M. y.` (`12. 12. 2026.`) | `jm`/`Hm`: `HH:mm` (`14:30`) | `dd.MM.yyyy.` (trailing dot) | **24h** (`DateFormat('HH:mm', intlLocale)` -> `14:30`) |
| `sl` | `d. M. y` (`12. 12. 2026`) | `jm`/`Hm`: `HH:mm` (`14:30`) | `dd.MM.yyyy` (CLDR omits trailing dot) | **24h** (`DateFormat('HH:mm', intlLocale)` -> `14:30`) |
| `mk` | `d.M.y\u202f'г'.` (`12.12.2026\u202fг.`) | `jm`/`Hm`: `HH:mm` (`14:30`) | `dd.MM.yyyy` | **24h** (`DateFormat('HH:mm', intlLocale)` -> `14:30`) |
| `bg` | `d.MM.y\u202f'г'.` (`12.12.2026\u202fг.`) | `jm`/`Hm`: `HH:mm 'ч'.` (`14:30 ч.`) | `dd.MM.yyyy` | **24h** (`DateFormat('HH:mm', intlLocale)` -> `14:30` for compact tables; `DateFormat.Hm('bg')` -> `14:30 ч.` for native prose) |
| `sq` | `d.M.y` (`12.12.2026`) | `jm`: `h:mm\u202fa` (`2:30\u202fm.d.`); `Hm`: `HH:mm` (`14:30`) | `dd.MM.yyyy` | **24h** (`DateFormat('HH:mm', intlLocale)` -> `14:30`) |
| `ro` | `dd.MM.y` (`12.12.2026`) | `jm`/`Hm`: `HH:mm` (`14:30`) | `dd.MM.yyyy` | **24h** (`DateFormat('HH:mm', intlLocale)` -> `14:30`) |
| `el` | `d/M/y` (`12/12/2026`) | `jm`: `h:mm\u202fa` (`2:30\u202fμ.μ.`); `Hm`: `HH:mm` (`14:30`) | `dd/MM/yyyy` | **24h** (`DateFormat('HH:mm', intlLocale)` -> `14:30`) |

#### Hour-Cycle Precedence Policy

`MediaQuery.alwaysUse24HourFormatOf(context)` reliably signals `true` when the OS forces 24-hour time, **but `false` is NOT a portable explicit "force 12-hour" signal** across Android, iOS, macOS, Linux, Windows, and Flutter widget tests (desktop and test harnesses commonly report `false` even on 24h locales). To keep compact 24-hour formatting uniform across all locales (including `bg`, where `DateFormat.Hm('bg')` appends `' ч.'`), `FormatService` uses explicit `DateFormat('HH:mm', intlLocale)` for 24-hour output and applies this exact precedence:

1. **Explicit in-app user setting (if configured):** `24h` -> `DateFormat('HH:mm', intlLocale)` (`14:30`); `12h` -> explicit `DateFormat('h:mm\u202fa', intlLocale)`.
2. **OS 24-hour override:** If `MediaQuery.alwaysUse24HourFormatOf(context) == true`, force `DateFormat('HH:mm', intlLocale)` (`14:30`).
3. **Locale default (when `alwaysUse24HourFormat == false` and no user override is set):**
   - All Balkan locales (`sr`, `sr_Latn`, `hr`, `bs`, `sl`, `mk`, `bg`, `sq`, `ro`, `el`) and `en_GB` -> **24h** (`DateFormat('HH:mm', intlLocale)` -> `14:30`).
   - `en` / `en_US` -> **12h** (`DateFormat.jm(intlLocale)` -> `2:30\u202fPM`).

---

## 4. Unicode Search Normalization & Script Transliteration Rules

Balkan users routinely search financial records (merchants, categories, notes, accounts) without diacritics (e.g., `cevapi` for `ćevapi`, `djordje` or `dorde` for `Đorđe`) and frequently mix **Latin** and **Cyrillic** scripts across bank statements, receipts, and manual entries.

**Cross-Script Policy:** Cross-script Cyrillic <-> Latin search normalization is **enabled by default across all locales** (not gated by the active UI locale), because users viewing Erwin in `en` or `sr-Latn` routinely import Serbian/Macedonian/Bulgarian Cyrillic bank statements and search them in Latin (and vice versa).

### 4.1 Deterministic Normalization Pipeline & Matching Predicate

Apply the following **pure, deterministic, cross-platform** pipeline (no platform-specific ICU C-library dependency) to produce normalized search forms:

- **Unicode `White_Space` Definition (Shared by Steps 0, 5 & 6):** Define an explicit Unicode `White_Space` character set — ASCII `\t\n\v\f\r ` (`U+0009..U+000D`, `U+0020`), **NEL `U+0085`**, NBSP `U+00A0`, `U+1680`, `U+2000..U+200A`, `U+2028`, `U+2029`, `U+202F`, `U+205F`, and `U+3000` — and use this **exact same set** for whitespace collapsing, blank-query detection, trimming, and tokenization. Do **not** rely on Dart's ECMAScript-style `\s`, which omits `U+0085` (NEL).
- **Step 0 — Trim & Collapse Whitespace:** Collapse runs of explicit Unicode `White_Space` characters to a single ASCII space (`' '`) and trim leading/trailing Unicode `White_Space`.
- **Step 1 — Compatibility Normalization (`NFKC`) BEFORE Transliteration:** Apply Unicode **NFKC** so compatibility Cyrillic and Latin characters (such as modifier letter Cyrillic small a `\u{1E030}` -> `а`, or mathematical bold `𝐀` `U+1D400` -> `A`) materialize their canonical base letters **before** case folding and transliteration triggers run.
- **Step 2 — Case Fold & Canonical Composition (`NFC`) BEFORE Transliteration:**
  - Lowercase (`toLowerCase()`), normalize Greek final sigma `ς` (`U+03C2`) -> `σ` (`U+03C3`), and apply **true Unicode NFC canonical composition** (including canonical combining-class reordering before composition, even if implemented in pure Dart — never an adjacent-pair-only shortcut!). For example, `к\u0323\u0301` (`ccc=220` dot-below followed by `ccc=230` acute) and `ќ\u0323` are canonically equivalent under Unicode NFC and **must** both compose to `ќ\u0323` before Step 3 runs (yielding identical `["kj", "k"]`), just as uppercase `К` + `U+0301` and lowercase `к` + `U+0301` fold and compose to `ќ`, and `г` + `U+0301` -> `ѓ`, `и` + `U+0306` -> `й`, `е` + `U+0300` -> `ѐ`, `и` + `U+0300` -> `ѝ`.
- **Step 3 — Primary Transliteration & Step 4 — Uniform Alternate Generation (ALL derived directly from Step 2 pre-transliteration text):**
  - Generate the **primary form** AND every triggered **uniform alternate form** independently from the **Step 2 (NFKC, case-folded, true-NFC, pre-transliteration) string** before Cyrillic character distinctions (`ж`/`з`, `ч`/`ц`, `ш`/`с`) are erased.
  - **Primary form (Step 3):** Map all Serbian, Macedonian, and Bulgarian Cyrillic characters (including `ѐ -> e` and `ѝ -> i` directly to Latin, NOT left to Step 5) to canonical ASCII Latin per §4.2, and map Latin `đ` (`U+0111`) -> `dj`.
  - **Independent Uniform Alternate Rules (Step 4):** Inspect the **Step 2** string for each of the **three** independent trigger families below. For each family whose trigger character(s) appear in the Step 2 text, emit **one** additional string applying that family's alternate mapping on top of the primary mapping (at most 4 total strings per string/token — deterministic $O(n)$, never Cartesian cross-products):
    1. **Serbian/Croatian/Bosnian `đ`/`ђ -> d`:** Triggered if Step 2 text contains `đ` or `ђ`. Maps every `đ`/`ђ` -> `d` (e.g., `Đorđe Petrović` -> primary `djordje petrovic`, alternate `dorde petrovic`).
    2. **Macedonian `ѓ -> g`, `ќ -> k`:** Triggered if Step 2 text contains `ѓ` or `ќ`. Maps every `ѓ -> g` and `ќ -> k` (e.g., `к\u0301ерка`, `К\u0301ерка`, or `к\u0323\u0301` -> primary `kjerka`/`kj`, alternate `kerka`/`k`).
    3. **Bulgarian digraphs `ж -> zh`, `ч -> ch`, `ш -> sh`, `щ -> sht`:** Triggered if Step 2 text contains Cyrillic `ж`, `ч`, `ш`, or `щ`. Maps every `ж->zh`, `ч->ch`, `ш->sh`, `щ->sht` (e.g., `Ћевапи код Жике` -> primary `cevapi kod zike`, alternate `cevapi kod zhike`).
- **Step 5 — NFKD Decomposition, Combining-Mark Stripping, Post-NFKD Case Fold & Trim (applied to every form emitted by Steps 3–4):**
  - Decompose via **NFKD**, strip all Unicode non-spacing combining marks (`\p{Mn}`, e.g. `U+0300..U+036F`, `U+0483..U+0489`), re-apply lowercase + Greek final sigma `ς -> σ`, and **collapse/trim explicit Unicode `White_Space` before checking emptiness** (so spacing compatibility characters such as diaeresis `U+00A8` -> `" " + U+0308` -> `" "` trim cleanly to `""` and are discarded rather than surviving as `[" "]`).
  - Resulting folds:
    - **Serbian / Croatian / Bosnian / Slovenian:** `č/ć -> c`, `ž -> z`, `š -> s`, `đ -> dj` (plus uniform alternate `d`), `dž -> dz`
    - **Romanian:** `ă/â -> a`, `î -> i`, `ș/ş -> s`, `ț/ţ -> t` (handles both modern comma-below `U+0219`/`U+021B` and legacy cedilla `U+015F`/`U+0163`)
    - **Albanian:** `ç -> c`, `ë -> e`
    - **Greek:** strip monotonic `tonos` and `dialytika` (`ά -> α`, `έ -> ε`, `ή -> η`, `ί/ϊ/ΐ -> ι`, `ό -> ο`, `ύ/ϋ/ΰ -> υ`, `ώ -> ω`) and fold final sigma (`ς -> σ`).
  - Discard empty (`""`) normalized forms and deduplicate the remaining forms preserving insertion order (`[primary, ...alternates]`).
- **Step 6 — Token-Level Multi-Token Matching Predicate:**
  - Split `input` and `query` on the **explicit Unicode `White_Space` set** (including `U+0085` NEL) into non-empty raw tokens `t_1, ..., t_m` and `q_1, ..., q_k`. If `query` is blank (`k == 0`, zero raw tokens), return `true` (no filter).
  - Run each raw token independently through Steps 0–5 (`normalizeToken(tok)` -> deduplicated list of 0..4 non-empty forms, strictly $O(|\text{tok}|)$). Any empty or whitespace-only normalized form is trimmed and discarded (e.g., standalone Bulgarian soft sign `ь` or spacing diaeresis `U+00A8` yields `[]`).
  - **Match predicate:** `matches(input, query)` is `true` **iff** for **every** raw query token `q_i`, `normalizeToken(q_i)` is **non-empty** and there exists **at least one** target token `t_j`, **at least one** non-empty `tf` in `normalizeToken(t_j)`, and **at least one** non-empty `qf` in `normalizeToken(q_i)` such that `tf.contains(qf)`. Consequently, a non-blank query containing a token that normalizes to `[]` (such as `ь`) **cannot** satisfy the predicate and returns `false` rather than vacuously matching every string via `""`.
  - **Directional substring vs. full-token symmetry:** Because `tf.contains(qf)` is intentionally directional (a query token may match a prefix/substring of a target token), `matches` is **not** globally symmetric on partial queries (e.g., `matches('Шоколад', 'shoko') == true`, whereas `matches('shoko', 'Шоколад') == false`). Evaluating alternates per token on both sides preserves strict $O(n)$ bounded form count (≤4 per token) while guaranteeing **bidirectional symmetry for equivalent full tokens** covered by the supported primary/alternate forms — including mixed-spelling phrases (e.g., `Шоколад чай` vs `shokolad cay` matches in both directions because `Шоколад` yields `["sokolad", "shokolad"]` and `чай` yields `["cay", "chay"]` independently). Whole-string `normalize(s)` remains defined as Steps 0–5 on the full string for preview/display indexing, while multi-token `matches(input, query)` uses per-token `normalizeToken`.

### 4.2 Cyrillic -> Search-Normalized ASCII Table

> **Search vs Prospective Display Transliteration:** The mapping below is designed strictly for **search indexing and query matching**. Do **not** reuse a greedy reverse Latin -> Cyrillic digraph map (`lj/nj/dj -> љ/њ/ђ`) for UI display text: Serbian reverse transliteration is not lossless without a dictionary (e.g., `injekcija` is `инјекција`, not `ињекција`; `nadživeti` is `надживети`, not `наџивети`).

| Script | Primary Search-Normalized ASCII Mapping (Step 3) | Uniform Alternate Rule (Step 4, from Step 2 text) |
| --- | --- | --- |
| **Serbian (30 letters)** | `а->a`, `б->b`, `в->v`, `г->g`, `д->d`, `ђ->dj`, `е->e`, `ж->z`, `з->z`, `и->i`, `ј->j`, `к->k`, `л->l`, `љ->lj`, `м->m`, `н->n`, `њ->nj`, `о->o`, `п->p`, `р->r`, `с->s`, `т->t`, `ћ->c`, `у->u`, `ф->f`, `х->h`, `ц->c`, `ч->c`, `џ->dz`, `ш->s` | Rule 1: `đ`/`ђ -> d` |
| **Macedonian Additions** | `ѓ->gj`, `ѕ->dz`, `ќ->kj`, `ѐ->e`, `ѝ->i` (plus shared `љ->lj`, `њ->nj`, `џ->dz`, `ј->j`) | Rule 2: `ѓ -> g`, `ќ -> k` |
| **Bulgarian Additions** | `й->y`, `щ->st`, `ъ->a`, `ь->""`, `ю->yu`, `я->ya` (plus shared `ж->z`, `ч->c`, `ш->s`) *(note: v1 maps `ь -> ""` unconditionally, so `Кольо` emits `kolo`; an optional contextual `ьо -> yo` alternate may be added in Wave 2 without changing standalone `ь`)* | Rule 3: `ж->zh`, `ч->ch`, `ш->sh`, `щ->sht` |

### 4.3 Search Normalization & Cross-Script Test Vectors (35 Cases)

Every implementation of Erwin's search normalizer **must** pass all **35** deterministic test vectors below (table lists whole-string `normalize(...)` forms; `expectedMatch` is evaluated via Step 6 token-level `matches(input, query)`):

| # | Indexed Target (`input`) | User Query (`query`) | Normalized `targetForms` (Primary / Alternates) | Normalized `queryForms` | `expectedMatch` | Coverage |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | `Kafa i kroasan` | `kafa` | `["kafa i kroasan"]` | `["kafa"]` | `true` | Case folding + substring |
| 2 | `Кафа и кроасан` | `kafa` | `["kafa i kroasan"]` | `["kafa"]` | `true` | Serbian Cyrillic target, Latin query |
| 3 | `Kafa i kroasan` | `кафа` | `["kafa i kroasan"]` | `["kafa"]` | `true` | Latin target, Serbian Cyrillic query |
| 4 | `Ćevapi kod Žike` | `cevapi` | `["cevapi kod zike"]` | `["cevapi"]` | `true` | Diacritic folding (`ć -> c`, `ž -> z`) |
| 5 | `Ћевапи код Жике` | `ćevapi` | `["cevapi kod zike", "cevapi kod zhike"]` | `["cevapi"]` | `true` | Cyrillic target (Rule 3 triggered by `ж`), diacritic Latin query |
| 6 | `Ćevapi kod Žike` | `ћевапи` | `["cevapi kod zike"]` | `["cevapi"]` | `true` | Diacritic Latin target, Cyrillic query |
| 7 | `Đorđe Petrović` | `djordje` | `["djordje petrovic", "dorde petrovic"]` | `["djordje"]` | `true` | `đ -> dj` primary form |
| 8 | `Đorđe Petrović` | `dorde` | `["djordje petrovic", "dorde petrovic"]` | `["dorde"]` | `true` | Rule 1 uniform `đ -> d` alternate form |
| 9 | `Љубљана Џез Фестивал` | `ljubljana dzez` | `["ljubljana dzez festival"]` | `["ljubljana dzez"]` | `true` | Serbian digraphs (`љ -> lj`, `џ -> dz`) |
| 10 | `Piață și brutărie` | `piata si brutarie` | `["piata si brutarie"]` | `["piata si brutarie"]` | `true` | Romanian comma-below & breve (`ă/ț/ș`) |
| 11 | `Piaţă şi brutărie` | `piata si` | `["piata si brutarie"]` | `["piata si"]` | `true` | Romanian legacy cedilla (`ţ/ş`) |
| 12 | `Çaj dhe ëmbëlsirë` | `caj embelsire` | `["caj dhe embelsire"]` | `["caj embelsire"]` | `true` | Albanian (`ç -> c`, `ë -> e`) + multi-token AND match (Step 6) |
| 13 | `Φούρνος Αθήνας` | `φουρνος αθηνας` | `["φουρνοσ αθηνασ"]` | `["φουρνοσ αθηνασ"]` | `true` | Greek tonos stripping + final sigma (`ς -> σ`) |
| 14 | `Македонска кујна` | `kujna` | `["makedonska kujna"]` | `["kujna"]` | `true` | Macedonian Cyrillic -> Latin search |
| 15 | `Ѓорче ѕвезда ќерка` | `gjorce dzvezda kjerka` | `["gjorce dzvezda kjerka", "gorce dzvezda kerka", "gjorche dzvezda kjerka"]` | `["gjorce dzvezda kjerka"]` | `true` | Macedonian primary (`ѓ`, `ѕ`, `ќ`) + independent Rule 2 & Rule 3 forms |
| 16 | `Ѓорче ѕвезда ќерка` | `gorce kerka` | `["gjorce dzvezda kjerka", "gorce dzvezda kerka", "gjorche dzvezda kjerka"]` | `["gorce kerka"]` | `true` | Rule 2 Macedonian uniform alternate (`ѓ -> g`, `ќ -> k`) direct match |
| 17 | `к\u0301ерка и сѐ` (NFD `к` + `U+0301`, `ѐ`) | `kjerka se` | `["kjerka i se", "kerka i se"]` | `["kjerka se"]` | `true` | Step 2 NFC equivalence (`к` + `U+0301` == `ќ` -> `kj`) + Step 3 `ѐ -> e` |
| 18 | `Щастлив юли ябълка` | `shtastliv yuli yabalka` | `["stastliv yuli yabalka", "shtastliv yuli yabalka"]` | `["shtastliv yuli yabalka"]` | `true` | Bulgarian-specific letters (`щ`, `ю`, `я`, `ъ`) + Rule 3 `щ->sht` |
| 19 | `Шоколад и чай` | `shokolad chay` | `["sokolad i cay", "shokolad i chay"]` | `["shokolad chay"]` | `true` | Bulgarian forward Cyrillic -> Latin digraph match (`ш->sh`, `ч->ch`, `й->y`) |
| 20 | `Shokolad i chay` | `Шоколад чай` | `["shokolad i chay"]` | `["sokolad cay", "shokolad chay"]` | `true` | Bulgarian reverse Latin target -> Cyrillic query symmetric match (Step 6) |
| 21 | `Ćevapi kod Žike` | `burek` | `["cevapi kod zike"]` | `["burek"]` | `false` | Single-token negative non-match control |
| 22 | `К\u0301ерка` (uppercase NFD `К` + `U+0301`) | `Ќерка` (precomposed `U+040C`) | `["kjerka", "kerka"]` | `["kjerka", "kerka"]` | `true` | Step 1 case fold before Step 2 combining-sequence fold: uppercase decomposed `К\u0301` matches precomposed `Ќ` identically |
| 23 | `и\u0300 сѐ` (NFD `и` + `U+0300`, `ѐ`) | `ѝ se` (precomposed `U+045D`) | `["i se"]` | `["i se"]` | `true` | Decomposed `и` + `U+0300` matches precomposed Macedonian/Bulgarian `ѝ` (`U+045D` -> `i`) |
| 24 | `Шоколад чай` | `shokolad cay` | `["sokolad cay", "shokolad chay"]` | `["shokolad cay"]` | `true` | Mixed-spelling forward match (token-level Step 6: `Шоколад` -> `shokolad`, `чай` -> `cay`) |
| 25 | `Shokolad cay` | `Шоколад чай` | `["shokolad cay"]` | `["sokolad cay", "shokolad chay"]` | `true` | Mixed-spelling reverse full-token match (token-level Step 6 guarantees bidirectional symmetry for equivalent full tokens) |
| 26 | `Çaj dhe ëmbëlsirë` | `caj burek` | `["caj dhe embelsire"]` | `["caj burek"]` | `false` | Multi-token negative control (verifies AND across query tokens; rejects accidental OR) |
| 27 | `Шоколад` | `shoko` | `["sokolad", "shokolad"]` | `["shoko"]` | `true` | Directional substring forward match (`shokolad.contains("shoko")`) |
| 28 | `shoko` | `Шоколад` | `["shoko"]` | `["sokolad", "shokolad"]` | `false` | Directional substring reverse non-match (distinguishes partial-query directionality from full-token symmetry) |
| 29 | `Kafa i kroasan` | `ь` | `["kafa i kroasan"]` | `[]` | `false` | Non-blank query token normalizing to empty (`""` discarded -> `[]`) MUST NOT match arbitrary targets |
| 30 | `Kafa i kroasan` | `"   "` | `["kafa i kroasan"]` | `[]` | `true` | Genuinely blank/whitespace query (zero raw tokens) returns `true` (no filter) |
| 31 | `𝐀lfa` (NFKC/NFKD `U+1D400` + `lfa`) | `alfa` | `["alfa"]` | `["alfa"]` | `true` | Step 1 NFKC + case fold ensures compatibility uppercase `𝐀 -> A -> a` matches lowercase `a` |
| 32 | `\u{1E030}lfa` (modifier letter Cyrillic small a `U+1E030` + `lfa`) | `alfa` | `["alfa"]` | `["alfa"]` | `true` | Step 1 NFKC before transliteration turns `\u{1E030} -> а` before Step 3 so Cyrillic transliterates to Latin `a` |
| 33 | `к\u0323\u0301` (`к` + dot-below + acute) | `ќ\u0323` (`ќ` + dot-below) | `["kj", "k"]` | `["kj", "k"]` | `true` | True Unicode NFC canonical equivalence (combining-class reordering) produces identical `["kj", "k"]` forms |
| 34 | `Çaj dhe` | `caj\u0085dhe` (NEL `U+0085`) | `["caj dhe"]` | `["caj dhe"]` | `true` | Explicit Unicode `White_Space` (including `U+0085` NEL, absent from JS/Dart `\s`) splits and collapses consistently |
| 35 | `Kafa i kroasan` | `\u00A8` (spacing diaeresis) | `["kafa i kroasan"]` | `[]` | `false` | NFKD `U+00A8 -> " " + U+0308` trims whitespace before emptiness check and discards empty form (`[]`), returning `false` |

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

1. **Wave 1 (Ex-YU Latin & Script/Region Aliases):** `hr` (Croatian), `bs` (Bosnian), plus Step 2a verified Montenegrin (`cnr`, `cnr-Latn`, and scriptless `sr-ME` -> `sr-Latn`; `cnr-Cyrl` -> `sr`; with `regionCode: ME` -> `EUR`, evaluated before Step 2b region stripping; `sr-Latn-ME`/`sr-Cyrl-ME` already resolve in Phase A via Step 2b) and Bosnian Cyrillic (`bs-Cyrl` -> `sr` with `regionCode: BA` -> `BAM`) routing.
2. **Wave 2 (4-Form Slavic & South Cyrillic):** `sl` (Slovenian — validates 4-form `one/two/few/other` pluralization and Unicode minus `\u2212`), `mk` (Macedonian), `bg` (Bulgarian — validates NBSP grouping, `EUR` default, and legacy `BGN` formatting).
3. **Wave 3 (Non-Slavic Balkan):** `sq` (Albanian — with `sq-XK -> EUR` vs `sq-AL -> ALL`), `ro` (Romanian — validates `one/few/other` with `de` and `0` -> `few` vs `=0` override), `el` (Greek — validates Greek typography and tonos/final-sigma search folding).

### 5.4 Automated QA Gate Checklist (Mandatory Before Marking Any Locale Supported)

A locale pack may only be added to `ErwinApp.supportedLocales` and the Profile language picker once **all** of the following pass in CI (`./factory/checks.sh`):

- [ ] **100% ARB Key Parity:** Automated test verifies the locale's ARB file contains every key present in `app_en.arb` with zero missing keys, zero empty values, and zero untranslated placeholder markers.
- [ ] **Zero Placeholder Mismatches:** Every `{placeholder}` name and type in the translated string matches `app_en.arb` metadata (`@key.placeholders`) exactly.
- [ ] **ICU Syntax & Rendered-Output Plural Assertions:** `flutter gen-l10n` succeeds with zero warnings/errors, and unit tests **assert the exact rendered string / selected plural form** across boundary counts (`0, 1, 2, 3, 4, 5, 11, 12, 14, 19, 20, 21, 22, 100, 101, 102, 103, 104, 111`) for the locale's CLDR rule (never merely calling getters without asserting output). For Romanian (`ro`), include both a `=0`-override key and a fixture without `=0` to verify CLDR bare `0` selects `few` independently of `other`.
- [ ] **`FormatService` Unit Tests:** Exact string assertions for currency (`RSD` and `ALL` with explicit `decimalDigits: 2`, `EUR`, and the locale's local currency), decimal separator, thousands separator (`.` vs `\u00A0` vs `,`), negative sign (`-` vs `\u2212` for `hr`/`sl`), trailing-dot date format, U+202F native skeleton handling, and hour-cycle precedence (§3.2, including `bg` compact `HH:mm` vs native `DateFormat.Hm('bg')`).
- [ ] **Locale Resolution Unit Tests:** Exact `(uiLocale, intlLocale, regionCode)` assertions for all §1.2 resolver examples, including Phase A (`sr-ME -> sr/sr/ME`) vs. Phase B Wave 1 (`sr-ME -> sr-Latn/sr_Latn/ME`), `en-GB` & `en-Latn-GB -> en/en_GB/GB`, `en-US` / `en-AU` / fallback -> `en/en_US`, `bs-Latn-BA -> bs/bs/BA` (Wave 1), `bs-Cyrl-BA` remaining phase-gated (never stripped to `bs`), and `sr-Latn-BA -> sr-Latn/sr_Latn/BA`.
- [ ] **Unicode Search Normalization Tests:** All applicable test vectors from §4.3 (35 vectors including NFKC compatibility Cyrillic `\u{1E030}` & uppercase `𝐀`, true Unicode NFC canonical equivalence `к\u0323\u0301` == `ќ\u0323`, explicit Unicode `White_Space` `U+0085` NEL tokenization, trimmed whitespace-only normalized form `U+00A8` vs. empty `ь` vs. blank query, `ѐ`/`ѝ`, diacritics, independent uniform alternates, full-token bidirectional symmetry including mixed-spelling pairs, directional partial-query forward/reverse pair, multi-token negative AND control, and cross-script Cyrillic/Latin/Greek) pass.
- [ ] **Layout Overflow Widget Tests (String Expansion Resilience):** Slavic, Greek, Romanian, and German-length UI copy expands **30–40%** over English. Widget smoke tests render the navigation shell and key screens in the new locale at:
  - **Standard mobile:** `390dp` width × `1.3x` `TextScaler.linear(1.3)`
  - **Narrow mobile:** `360dp` width × `1.3x` `TextScaler.linear(1.3)`
  - Assertion: **zero** `RenderFlex overflowed` errors and zero clipped primary CTA labels.
- [ ] **Linguistic Review Sign-Off:** Native speaker or project owner has reviewed the ARB diff (no unreviewed machine-translation dumps).
