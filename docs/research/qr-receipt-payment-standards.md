# Serbian, Balkan, and European QR Receipt & Payment Standards

> **Issue:** #11 — Research: Serbian, Balkan, and European QR receipt & payment standards and fixture spec  
> **Downstream Consumers:** #28 (Priority 1 Serbian IPS & eFiskalizacija parsers + review-before-save UI), #29 (Priority 2 Balkan & European incremental parsers)  
> **Scope:** Research specification, safety taxonomy, input sanitization rules, regional format matrix, sanitized synthetic test fixture schema, and downstream parser invariants.

---

## 1. Safety & Domain Taxonomy (`payment_intent` vs `fiscal_receipt`)

Erwin treats scanned or pasted QR/2D barcode payloads as **untrusted external input**. Every parser registered in `QrPayloadParserRegistry` MUST classify recognized payloads into one of two explicit domain categories—never conflating an unpaid payment instruction with proof of a completed purchase.

| Classification | Domain Meaning | UX & Persistence Contract | Prohibited Actions |
| --- | --- | --- | --- |
| `payment_intent` | An **unpaid payment instruction** or request to pay (e.g., utility bill QR, invoice QR, POS merchant-presented QR, SEPA credit transfer QR, HUB-3A, UPN QR, Swiss QR-bill). | MUST open an editable review-before-save draft explicitly badged **"Payment Intent (Unpaid Instruction — Not a Paid Receipt)"**, defaulting to unpaid/pending status until the user explicitly edits and confirms. Cancelling saves nothing. | MUST NOT silently record as a confirmed/paid expense. MUST NEVER auto-execute bank transfers, launch banking deep-links (`ips://`, `bank://`, `intent://`), or trigger external payment apps automatically. |
| `fiscal_receipt` | **Proof of a completed fiscalized purchase** issued by a tax authority / Electronic Fiscal Device (e.g., Serbian eFiskalizacija, Montenegrin EFI, Croatian Fiskalizacija). | Opens an editable review-before-save draft badged **"Fiscal Receipt"**, populating only fields deterministically verified offline and preserving the sanitized verification URL as metadata. | MUST NEVER make silent background network requests to tax portals. If amount or merchant details are unavailable offline, MUST allow manual entry (and only fetch online if the user explicitly opts in via a per-action button). |
| `unknown` / `invalid` | Unrecognized, malformed, oversized, or disallowed payload. | Display a calm, non-alarming fallback ("Unsupported QR code format") with a quick action to enter an expense manually. | MUST NEVER crash, follow embedded URLs, execute URI schemes, or leak raw payload data over the network. |

### 1.1 Strict Input Sanitization Rules

Every payload entering the parser pipeline (whether from camera scan, image import, or desktop/web clipboard paste) MUST pass a shared pre-parser security gate before any format-specific parser runs:

1. **Payload Byte Length Cap:**
   - Reject any raw payload exceeding **4,096 bytes** (UTF-8 encoded) immediately with error code `payload_too_large` before running regexes or splitters.
   - Rationale: Standard QR Version 40 binary capacity is 2,953 bytes and PDF417 capacity is ~1,108 bytes (~1,850 alphanumeric chars); 4,096 bytes accommodates all valid QR/PDF417 payloads while mitigating ReDoS and memory abuse on pasted input.
2. **Character Encoding & Control-Character Rejection:**
   - Require valid UTF-8 for all text payloads (with a narrow, explicit ISO-8859-2 transcoding step only when raw bytes are supplied to the Slovenian UPN QR parser, immediately normalized to valid UTF-8).
   - Reject NUL (`0x00`), C0 control characters (`0x00–0x1F`) except `\n` (`0x0A`) and `\r` (`0x0D`) where the format permits line breaks, and C1/DEL control characters (`0x7F–0x9F`).
   - Strip or reject Unicode bidirectional override/isolate characters (`U+202A–U+202E`, `U+2066–U+2069`, `U+200E–U+200F`) to prevent visual UI spoofing of merchant names or amounts.
3. **URL & Scheme Allowlisting (SSRF / Injection Prevention):**
   - For URL-based fiscal receipt formats, accept **only `https://`** with an exact, hardcoded host allowlist per parser (e.g., `suf.purs.gov.rs`, `mapr.tax.gov.me`, `porezna.gov.hr`).
   - Reject `http://`, `javascript:`, `data:`, `file:`, `vbscript:`, `intent:`, `tel:`, `mailto:`, and arbitrary custom schemes.
   - Reject URLs containing embedded credentials (`user:pass@host`), IPv4/IPv6 literals, `localhost`/loopback, RFC 1918 / link-local / CGNAT addresses, or path traversal (`..`).
   - If an optional user-consented online verification fetch is ever invoked in a future slice, it MUST enforce strict timeouts, response size caps, and re-validate any HTTP redirect against the exact same host allowlist.
4. **Currency-Safe Integer Minor-Unit Parsing (No Floats):**
   - NEVER parse monetary strings with IEEE-754 floating-point (`double.parse`).
   - Parse decimal amounts deterministically via string/digit splitting into integer minor units (`int`, e.g., `para` or `cents`) using the currency's exact minor-unit scale (2 decimal places for `RSD`, `EUR`, `CHF`).
   - Reject negative values, zero amounts (when amount is present), `NaN`, `Infinity`, scientific notation (`1e5`), thousands separators, wrong decimal separator for the format, excess fractional digits (>2), and amounts exceeding safe bounds (e.g., `> 999,999,999.99`).
5. **CSV / Spreadsheet Formula-Injection Sanitization:**
   - Untrusted QR text fields (merchant name, payment purpose, reference) may start with spreadsheet formula triggers (`=`, `+`, `-`, `@`, `\t`, `\r`).
   - Parsers MUST store clean display text (with unsafe control/bidi characters removed) without silently corrupting legitimate names, AND any CSV export layer MUST enforce RFC 4180 quoting plus formula-prefix neutralization (prefixing cells starting with `=`, `+`, `-`, `@`, `\t`, or `\r` with `'`) when serializing to CSV/spreadsheet formats.
6. **Graceful Unknown-QR Fallback:**
   - Unrecognized payloads (e.g., Wi-Fi QR codes, vCards, plain URLs, marketing QR codes) MUST return a structured `QrParseResult.unsupported` without throwing exceptions, without opening links, and without persisting anything.

---

## 2. Priority 1 — Serbian Standards

Priority 1 targets Serbia first and forms the exact scope of `#28`.

### 2.1 NBS IPS QR (National Bank of Serbia Instant Payment Standard)

- **Authority:** National Bank of Serbia (*Narodna banka Srbije* — NBS), *Decision on General Rules for Executing Instant Credit Transfers* and *Technical Specification for Preparation and Printing of NBS IPS QR Code*.
- **Barcode Type:** QR Code (ISO/IEC 18004), UTF-8 (`C:1`), ECC Level M.
- **Classification:** `payment_intent` (unpaid payment instruction).
- **Offline-Parseable:** Yes — 100% deterministic offline parsing.

#### Syntax & Delimiters
- Pipe-delimited (`|`) `TAG:VALUE` pairs in a single payload string.
- No trailing pipe (`|`).
- Tag names are uppercase ASCII (`[A-Z]{1,2}`). The first `:` separates tag from value; values MUST NOT contain `|`.
- Duplicate tags MUST be rejected (`duplicate_tag`).

#### Field-by-Field Tag Specification

| Tag | Meaning (Serbian / English) | Requirement | Format & Validation Rules | Erwin Field Mapping |
| --- | --- | --- | --- | --- |
| `K` | *Kod* (Identification code) | **Mandatory** | Enum: `PR` (Invoice/Bill payment), `PT` (POS merchant-presented), `EK` (E-commerce), `PK` (POS customer-presented — *IPS Pokaži*). | Determines bill vs customer token. `PR`/`PT`/`EK` -> `payment_intent` draft; `PK` -> recognized as customer-presented banking token (not a merchant bill; warn and do not prefill as expense). |
| `V` | *Verzija* (Version) | **Mandatory** | Fixed `01` (2 ASCII digits). | Format version validation. |
| `C` | *Znakovni skup* (Character set) | **Mandatory** | Fixed `1` (UTF-8). Reject any other value. | Charset validation. |
| `R` | *Račun primaoca* (Payee account) | **Mandatory** (`PR`, `PT`, `EK`) | Exactly **18 digits** (`^[0-9]{18}$`), no hyphens. Normalized Serbian bank account: 3-digit bank code + 13-digit zero-padded account body + 2-digit ISO 7064 MOD 97-10 check digits. Must satisfy `BigInt.parse(r) % BigInt.from(97) == BigInt.one`. | Payee account metadata (`recipientAccount`). |
| `N` | *Naziv i mesto primaoca* (Payee name & address) | **Mandatory** (`PR`, `PT`, `EK`) | 1–70 UTF-8 characters (Serbian Latin `ČĆĐŠŽčćđšž` and Cyrillic `А–Ш, Ђ, Ј, Љ, Њ, Ћ, Џ` supported). May contain up to 3 lines separated by `\r\n` or `\n`. | Merchant / payee name (`merchantName`, first line as primary display name, full normalized text preserved). |
| `I` | *Iznos* (Currency & Amount) | **Mandatory** (`PT`, `EK`); **Optional** (`PR`) | `RSD` + decimal amount using **comma (`,`)** as decimal separator, no thousands separator. Max 18 chars total (`RSD` + up to 12 integer digits + `,` + 0–2 fractional digits). Examples: `RSD1500,50` -> `150050`, `RSD1500,5` -> `150050`, `RSD1500,` -> `150000`. Must be `> 0`. Reject `.` decimal separator, negative/zero amounts, >2 decimals, non-`RSD` currency. | `amountMinorUnits` (`int`, in *para*) + `currency: "RSD"`. |
| `P` | *Naziv i mesto platioca* (Payer name & address) | Optional | Max 70 UTF-8 characters, up to 3 lines (`\r\n` or `\n`). | Payer metadata (not required for expense entry). |
| `SF` | *Šifra plaćanja* (Payment code) | **Mandatory** (`PR`, `PT`, `EK`) | Exactly 3 digits (`^[12][0-9]{2}$`, e.g., `289` cashless citizen payment, `221` utilities/goods, `253` taxes/fees; `1xx` cash, `2xx` cashless). | Payment code metadata (`paymentCode`); optional category hint. |
| `S` | *Svrha plaćanja* (Payment purpose) | Optional | Max 35 UTF-8 characters. | Expense description / memo (`description`). |
| `RO` | *Poziv na broj odobrenja* (Creditor reference) | Optional | Max 25 characters. When structured, starts with 2-digit model (e.g., `97`, `00`, `11`) followed by up to 23 reference characters. | Payment reference (`reference`). |
| `RL` | *Referenca primaoca* (Payee reference) | Optional | Max 140 UTF-8 characters. | Extended invoice reference (`payeeReference`). |
| `RP` | *Referenca plaćanja* (POS/e-commerce payment ref) | Optional (`PT`, `EK`) | Exactly 19 digits (`^[0-9]{19}$`). | POS transaction reference (`posReference`). |

#### 18-Digit Account Normalization & Checksum Invariant
- Serbian domestic accounts are written in human-readable form as `BBB-M...M-KK` (3-digit bank code, 1–13 digit account number, 2-digit check number).
- In NBS IPS QR `R:`, the account MUST already be normalized to 18 digits with zero-padding on the left of the middle segment and no hyphens (e.g., `265-123-26` -> `265000000000012326`).
- Validation check: `KK = 98 - ((first16 * 100) mod 97)`, which is mathematically equivalent to `BigInt(18_digits) % 97 == 1`. Reject invalid lengths, non-digits, or failed MOD-97 check digits.

#### Serbian Decimal Comma Amount Parsing Invariant
- Input: `I:RSD1500,50`
- Steps:
  1. Verify prefix `RSD` (exact uppercase).
  2. Split remainder on `,` — MUST contain exactly one `,`.
  3. Integer part: `^[0-9]{1,12}$` (no leading zeros unless single `0`, no signs, no spaces).
  4. Fractional part: `^[0-9]{0,2}$` (right-pad with `'0'` to length 2: `""` -> `"00"`, `"5"` -> `"50"`, `"50"` -> `"50"`).
  5. Compute `minorUnits = int.parse(intPart) * 100 + int.parse(fracPartPadded)`.
  6. Reject if `minorUnits <= 0`.
- Float conversion (`double.parse`) is strictly forbidden.

---

### 2.2 Serbian eFiskalizacija Fiscal Receipt QR

- **Authority:** Tax Administration of the Republic of Serbia (*Poreska uprava Republike Srbije* — PURS), *Law on Fiscalization* (*Zakon o fiskalizaciji*, mandatory since May 1, 2022) and *Technical Guide for eFiskalizacija* (TaxCore / SUF architecture).
- **Barcode Type:** QR Code (ISO/IEC 18004).
- **Classification:** `fiscal_receipt` (proof of completed fiscalized purchase).
- **Offline-Parseable:** **Partially / Limited (URL validation & opaque verification token offline; merchant name, itemized lines, VAT breakdown, and authoritative receipt view are online-only).**

#### Verification URL Structure
Every production Serbian eFiskalizacija receipt QR encodes an HTTPS verification URL hosted by the Tax Administration's Invoice Management System (SUF — *Sistem za upravljanje fiskalizacijom*):

```text
https://suf.purs.gov.rs/v/?vl=<Base64Payload>
```

- **Production Allowlisted Host:** `suf.purs.gov.rs` (exact match, `https` only, path `/v/`, required non-empty query parameter `vl`).
- **Sandbox Host:** `suf.sandbox.suf.purs.gov.rs` — MUST NOT be treated as a valid production fiscal receipt (reject or flag explicitly as non-production sandbox receipt).
- **`vl` Parameter:** A URL-encoded Base64 binary structure (typically 300–1,024+ characters) generated by the Electronic Fiscal Device's Secure Element (TaxCore verification payload).

#### Offline vs. Online-Only Field Boundary

| Data Element | Available Offline from QR? | Notes & Offline-First Handling |
| --- | --- | --- |
| Fiscal receipt classification (`fiscal_receipt`) | **Yes (Deterministic)** | Confirmed by allowlisted URL `https://suf.purs.gov.rs/v/?vl=...` + structurally valid Base64 `vl` parameter within length cap. |
| Sanitized verification URL (`verificationUrl`) | **Yes (Deterministic)** | Stored as receipt reference metadata so the user can verify or view the official receipt later. |
| Binary `vl` payload metadata (TaxCore version, Secure Element UIDs, counters, encrypted internal data, RSA signature) | **Opaque / Version-Dependent** | Contains encrypted internal data (unreadable without TaxCore keys) and an RSA signature (verifiable only against PURS certificate chains). Header binary offsets vary by TaxCore version (`v3` etc.) and MUST NOT be guessed without official PURS test vectors. |
| Receipt total amount & timestamp | **Online-first / Manual fallback offline** | Authoritative total and timestamp are served by `suf.purs.gov.rs` when fetched online. Offline, Erwin MUST NOT guess or fabricate amounts—it opens the `fiscal_receipt` review draft with `offlineAmountAvailable: false` and prompts the user to enter the total manually (or optionally tap a user-initiated online fetch when connectivity is available). |
| Merchant trade name, store address, PIB, line items, VAT rates, payment method | **No (Online-only)** | Not present in plaintext inside the QR code; available only from the SUF verification page/API. |

#### Offline-First Guarantee for Erwin
1. Scanning or pasting a valid `https://suf.purs.gov.rs/v/?vl=...` QR code **NEVER triggers a background HTTP request**.
2. Erwin immediately validates the URL against the allowlist, verifies `vl` is well-formed non-empty Base64 within the 4,096-byte cap, and opens the editable review-before-save screen badged **Fiscal Receipt** with the sanitized `verificationUrl` attached and editable amount/merchant fields for instant offline logging.
3. If an online verification feature is added in a future slice, it MUST be triggered **only by an explicit user tap** (e.g., "Fetch receipt details from PURS"), restricted strictly to `https://suf.purs.gov.rs/v/`, with clear privacy disclosure and zero automatic retries in the background.

---

## 3. Priority 2 — Balkan & European Incremental Rollout Matrix

Priority 2 formats are scoped for incremental implementation in `#29`. Formats are categorized honestly by barcode type, specification openness, and offline parseability.

### 3.1 Summary Rollout Table

| Country / Region | Standard | Barcode Type | Classification | Offline-Parseable? | Priority / Rollout Notes |
| --- | --- | --- | --- | --- | --- |
| **Serbia** | NBS IPS QR (`K:PR`/`PT`/`EK`) | QR Code | `payment_intent` | **Yes (Full)** | **Priority 1 (`#28`)** — Primary target. |
| **Serbia** | eFiskalizacija (`suf.purs.gov.rs`) | QR Code | `fiscal_receipt` | **Partial (URL/badge offline; details online-only)** | **Priority 1 (`#28`)** — Offline-first fallback, no silent fetch. |
| **EU / SEPA** | EPC QR Code (`BCD` / `SCT`) | QR Code | `payment_intent` | **Yes (Full)** | **Priority 2 (`#29`)** — Open EPC069-12 spec, EUR. |
| **Croatia** | HUB-3A (`HRVHUB30`) | **PDF417 (2D, NOT QR!)** | `payment_intent` | **Yes (Full)** | **Priority 2 (`#29`)** — Requires `BarcodeFormat.pdf417` in camera scanner; EUR cents. |
| **Croatia** | Fiskalizacija (`porezna.gov.hr/rn`) | QR Code | `fiscal_receipt` | **Partial (URL `izn`/`datv` params; merchant/items online-only)** | **Priority 2 (`#29`, optional)** — Online-only merchant/items; allowlisted host `porezna.gov.hr`. |
| **Slovenia** | UPN QR (`UPNQR`) | QR Code | `payment_intent` | **Yes (Full)** | **Priority 2 (`#29`)** — Open ZBS spec, ISO-8859-2/UTF-8, EUR cents. |
| **Switzerland / LI** | Swiss QR-bill (`SPC`) | QR Code | `payment_intent` | **Yes (Full)** | **Priority 2 (`#29`)** — Open SIX spec, CHF/EUR. |
| **Montenegro** | EFI Fiscal Receipt (`mapr.tax.gov.me`) | QR Code | `fiscal_receipt` | **Partial (`prc`, `crtd`, `tin` readable offline in query params; merchant/items online-only)** | **Priority 2 (`#29`, candidate)** — Explicit query params; allowlisted host `mapr.tax.gov.me`. |
| **Bosnia & Herzegovina** | Entity eFiskalizacija (RS / FBiH) | QR Code | `fiscal_receipt` | **No (Online-only verification URLs; entity-split)** | **Deferred** — No single unified nationwide offline-parseable receipt or payment QR spec. |
| **Albania** | e-Fiskalizimi (`efiskalizimi-app.tatime.gov.al`) | QR Code | `fiscal_receipt` | **Partial (query params similar to ME EFI; merchant/items online-only)** | **Deferred** — Verify official Albanian Tax Administration URL schema before enabling. |
| **Bulgaria** | NRA Ordinance N-18 Receipt QR | QR Code | `fiscal_receipt` | **Partial (5 asterisk-delimited fields: FM, receipt#, date, time, total; no merchant/items)** | **Deferred** — Verify against official NRA Annex 22 test vectors before enabling; no open national payment QR spec. |
| **North Macedonia** | UJP Fiscal Receipt (`MojDDV`) | QR Code | `fiscal_receipt` | **No (Online/app-bound verification; no open offline spec)** | **Not Planned** — Lacks open offline-parseable specification. |
| **Romania** | — (RoPay emerging) | QR Code | — | **No** | **Not Planned** — No open offline-parseable consumer receipt or bill QR spec yet. |
| **Greece** | AADE myDATA / e-Send; IRIS | QR Code | `fiscal_receipt` (AADE) | **No (Online-only URLs; IRIS is bank-app closed)** | **Not Planned** — No open offline-parseable receipt or bill QR spec. |

---

### 3.2 Detailed Priority 2 Specifications (Verified Open Standards)

#### A. EPC QR Code (SEPA Credit Transfer — `BCD`)
- **Authority:** European Payments Council (EPC069-12, v2.1 / v3.x).
- **Barcode Type:** QR Code (max 331 bytes, ECC M).
- **Classification:** `payment_intent`.
- **Structure:** Newline-delimited (`\n` or `\r\n`), up to 12 lines:
  1. `BCD` (Service Tag, mandatory)
  2. `001` or `002` (Version, mandatory; `002` makes BIC optional for EEA IBANs)
  3. Character Set: `1` (UTF-8), `2`–`8` (ISO 8859 variants; `1` preferred)
  4. `SCT` (Identification, mandatory)
  5. BIC (8 or 11 chars; mandatory in `001`, optional in `002`)
  6. Beneficiary Name (mandatory, max 70 chars)
  7. Beneficiary IBAN (mandatory, valid ISO 13616 MOD-97 IBAN, max 34 chars)
  8. Amount (optional): `EUR` + decimal with **dot (`.`)** (e.g., `EUR42.75`, range `EUR0.01`–`EUR999999999.99`, max 2 decimals -> integer euro-cents)
  9. Purpose (optional, 4-char ISO 20022 code)
  10. Structured Remittance Reference (optional, ISO 11649, max 35 chars; mutually exclusive with line 11)
  11. Unstructured Remittance Text (optional, max 140 chars; mutually exclusive with line 10)
  12. Beneficiary-to-Originator Information (optional, max 70 chars)

#### B. Croatian HUB-3A (`HRVHUB30`)
- **Authority:** Croatian Banking Association (*Hrvatska udruga banaka* — HUB).
- **Barcode Type:** **PDF417 2D stacked barcode (NOT a QR code).**
  - **Scanner Implication:** The Flutter camera module MUST enable `BarcodeFormat.pdf417` alongside `BarcodeFormat.qrCode`, and the scan overlay should guide users for wide rectangular barcodes.
- **Classification:** `payment_intent`.
- **Structure:** Newline-delimited (`\n`, LF), UTF-8, 14 lines:
  1. Header: `HRVHUB30` (fixed)
  2. Currency: `EUR` (3 chars; reject deprecated `HRK` or flag unsupported currency)
  3. Amount: **15-digit zero-padded integer in euro-cents** (e.g., `000000000012345` -> `12345` minor units = `123.45 EUR`; `000000000000000` = unspecified)
  4. Payer Name (max 30)
  5. Payer Street & Number (max 27)
  6. Payer Postal Code & City (max 27)
  7. Recipient Name (max 25)
  8. Recipient Street & Number (max 25)
  9. Recipient Postal Code & City (max 27)
  10. Recipient IBAN (21 chars for `HR` IBAN, ISO 13616 MOD-97 validated)
  11. Payment Model (4 chars, e.g., `HR00`, `HR01`, `HR99`)
  12. Reference Number (max 22 chars)
  13. Purpose Code (4 chars, ISO 20022)
  14. Payment Description (max 35 chars)
- **Croatian Fiscalization Receipt QR (separate from HUB-3A):**
  - URL on Croatian fiscal receipts: `https://porezna.gov.hr/rn?jir=<UUID>&datv=<YYYYMMDD_HHMM>&izn=<amount_with_comma>` (or `zki=` when issued offline).
  - Classification: `fiscal_receipt`. Merchant name and line items are **online-only** at `porezna.gov.hr`.

#### C. Slovenian UPN QR (`UPNQR`)
- **Authority:** Bank Association of Slovenia (*Združenje bank Slovenije* — ZBS).
- **Barcode Type:** QR Code (Version 15, ECC M).
- **Classification:** `payment_intent`.
- **Encoding:** Officially **ISO-8859-2** (many modern mobile scanners emit UTF-8; parser accepts UTF-8 strings and supports ISO-8859-2 decoding when raw bytes are provided).
- **Structure:** Newline-delimited (`\n`, LF), 19 data lines + line 20 control sum:
  1. `UPNQR` (fixed header)
  2. Payer IBAN (empty)
  3. Deposit (`X` or empty)
  4. Withdraw (`X` or empty)
  5. Payer Reference (empty)
  6. Payer Name (max 33)
  7. Payer Street (max 33)
  8. Payer City (max 33)
  9. Amount: **11-digit zero-padded integer in euro-cents** (e.g., `00000008950` -> `8950` minor units = `89.50 EUR`, or empty if payer enters amount)
  10. Payment Date (`DD.MM.YYYY` or empty)
  11. Urgent (`X` or empty)
  12. Purpose Code (4-char ISO 20022, e.g., `GDSV`)
  13. Payment Purpose (max 42)
  14. Payment Deadline (`DD.MM.YYYY` or empty)
  15. Recipient IBAN (19 chars, `SI56` + 15 digits, ISO 13616 MOD-97 validated)
  16. Recipient Reference (max 26, e.g., `SI00...`)
  17. Recipient Name (max 33)
  18. Recipient Street (max 33)
  19. Recipient City (max 33)
  20. Control Sum: 3-digit zero-padded sum of character lengths of lines 1–19 including each trailing `\n`.

#### D. Swiss QR-bill (`SPC`)
- **Authority:** SIX Interbank Clearing AG (*Swiss Implementation Guidelines QR-bill*, v2.2 / v2.3).
- **Barcode Type:** QR Code (UTF-8, ECC M).
- **Classification:** `payment_intent`.
- **Structure:** Newline-delimited (`\r\n` or `\n`), structured 31+ lines:
  - Line 1: `SPC` (fixed)
  - Line 2: `0200` (fixed version)
  - Line 3: `1` (UTF-8)
  - Line 4: Creditor IBAN / QR-IBAN (`CH` or `LI`, 21 chars, MOD-97 validated)
  - Lines 5–11: Creditor Address (`S` structured or `K` combined + Name, Street/Line1, Building/Line2, Postal Code, City, Country)
  - Lines 12–18: Ultimate Creditor (reserved/empty)
  - Line 19: Amount (optional, dot `.` decimal, 2 fractional digits -> integer minor units)
  - Line 20: Currency (`CHF` or `EUR`)
  - Lines 21–27: Ultimate Debtor (optional)
  - Line 28: Reference Type (`QRR`, `SCOR`, or `NON`)
  - Line 29: Reference
  - Line 30: Unstructured Message (max 140 chars)
  - Line 31: Trailer `EPD` (mandatory)
  - Lines 32+: Optional billing info / alternative procedures

#### E. Montenegrin EFI Fiscal Receipt QR (`mapr.tax.gov.me`)
- **Authority:** Revenue and Customs Administration of Montenegro (*Uprava prihoda i carina Crne Gore* — EFI).
- **Barcode Type:** QR Code.
- **Classification:** `fiscal_receipt`.
- **URL Structure:**
  `https://mapr.tax.gov.me/ic/#/verify?iic=<32hex>&tin=<PIB>&crtd=<ISO8601>&ord=<int>&bu=<code10>&cr=<code10>&sw=<code10>&prc=<decimal_eur>`
- **Offline-Readable Query Parameters:** `prc` (total price in EUR with dot `.` decimal -> integer euro-cents), `crtd` (receipt timestamp), `tin` (merchant tax ID), `iic` (issuer invoice code).
- **Online-Only:** Merchant display name, store address, and line items require online verification at `mapr.tax.gov.me` (never fetched silently).

---

## 4. Sanitized Synthetic Test Fixture Schema & Catalog

Downstream parser test suites (`app/test/fixtures/qr/` in `#28` and `#29`) MUST use strictly synthetic, non-PII fixtures conforming to the JSON schema below. Real personal names, real bank accounts, real PIB/JMBG identifiers, and live customer invoices MUST NEVER be committed.

### 4.1 Fixture JSON Schema

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "title": "ErwinQrParserFixture",
  "type": "object",
  "required": ["id", "format", "barcodeType", "rawPayload", "expected"],
  "properties": {
    "id": { "type": "string", "pattern": "^[a-z0-9_]+$" },
    "description": { "type": "string" },
    "format": {
      "type": "string",
      "enum": [
        "nbs_ips_qr",
        "rs_efiskalizacija",
        "epc_sepa_qr",
        "hr_hub3a",
        "si_upn_qr",
        "ch_qr_bill",
        "me_efi_qr",
        "unknown"
      ]
    },
    "barcodeType": { "type": "string", "enum": ["qr", "pdf417"] },
    "rawPayload": { "type": "string" },
    "rawPayloadGenerator": {
      "type": "object",
      "description": "Optional deterministic generator for oversized payloads (e.g. repeatChar + byteLength) so fixtures stay readable in git.",
      "properties": {
        "repeatChar": { "type": "string", "minLength": 1, "maxLength": 1 },
        "byteLength": { "type": "integer", "minimum": 1 }
      }
    },
    "expected": {
      "type": "object",
      "required": ["status", "networkFetchAttempted", "autoExecutePayment"],
      "properties": {
        "status": { "type": "string", "enum": ["parsed", "rejected", "unsupported"] },
        "classification": { "type": ["string", "null"], "enum": ["payment_intent", "fiscal_receipt", null] },
        "errorCode": { "type": ["string", "null"] },
        "merchantName": { "type": ["string", "null"] },
        "recipientAccount": { "type": ["string", "null"] },
        "amountMinorUnits": { "type": ["integer", "null"] },
        "currency": { "type": ["string", "null"] },
        "description": { "type": ["string", "null"] },
        "reference": { "type": ["string", "null"] },
        "verificationUrl": { "type": ["string", "null"] },
        "offlineAmountAvailable": { "type": "boolean" },
        "requiresUserConsentForNetwork": { "type": "boolean" },
        "csvExportNeutralizedMerchantName": { "type": ["string", "null"] },
        "networkFetchAttempted": { "type": "boolean", "const": false },
        "autoExecutePayment": { "type": "boolean", "const": false }
      }
    }
  }
}
```

### 4.2 Sanitized Synthetic Fixtures (8 Examples: 5 Valid, 3 Malformed/Malicious)

All account numbers and IBANs below are synthetic and mathematically valid under ISO 7064 MOD 97-10.

```json
[
  {
    "id": "nbs_ips_valid_rsd_comma",
    "description": "Valid Serbian NBS IPS QR (K:PR) with RSD comma decimal amount and valid MOD-97 18-digit account.",
    "format": "nbs_ips_qr",
    "barcodeType": "qr",
    "rawPayload": "K:PR|V:01|C:1|R:265000000000012326|N:Primer Komunalije DOO\nBeograd|I:RSD1500,50|P:Test Korisnik\nNovi Sad|SF:289|S:Racun za april 2026|RO:971234567890",
    "expected": {
      "status": "parsed",
      "classification": "payment_intent",
      "errorCode": null,
      "merchantName": "Primer Komunalije DOO",
      "recipientAccount": "265000000000012326",
      "amountMinorUnits": 150050,
      "currency": "RSD",
      "description": "Racun za april 2026",
      "reference": "971234567890",
      "verificationUrl": null,
      "offlineAmountAvailable": true,
      "requiresUserConsentForNetwork": false,
      "networkFetchAttempted": false,
      "autoExecutePayment": false
    }
  },
  {
    "id": "nbs_ips_valid_serbian_diacritics",
    "description": "Valid NBS IPS QR with Serbian Latin diacritics and trailing-comma integer RSD amount (RSD2499,).",
    "format": "nbs_ips_qr",
    "barcodeType": "qr",
    "rawPayload": "K:PR|V:01|C:1|R:160000000000045666|N:Čista Životna Sredina Šabac\nĐure Jakšića 5|I:RSD2499,|SF:221|S:Članarina i održavanje|RO:00202604",
    "expected": {
      "status": "parsed",
      "classification": "payment_intent",
      "errorCode": null,
      "merchantName": "Čista Životna Sredina Šabac",
      "recipientAccount": "160000000000045666",
      "amountMinorUnits": 249900,
      "currency": "RSD",
      "description": "Članarina i održavanje",
      "reference": "00202604",
      "verificationUrl": null,
      "offlineAmountAvailable": true,
      "requiresUserConsentForNetwork": false,
      "networkFetchAttempted": false,
      "autoExecutePayment": false
    }
  },
  {
    "id": "rs_efiskalizacija_valid_offline_fallback",
    "description": "Valid Serbian eFiskalizacija HTTPS verification URL; classified as fiscal_receipt with zero network calls and manual offline amount fallback.",
    "format": "rs_efiskalizacija",
    "barcodeType": "qr",
    "rawPayload": "https://suf.purs.gov.rs/v/?vl=A1NZTlRIRVRJQ19URVNUX1BBWUxPQURfRUZJU0tBTElaQUNJSkFfVjM%3D",
    "expected": {
      "status": "parsed",
      "classification": "fiscal_receipt",
      "errorCode": null,
      "merchantName": null,
      "recipientAccount": null,
      "amountMinorUnits": null,
      "currency": "RSD",
      "description": null,
      "reference": null,
      "verificationUrl": "https://suf.purs.gov.rs/v/?vl=A1NZTlRIRVRJQ19URVNUX1BBWUxPQURfRUZJU0tBTElaQUNJSkFfVjM%3D",
      "offlineAmountAvailable": false,
      "requiresUserConsentForNetwork": true,
      "networkFetchAttempted": false,
      "autoExecutePayment": false
    }
  },
  {
    "id": "epc_sepa_valid_eur",
    "description": "Valid EPC SEPA Credit Transfer QR (BCD v002, UTF-8) with dot-decimal EUR amount.",
    "format": "epc_sepa_qr",
    "barcodeType": "qr",
    "rawPayload": "BCD\n002\n1\nSCT\n\nExample Energy GmbH\nDE89370400440532013000\nEUR42.75\nGDDS\n\nInvoice 2026-0412\n",
    "expected": {
      "status": "parsed",
      "classification": "payment_intent",
      "errorCode": null,
      "merchantName": "Example Energy GmbH",
      "recipientAccount": "DE89370400440532013000",
      "amountMinorUnits": 4275,
      "currency": "EUR",
      "description": "Invoice 2026-0412",
      "reference": null,
      "verificationUrl": null,
      "offlineAmountAvailable": true,
      "requiresUserConsentForNetwork": false,
      "networkFetchAttempted": false,
      "autoExecutePayment": false
    }
  },
  {
    "id": "si_upn_valid_eur",
    "description": "Valid Slovenian UPN QR with 11-digit zero-padded euro-cent amount and exact 3-digit control sum (203).",
    "format": "si_upn_qr",
    "barcodeType": "qr",
    "rawPayload": "UPNQR\n\n\n\n\nAna Novak\nSlovenska cesta 10\n1000 Ljubljana\n00000008950\n\n\nGDSV\nKomunalne storitve 04/2026\n25.04.2026\nSI56020170014356205\nSI00123456-2026\nPrimer Podjetje d.o.o.\nDunajska cesta 20\n1000 Ljubljana\n203",
    "expected": {
      "status": "parsed",
      "classification": "payment_intent",
      "errorCode": null,
      "merchantName": "Primer Podjetje d.o.o.",
      "recipientAccount": "SI56020170014356205",
      "amountMinorUnits": 8950,
      "currency": "EUR",
      "description": "Komunalne storitve 04/2026",
      "reference": "SI00123456-2026",
      "verificationUrl": null,
      "offlineAmountAvailable": true,
      "requiresUserConsentForNetwork": false,
      "networkFetchAttempted": false,
      "autoExecutePayment": false
    }
  },
  {
    "id": "malformed_oversized_payload",
    "description": "Oversized payload exceeding 4096-byte security cap; must be rejected before regex/parser execution.",
    "format": "unknown",
    "barcodeType": "qr",
    "rawPayload": "",
    "rawPayloadGenerator": {
      "repeatChar": "A",
      "byteLength": 4097
    },
    "expected": {
      "status": "rejected",
      "classification": null,
      "errorCode": "payload_too_large",
      "merchantName": null,
      "recipientAccount": null,
      "amountMinorUnits": null,
      "currency": null,
      "description": null,
      "reference": null,
      "verificationUrl": null,
      "offlineAmountAvailable": false,
      "requiresUserConsentForNetwork": false,
      "networkFetchAttempted": false,
      "autoExecutePayment": false
    }
  },
  {
    "id": "malformed_nbs_ips_invalid_amount_and_currency",
    "description": "Malformed NBS IPS QR using dot decimal separator, negative sign, and non-RSD currency; must be rejected without float parsing.",
    "format": "nbs_ips_qr",
    "barcodeType": "qr",
    "rawPayload": "K:PR|V:01|C:1|R:265000000000012326|N:Primer DOO|I:USD-12.345|SF:289|S:Invalid amount",
    "expected": {
      "status": "rejected",
      "classification": null,
      "errorCode": "invalid_amount",
      "merchantName": null,
      "recipientAccount": null,
      "amountMinorUnits": null,
      "currency": null,
      "description": null,
      "reference": null,
      "verificationUrl": null,
      "offlineAmountAvailable": false,
      "requiresUserConsentForNetwork": false,
      "networkFetchAttempted": false,
      "autoExecutePayment": false
    }
  },
  {
    "id": "malicious_untrusted_scheme_and_csv_injection",
    "description": "Untrusted non-HTTPS scheme (javascript:) must be rejected immediately; companion CSV formula-injection string (=CMD|...) documents export neutralization invariant.",
    "format": "unknown",
    "barcodeType": "qr",
    "rawPayload": "javascript:alert(document.cookie)//https://suf.purs.gov.rs/v/?vl=AAAA",
    "expected": {
      "status": "rejected",
      "classification": null,
      "errorCode": "untrusted_url_scheme",
      "merchantName": null,
      "recipientAccount": null,
      "amountMinorUnits": null,
      "currency": null,
      "description": null,
      "reference": null,
      "verificationUrl": null,
      "offlineAmountAvailable": false,
      "requiresUserConsentForNetwork": false,
      "csvExportNeutralizedMerchantName": "'=CMD|' /C calc'!A0",
      "networkFetchAttempted": false,
      "autoExecutePayment": false
    }
  }
]
```

---

## 5. Primary Official References

1. **National Bank of Serbia (NBS) — NBS IPS QR Code:**  
   *Decision on General Rules for Executing Instant Credit Transfers* and *Technical Specification for Preparation and Printing of NBS IPS QR Code* — `https://ips.nbs.rs/` (National Bank of Serbia official IPS portal & QR generator/validator).
2. **Tax Administration of the Republic of Serbia (PURS) — eFiskalizacija:**  
   *Law on Fiscalization* (*Zakon o fiskalizaciji*) and *Technical Guide for eFiskalizacija* (SUF verification portal `https://suf.purs.gov.rs/` and developer documentation at `https://tap.sandbox.suf.purs.gov.rs/`).
3. **European Payments Council (EPC) — SEPA Credit Transfer QR Code:**  
   *Quick Response Code: Guidelines to Enable the Data Capture for the Initiation of a SEPA Credit Transfer* (Document EPC069-12) — `https://www.europeanpaymentscouncil.eu/`.
4. **Croatian Banking Association (HUB) — HUB-3A 2D Barcode:**  
   *HUB 3A 2D Barcode Specification (PDF417)* — `https://www.hub.hr/`; Croatian Tax Administration *Fiskalizacija* QR receipt specification — `https://www.porezna-uprava.hr/`.
5. **Bank Association of Slovenia (ZBS) — UPN QR:**  
   *Technical Standard for UPN QR Form* (*Tehnični standard za obrazec UPN QR*) — `https://www.upn-qr.si/`.
6. **SIX Interbank Clearing AG — Swiss QR-bill:**  
   *Swiss Implementation Guidelines QR-bill* (v2.2 / v2.3) — `https://www.paymentstandards.ch/`.
7. **Revenue and Customs Administration of Montenegro — EFI:**  
   *Electronic Fiscalization (EFI) Verification Portal & Technical Specification* — `https://mapr.tax.gov.me/`.

---

## 6. Downstream Parser Invariants (`#28` & `#29`)

Every parser implementation in `#28` (Serbian Priority 1) and `#29` (Balkan & European Priority 2) MUST uphold these non-negotiable invariants:

1. **Registry & Determinism (`QrPayloadParserRegistry`):**
   - Pure Dart functions with zero Flutter UI imports and zero network/disk side effects.
   - Shared pre-parser gate enforces the 4,096-byte length cap, UTF-8/control-char/bidi sanitization, and scheme checks before dispatching to format parsers.
   - Parsers are tried in deterministic priority order; ambiguous or partially valid payloads MUST fail closed (`rejected`), never silently misclassify.
2. **Strict Classification Preservation:**
   - `nbs_ips_qr`, `epc_sepa_qr`, `hr_hub3a`, `si_upn_qr`, and `ch_qr_bill` MUST ALWAYS return `classification = payment_intent`.
   - `rs_efiskalizacija`, `me_efi_qr`, and `hr_fiskalizacija` MUST ALWAYS return `classification = fiscal_receipt`.
   - The review-before-save UI MUST display a distinct, non-dismissible badge for `payment_intent` ("Payment Intent — Unpaid Instruction, Not a Paid Receipt") and require explicit user confirmation before persisting.
3. **Zero Silent Network Calls & Zero Payment Execution:**
   - Parsing a QR payload MUST NEVER initiate HTTP requests, DNS lookups, or external URL launches.
   - Erwin MUST NEVER construct or open banking deep-links or execute money transfers.
4. **Integer Minor-Unit Money Representation:**
   - All parsed amounts MUST be represented as integer minor units (`int`) paired with an uppercase ISO 4217 3-letter currency code (`RSD`, `EUR`, `CHF`), parsed without `double`.
5. **Cross-Platform Parity & Scanner Capabilities:**
   - Mobile platforms support camera scanning (QR in `#28`, plus PDF417 enabled when Croatian HUB-3A is added in `#29`) with graceful permission-denial handling.
   - Desktop and web platforms support image-file import and raw payload paste through the exact same `QrPayloadParserRegistry` pipeline.
6. **Test Coverage Bar:**
   - Every parser registered in `#28` and `#29` MUST be backed by sanitized positive and negative/malicious fixture unit tests under `app/test/fixtures/qr/` conforming to Section 4's schema.
