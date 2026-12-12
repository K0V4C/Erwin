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
| `fiscal_receipt` | **Fiscal receipt verification candidate / proof of completed purchase** issued by a tax authority / Electronic Fiscal Device (e.g., Serbian eFiskalizacija, Montenegrin EFI, Croatian Fiskalizacija). **Important:** An offline URL/shape match alone identifies an *unverified verification URL candidate*, NOT cryptographic proof that a sale completed. | Opens an editable review-before-save draft visibly badged **"Fiscal Receipt (Unverified Offline Candidate)"** (or **"Fiscal Receipt"** once verified), populating only fields deterministically verified offline and preserving the sanitized verification URL as metadata. | MUST NEVER make silent background network requests to tax portals. If amount or merchant details are unavailable offline, MUST allow manual entry (and only fetch online if the user explicitly opts in via a per-action button). |
| `unknown` / `invalid` | Unrecognized, malformed, oversized, or disallowed payload. | Display a calm, non-alarming fallback ("Unsupported QR code format") with a quick action to enter an expense manually. | MUST NEVER crash, follow embedded URLs, execute URI schemes, or leak raw payload data over the network. |

### 1.1 Strict Input Sanitization Rules

Every payload entering the parser pipeline (whether from camera scan, image import, or desktop/web clipboard paste) MUST pass a shared pre-parser security gate before any format-specific parser runs:

1. **Payload Byte Length Cap:**
   - Reject any raw payload exceeding **4,096 bytes** (UTF-8 encoded) immediately with error code `payload_too_large` before running regexes or splitters.
   - Rationale: Standard QR Version 40 binary capacity is 2,953 bytes and PDF417 capacity is ~1,108 bytes (~1,850 alphanumeric chars); 4,096 bytes accommodates all valid QR/PDF417 payloads while mitigating ReDoS and memory abuse on pasted input.
2. **Character Encoding & Control-Character Rejection:**
   - Require valid **UTF-8** for all text payloads at the shared gate.
   - **Legacy Charset Boundary:** Only Slovenian UPN QR (`UPNQR`) supports an explicit pre-gate ISO-8859-2 -> UTF-8 transcoding adapter when raw scanner bytes are supplied (immediately normalized to valid UTF-8 before parsing). Legacy non-UTF-8 charsets in EPC QR (`2`–`8`, ISO 8859 variants) are **explicitly deferred** in `#29` and rejected with `unsupported_charset` rather than silently misdecoded.
   - Reject NUL (`0x00`), C0 control characters (`0x00–0x1F`) except `\n` (`0x0A`) and `\r` (`0x0D`) where the format permits line breaks, and C1/DEL control characters (`0x7F–0x9F`).
   - Strip or reject Unicode bidirectional override/isolate characters (`U+202A–U+202E`, `U+2066–U+2069`, `U+200E–U+200F`) to prevent visual UI spoofing of merchant names or amounts.
3. **URL & Scheme Allowlisting (SSRF / Injection Prevention):**
   - For URL-based fiscal receipt formats, accept **only `https://`** with an exact, hardcoded host allowlist per parser (e.g., `suf.purs.gov.rs`, `mapr.tax.gov.me`, `porezna.gov.hr`).
   - Reject `http://`, `javascript:`, `data:`, `file:`, `vbscript:`, `intent:`, `tel:`, `mailto:`, and arbitrary custom schemes.
   - Reject URLs containing embedded credentials (`user:pass@host`), IPv4/IPv6 literals, `localhost`/loopback, RFC 1918 / link-local / CGNAT addresses, or path traversal (`..`).
   - If an optional user-consented online verification fetch is ever invoked in a future slice, it MUST enforce strict timeouts, response size caps, and re-validate any HTTP redirect against the exact same host allowlist.
4. **Currency-Safe Integer Minor-Unit Parsing (No Floats) & Per-Format Amount Caps:**
   - NEVER parse monetary strings with IEEE-754 floating-point (`double.parse`).
   - Parse decimal amounts deterministically via string/digit splitting into signed 64-bit integer minor units (`int`, e.g., *para* or *cents*) using the currency's exact minor-unit scale (2 decimal places for `RSD`, `EUR`, `CHF`).
   - Reject negative values, zero amounts (when an amount field is present and required to be positive), `NaN`, `Infinity`, scientific notation (`1e5`), thousands separators, wrong decimal separator for the format, and excess fractional digits (>2).
   - **Unified Per-Format Maximum Amount Caps** (each parser enforces its own documented specification ceiling—no conflicting global magic cap):
     - **NBS IPS QR (`K:PR`):** `RSD0,01` to `RSD999999999999,99` (`1` to `99,999,999,999,999` para; 12 integer digits + 2 fractional digits per NBS specification).
     - **EPC SEPA QR (`BCD`):** `EUR0.01` to `EUR999999999.99` (`1` to `99,999,999,999` euro-cents per EPC069-12 §4.1).
     - **Croatian HUB-3A (`HRVHUB30`):** `000000000000001` to `099999999999999` (`1` to `99,999,999,999,999` euro-cents; `000000000000000` = unspecified).
     - **Slovenian UPN QR (`UPNQR`):** `00000000001` to `99999999999` (`1` to `99,999,999,999` euro-cents; 11 digits, or empty = unspecified).
     - **Swiss QR-bill (`SPC`):** `0.01` to `999999999.99` (`1` to `99,999,999,999` minor units in `CHF`/`EUR` per SIX QR-bill v2.2/v2.3, or empty = unspecified).
5. **CSV / Spreadsheet Formula-Injection Sanitization:**
   - Untrusted QR text fields (merchant name, payment purpose, reference) may start with spreadsheet formula triggers (`=`, `+`, `-`, `@`, `\t`, `\r`).
   - Parsers MUST store clean display text (with unsafe control/bidi characters removed) without silently corrupting legitimate names, AND any CSV export layer MUST enforce RFC 4180 quoting plus formula-prefix neutralization (prefixing cells starting with `=`, `+`, `-`, `@`, `\t`, or `\r` with `'`) when serializing to CSV/spreadsheet formats.
6. **Graceful Unknown-QR Fallback:**
   - Unrecognized payloads (e.g., Wi-Fi QR codes, vCards, plain URLs, marketing QR codes) MUST return a structured `QrParseResult.unsupported` without throwing exceptions, without opening links, and without persisting anything.

---

## 2. Priority 1 — Serbian Standards

Priority 1 targets Serbia first and forms the exact scope of `#28`.

### 2.1 NBS IPS QR — Bill/Invoice Payment (`K:PR`)

- **Primary Specification:** National Bank of Serbia (*Narodna banka Srbije* — NBS), *Decision on General Rules for Executing Instant Credit Transfers* (*Odluka o opštim pravilima za izvršavanje instant transfera odobrenja*, Official Gazette of RS No. 65/2018, as amended) and *Technical Specification for Preparation and Printing of NBS IPS QR Code on Bills/Invoices* (*Tehnička specifikacija za pripremu i štampanje NBS IPS QR koda*, §2–§4, Ref. [1]).
- **Barcode Type:** QR Code (ISO/IEC 18004), UTF-8 (`C:1`), ECC Level M.
- **Classification:** `payment_intent` (unpaid payment instruction).
- **Offline-Parseable:** Yes — 100% deterministic offline parsing.

#### Scope Boundary: `K:PR` Only in Priority 1 (`#28`)
- Priority 1 (`#28`) implements **exclusively the published bill/invoice grammar (`K:PR` — *Plaćanje računa*)**.
- Other NBS IPS protocol codes—POS merchant-presented (`K:PT`), e-commerce (`K:EK`), and customer-presented *IPS Pokaži* (`K:PK`, which uses separate tags such as `RP`, `O`, `JS`)—are **deferred / out-of-scope for `#28`** because they follow separate POS/e-commerce/customer-token specifications. If scanned in `#28`, any `K` value other than `PR` MUST be returned as `unsupported` (and `K:PK` MUST NEVER be parsed as a merchant bill or expense).

#### Syntax & Delimiters (NBS Technical Specification §3)
- Pipe-delimited (`|`) `TAG:VALUE` pairs in a single payload string.
- No trailing pipe (`|`).
- Tag names are uppercase ASCII (`[A-Z]{1,2}`). The first `:` separates tag from value; values MUST NOT contain `|`.
- Duplicate tags MUST be rejected (`duplicate_tag`). Unknown tags outside the `K:PR` bill set (`K`, `V`, `C`, `R`, `N`, `I`, `P`, `SF`, `S`, `RO`, `RL`) MUST be rejected (`unknown_tag`) in strict `K:PR` mode.

#### Field-by-Field Tag Specification (`K:PR`, NBS Technical Specification §4)

| Tag | Meaning (Serbian / English) | Requirement (`K:PR`) | Format & Validation Rules | Erwin Field Mapping |
| --- | --- | --- | --- | --- |
| `K` | *Kod* (Identification code) | **Mandatory** | Fixed `PR` for Priority 1 (`#28`). Any other code (`PT`, `EK`, `PK`) returns `unsupported`. | Protocol gate (`nbs_ips_qr`). |
| `V` | *Verzija* (Version) | **Mandatory** | Fixed `01` (2 ASCII digits). | Format version validation. |
| `C` | *Znakovni skup* (Character set) | **Mandatory** | Fixed `1` (UTF-8). Reject any other value. | Charset validation. |
| `R` | *Račun primaoca* (Payee account) | **Mandatory** | Exactly **18 digits** (`^[0-9]{18}$`), no hyphens. Normalized Serbian bank account: 3-digit bank code + 13-digit zero-padded account body + 2-digit check (`KK`). Must pass exact `KK == 98 - ((first16 * 100) mod 97)` check (`KK` in `02..98`). | Payee account metadata (`recipientAccount`). |
| `N` | *Naziv i mesto primaoca* (Payee name & address) | **Mandatory** | 1–70 UTF-8 characters (Serbian Latin `ČĆĐŠŽčćđšž` and Cyrillic `А–Ш, Ђ, Ј, Љ, Њ, Ћ, Џ` supported). Up to 3 lines separated by `\r\n` or `\n`. | Merchant / payee name (`merchantName`, first line as primary display name, full normalized text preserved). |
| `I` | *Iznos* (Currency & Amount) | **Optional** (`K:PR`) | **Omitted** when bill has no prefilled amount (`amountMinorUnits: null`, `offlineAmountAvailable: false`, manual entry in review UI). **When present:** `RSD` + decimal amount using **comma (`,`)** as decimal separator, no thousands separator. Max 18 chars (`RSD` + 1–12 integer digits + `,` + 0–2 fractional digits). Examples: `RSD1500,50` -> `150050`, `RSD1500,5` -> `150050`, `RSD1500,` -> `150000`. Must be `> 0`; reject empty `I:`, zero (`RSD0,00`/`RSD0,`), `.` separator, negative values, >2 decimals, or non-`RSD` currency. | `amountMinorUnits` (`int?`, in *para*) + `currency: "RSD"`. |
| `P` | *Naziv i mesto platioca* (Payer name & address) | Optional | Max 70 UTF-8 characters, up to 3 lines (`\r\n` or `\n`). | Payer metadata (not required for expense entry). |
| `SF` | *Šifra plaćanja* (Payment code) | **Mandatory** | Exactly 3 digits (`^[12][0-9]{2}$`, e.g., `289` cashless citizen payment, `221` utilities/goods, `253` taxes/fees; `1xx` cash, `2xx` cashless). | Payment code metadata (`paymentCode`); optional category hint. |
| `S` | *Svrha plaćanja* (Payment purpose) | Optional | Max 35 UTF-8 characters. | Expense description / memo (`description`). |
| `RO` | *Poziv na broj odobrenja* (Creditor reference) | Optional | Max 25 characters. Starts with 2-digit model (e.g., `97`, `00`) + reference body. When model is `97`, MUST pass ISO 7064 MOD 97-10 check (see below); reject invalid checksum with `invalid_reference`. | Payment reference (`reference`). |
| `RL` | *Referenca primaoca* (Payee reference) | Optional | Max 140 UTF-8 characters. | Extended invoice reference (`payeeReference`). |

#### 18-Digit Account Normalization & Checksum Invariant (NBS Account Format)
- Serbian domestic accounts are written in human-readable form as `BBB-M...M-KK` (3-digit bank code, 1–13 digit account number, 2-digit check number).
- In NBS IPS QR `R:`, the account MUST already be normalized to 18 digits with zero-padding on the left of the middle segment and no hyphens (e.g., `265-123-26` -> `265000000000012326`).
- **Exact Checksum Rule:** Split into `first16 = r.substring(0, 16)` and `kk = int.parse(r.substring(16, 18))`. Compute:
  ```text
  expectedKK = 98 - ((BigInt.parse(first16) * BigInt.from(100)) % BigInt.from(97)).toInt()
  ```
  Require `kk == expectedKK` (which strictly constrains `kk` to the canonical range `02..98` and rejects non-canonical `01` when `(first16 * 100) mod 97 == 0`, unlike checking `BigInt(18_digits) % 97 == 1` alone).

#### Model-97 Reference (`RO`) Validation Invariant
- When `RO` is present and begins with model `97` (`RO:97<KK><Body>`):
  1. Require at least 5 characters (`97` + 2-digit `KK` + >=1 body char), max 25 characters total.
  2. Extract `kk = int.parse(ro.substring(2, 4))` (must be 2 ASCII digits in `02..98`).
  3. Strip hyphens (`-`) and spaces from `<Body>`, convert uppercase ASCII letters `A–Z` to `10–35` per ISO 7064 MOD 97-10 (reject any non-alphanumeric characters remaining).
  4. Compute `expectedKK = 98 - ((BigInt.parse(numericBody) * BigInt.from(100)) % BigInt.from(97)).toInt()`.
  5. Reject with `invalid_reference` if `kk != expectedKK`.
- When `RO` begins with model `00` (unstructured reference), validate max length 25 and allowed characters without MOD-97 check.

#### Serbian Decimal Comma Amount Parsing Invariant (`I` tag)
- Input example: `I:RSD1500,50`
- Steps:
  1. Verify exact uppercase prefix `RSD`.
  2. Split remainder on `,` — MUST contain exactly one `,`.
  3. Integer part: MUST match `^(0|[1-9][0-9]{0,11})$` (forbids leading zeros like `001500` while permitting single `0` for sub-unit amounts such as `RSD0,50`, no signs, no spaces, max 12 integer digits).
  4. Fractional part: MUST match `^[0-9]{0,2}$` (right-pad with `'0'` to length 2: `""` -> `"00"`, `"5"` -> `"50"`, `"50"` -> `"50"`).
  5. Compute `minorUnits = int.parse(intPart) * 100 + int.parse(fracPartPadded)` (range `1` to `99,999,999,999,999`).
  6. Reject if `minorUnits <= 0`.
- Float conversion (`double.parse`) is strictly forbidden.

---

### 2.2 Serbian eFiskalizacija Fiscal Receipt QR

- **Primary Specification:** Tax Administration of the Republic of Serbia (*Poreska uprava Republike Srbije* — PURS), *Law on Fiscalization* (*Zakon o fiskalizaciji*, Official Gazette of RS No. 153/2020, 96/2021, 138/2022) and *TaxCore / SUF Technical Guide — Verification URL (`vl`) Specification* (v3, Ref. [2]).
- **Barcode Type:** QR Code (ISO/IEC 18004).
- **Classification:** `fiscal_receipt` (specifically an **unverified offline verification URL candidate** until online verification is performed by user choice).
- **Offline-Parseable:** **Partial (URL + TaxCore v3 structural check offline; authoritative total, merchant name, itemized lines, VAT breakdown, and cryptographic verification are online-only).**

#### Verification URL Structure & Deterministic Validation Rules
Production Serbian eFiskalizacija receipt QR codes encode an HTTPS verification URL hosted by the Tax Administration's Invoice Management System (SUF — *Sistem za upravljanje fiskalizacijom*):

```text
https://suf.purs.gov.rs/v/?vl=<Base64Payload>
```

Deterministic URL and token shape checks required in `#28`:
1. **Allowlisted Origin & Path:** Exact scheme `https`, exact host `suf.purs.gov.rs`, exact path `/v/`, no credentials, no fragment. Reject `suf.sandbox.suf.purs.gov.rs` as non-production (`untrusted_host`).
2. **Single `vl` Query Parameter:** Parse raw query pairs and require **exactly one** `vl` parameter with non-empty value. Reject missing/empty `vl` (`invalid_receipt_url`) and reject duplicate `vl` parameters such as `?vl=AAA&vl=BBB` (`duplicate_query_param`).
3. **Base64 Integrity:** After single URI percent-decoding of the `vl` value, require valid Base64 decoding (reject malformed padding or non-Base64 characters with `invalid_base64`).
4. **TaxCore v3 Structural Floor:** Decoded binary payload MUST be at least **312 bytes** (40-byte fixed v3 header + variable buyer ID / encrypted internal data + 256-byte RSA-2048 signature + 16-byte trailing hash) and begin with a recognized version byte (`0x03` for v3). Reject valid Base64 that decodes to truncated or non-TaxCore bytes with `invalid_receipt_structure`.

#### TaxCore v3 `vl` Binary Payload Layout vs. Erwin Offline Trust Boundary

| Data Element | Present in TaxCore v3 `vl` Binary? | Offline-Readable? | Erwin `#28` Offline Policy |
| --- | --- | --- | --- |
| Verification URL (`https://suf.purs.gov.rs/v/?vl=...`) | N/A (Outer URL) | **Yes** | Validated against allowlist and stored as `verificationUrl` metadata. |
| `Version` (1 B, `0x03`), `RequestedBy` UID (8 B), `SignedBy` UID (8 B), `TotalCounter` (4 B), `TransactionTypeCounter` (4 B) | **Yes** (fixed header) | **Yes** (unverified header bytes) | Used for structural validation (`version == 0x03`, minimum length >= 312 B). Not cryptographically authentic without online PKI check. |
| `TotalAmount` (8 B, scaled by `10^4`), `SdcDateTime` (8 B, Unix ms), `InvoiceType` (1 B), `TransactionType` (1 B), `BuyerIdLength` (1 B) + `BuyerId` | **Yes** (fixed + var header) | **Header present, NOT cryptographically verified offline** | **Deliberately NOT auto-trusted as a confirmed total in `#28`.** Because the RSA-2048 signature cannot be verified offline against PURS revocation lists, `#28` sets `offlineAmountAvailable: false` and opens an editable draft visibly badged **"Fiscal Receipt (Unverified Offline Candidate)"** so the user enters/confirms the amount manually (or explicitly taps opt-in online verification). |
| `EncryptedInternalData` (variable), `Signature` (256 B RSA-2048), `Hash` (16 B) | **Yes** (tail) | **No** (encrypted / requires PURS PKI) | Treated as opaque cryptographic payload; length checked structurally. |
| Merchant trade name, store address, PIB, itemized products, VAT breakdown, payment method, revocation status | **No (Server-only)** | **No (Online-only)** | Absent from QR; obtainable only via explicit user-consented fetch to `https://suf.purs.gov.rs/v/`. |

#### Offline-First Guarantee for Erwin
1. A trusted host/path + structurally valid Base64 `vl` token identifies **only an unverified fiscal receipt URL candidate** — NEVER proof that a sale completed.
2. Scanning or pasting a valid `https://suf.purs.gov.rs/v/?vl=...` QR code **NEVER triggers a background HTTP request**.
3. Erwin immediately opens the editable review-before-save screen visibly badged **"Fiscal Receipt (Unverified Offline Candidate)"** with the sanitized `verificationUrl` attached and editable amount/merchant fields for instant offline logging.
4. Any optional online verification feature MUST be triggered **only by an explicit user tap** (e.g., "Fetch receipt details from PURS"), restricted strictly to `https://suf.purs.gov.rs/v/`, with clear privacy disclosure and zero automatic background retries.

---

## 3. Priority 2 — Balkan & European Incremental Rollout Matrix

Priority 2 formats are scoped for incremental implementation in `#29`. Formats are categorized honestly by barcode type, specification openness, and offline parseability.

### 3.1 Summary Rollout Table

| Country / Region | Standard | Barcode Type | Classification | Offline-Parseable? | Priority / Rollout Notes |
| --- | --- | --- | --- | --- | --- |
| **Serbia** | NBS IPS QR (`K:PR`) | QR Code | `payment_intent` | **Yes (Full)** | **Priority 1 (`#28`)** — Primary target (Ref. [1]); `PT`/`EK`/`PK` deferred. |
| **Serbia** | eFiskalizacija (`suf.purs.gov.rs`) | QR Code | `fiscal_receipt` | **Partial (URL/v3 shape offline; details online-only)** | **Priority 1 (`#28`)** — Unverified offline candidate, no silent fetch (Ref. [2]). |
| **EU / SEPA** | EPC QR Code (`BCD` / `SCT`) | QR Code | `payment_intent` | **Yes (Full, UTF-8 charset `1`)** | **Priority 2 (`#29`)** — Open EPC069-12 spec, EUR (Ref. [3]). |
| **Croatia** | HUB-3A (`HRVHUB30`) | **PDF417 (2D, NOT QR!)** | `payment_intent` | **Yes (Full)** | **Priority 2 (`#29`)** — Requires `BarcodeFormat.pdf417` in camera scanner; EUR cents (Ref. [4]). |
| **Croatia** | Fiskalizacija (`porezna.gov.hr/rn`) | QR Code | `fiscal_receipt` | **Partial (URL params; merchant/items online-only)** | **Priority 2 (`#29`, optional)** — Online-only merchant/items; allowlisted host `porezna.gov.hr` (Ref. [5]). |
| **Slovenia** | UPN QR (`UPNQR`) | QR Code | `payment_intent` | **Yes (Full)** | **Priority 2 (`#29`)** — Open ZBS spec, ISO-8859-2/UTF-8, EUR cents (Ref. [6]). |
| **Switzerland / LI** | Swiss QR-bill (`SPC`) | QR Code | `payment_intent` | **Yes (Full)** | **Priority 2 (`#29`)** — Open SIX spec, CHF/EUR (Ref. [7]). |
| **Montenegro** | EFI Fiscal Receipt (`mapr.tax.gov.me`) | QR Code | `fiscal_receipt` | **Partial (fragment-route `#/verify?...` carries `prc`/`crtd`/`tin`; merchant/items online-only)** | **Priority 2 (`#29`, candidate)** — Requires hash-fragment parsing; allowlisted host `mapr.tax.gov.me` (Ref. [8]). |
| **Bosnia & Herzegovina** | Entity eFiskalizacija (RS / FBiH) | QR Code | `fiscal_receipt` | **Unverified / Online-only (entity-split)** | **Deferred** — No verified unified nationwide offline-parseable receipt or payment QR spec. |
| **Albania** | e-Fiskalizimi (`efiskalizimi-app.tatime.gov.al`) | QR Code | `fiscal_receipt` | **Unverified / Online-only** | **Deferred** — No primary official URL schema verified for offline parsing yet. |
| **Bulgaria** | NRA Ordinance N-18 Receipt QR | QR Code | `fiscal_receipt` | **Unverified / Online-only** | **Deferred** — Primary official NRA Annex 22 specification and test vectors not yet verified; no open national payment QR spec. |
| **North Macedonia** | UJP Fiscal Receipt (`MojDDV`) | QR Code | `fiscal_receipt` | **Unverified / Online-only** | **Not Planned** — Lacks open offline-parseable specification. |
| **Romania** | — (RoPay emerging) | QR Code | — | **No open spec** | **Not Planned** — No open offline-parseable consumer receipt or bill QR spec yet. |
| **Greece** | AADE myDATA / e-Send; IRIS | QR Code | `fiscal_receipt` (AADE) | **Online-only / Closed** | **Not Planned** — No open offline-parseable receipt or bill QR spec. |

---

### 3.2 Detailed Priority 2 Specifications (Verified Open Standards)

#### A. EPC QR Code (SEPA Credit Transfer — `BCD`, Ref. [3])
- **Primary Specification:** European Payments Council, *Quick Response Code: Guidelines to Enable the Data Capture for the Initiation of a SEPA Credit Transfer* (EPC069-12, v2.1 / v3.0, §4.1–§4.2).
- **Barcode Type:** QR Code (max 331 bytes, ECC M).
- **Classification:** `payment_intent`.
- **Supported vs. Deferred Charsets:** Erwin `#29` supports **Charset `1` (UTF-8)** directly. Legacy charsets `2`–`8` (ISO 8859-1/2/4/5/7/10/15) are **explicitly deferred** and rejected with `unsupported_charset`.
- **Structure (EPC069-12 §4.1):** Newline-delimited (`\n` or `\r\n`), up to 12 lines, with **NO trailing line separator after the last populated element**:
  1. `BCD` (Service Tag, mandatory)
  2. `001` or `002` (Version, mandatory)
  3. Character Set: `1` (UTF-8, supported in `#29`; `2`–`8` deferred -> `unsupported_charset`)
  4. `SCT` (Identification, mandatory)
  5. BIC (8 or 11 chars): **mandatory in version `001`**; in **version `002`**, **optional for EEA IBANs** and **mandatory for non-EEA SEPA IBANs** (e.g., `CH`, `GB`, `MC`, `SM`, `AD`, `VA`, `GI`).
  6. Beneficiary Name (mandatory, max 70 chars)
  7. Beneficiary IBAN (mandatory, valid ISO 13616 MOD-97 IBAN, max 34 chars)
  8. Amount (optional): `EUR` + decimal with **dot (`.`)** (e.g., `EUR42.75`, range `EUR0.01`–`EUR999999999.99`, max 2 decimals -> integer euro-cents)
  9. Purpose (optional, 4-char ISO 20022 code)
  10. Structured Remittance Reference (optional, ISO 11649, max 35 chars; mutually exclusive with line 11)
  11. Unstructured Remittance Text (optional, max 140 chars; mutually exclusive with line 10)
  12. Beneficiary-to-Originator Information (optional, max 70 chars)

#### B. Croatian HUB-3A (`HRVHUB30`, Ref. [4])
- **Primary Specification:** Croatian Banking Association (*Hrvatska udruga banaka* — HUB), *HUB 3A 2D Barcode Specification (PDF417)* (EUR adaptation, 2023).
- **Barcode Type:** **PDF417 2D stacked barcode (NOT a QR code).**
  - **Scanner Implication:** The Flutter camera module MUST enable `BarcodeFormat.pdf417` alongside `BarcodeFormat.qrCode`, and the scan overlay should guide users for wide rectangular barcodes.
- **Classification:** `payment_intent`.
- **Structure:** Newline-delimited (`\n`, LF), UTF-8, 14 lines:
  1. Header: `HRVHUB30` (fixed)
  2. Currency: `EUR` (3 chars; reject deprecated `HRK` or flag unsupported currency)
  3. Amount: **15-digit zero-padded integer in euro-cents** (e.g., `000000000012345` -> `12345` minor units = `123.45 EUR`; `000000000000000` = unspecified; capped at `99,999,999,999,999` minor units)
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
- **Croatian Fiscalization Receipt QR (`hr_fiskalizacija`, Ref. [5], separate from HUB-3A):**
  - URL on Croatian fiscal receipts: `https://porezna.gov.hr/rn?jir=<UUID>&datv=<YYYYMMDD_HHMM>&izn=<amount_with_comma>` (or `zki=` when issued offline).
  - Classification: `fiscal_receipt` (unverified offline candidate). Merchant name and line items are **online-only** at `porezna.gov.hr`.

#### C. Slovenian UPN QR (`UPNQR`, Ref. [6])
- **Primary Specification:** Bank Association of Slovenia (*Združenje bank Slovenije* — ZBS), *Technical Standard for UPN QR Form* (*Tehnični standard za obrazec UPN QR*, §3–§4).
- **Barcode Type:** QR Code (Version 15, ECC M).
- **Classification:** `payment_intent`.
- **Encoding:** Officially **ISO-8859-2**; if raw scanner bytes are provided, transcode ISO-8859-2 -> UTF-8 before the shared gate. If the platform scanner SDK already emits UTF-8 text, accept UTF-8 directly.
- **Structure:** Newline-delimited (`\n`, LF), 19 data lines + line 20 control sum (**parsers MUST tolerate an optional single trailing `\n` after line 20**, as commonly emitted by ZBS-compliant printers):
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
  20. Control Sum: 3-digit zero-padded sum of character lengths of lines 1–19 including each trailing `\n` (computed strictly over lines 1–19 even if a trailing `\n` follows line 20).

#### D. Swiss QR-bill (`SPC`, Ref. [7])
- **Primary Specification:** SIX Interbank Clearing AG, *Swiss Implementation Guidelines QR-bill* (v2.2 / v2.3, §4.2–§4.3).
- **Barcode Type:** QR Code (UTF-8, ECC M).
- **Classification:** `payment_intent`.
- **Structure:** Newline-delimited (`\r\n` or `\n`), structured 31+ lines:
  - Line 1: `SPC` (fixed)
  - Line 2: `0200` (fixed version)
  - Line 3: `1` (UTF-8)
  - Line 4: Creditor IBAN / QR-IBAN (`CH` or `LI`, 21 chars, MOD-97 validated)
  - Lines 5–11: Creditor Address (`S` structured or `K` combined + Name, Street/Line1, Building/Line2, Postal Code, City, Country)
  - Lines 12–18: Ultimate Creditor (reserved/empty)
  - Line 19: Amount (optional, dot `.` decimal, 2 fractional digits -> integer minor units, max `999999999.99`)
  - Line 20: Currency (`CHF` or `EUR`)
  - Lines 21–27: Ultimate Debtor (optional)
  - Line 28: Reference Type (`QRR`, `SCOR`, or `NON`)
  - Line 29: Reference
  - Line 30: Unstructured Message (max 140 chars)
  - Line 31: Trailer `EPD` (mandatory)
  - Lines 32+: Optional billing info / alternative procedures

#### E. Montenegrin EFI Fiscal Receipt QR (`mapr.tax.gov.me`, Ref. [8])
- **Primary Specification:** Revenue and Customs Administration of Montenegro (*Uprava prihoda i carina Crne Gore*), *Electronic Fiscalization (EFI) Functional & Technical Specification — Invoice Verification QR Code*.
- **Barcode Type:** QR Code.
- **Classification:** `fiscal_receipt` (unverified offline candidate).
- **URL Structure (Hash-Fragment Route!):**
  ```text
  https://mapr.tax.gov.me/ic/#/verify?iic=<32hex>&tin=<PIB>&crtd=<ISO8601>&ord=<int>&bu=<code10>&cr=<code10>&sw=<code10>&prc=<decimal_eur>
  ```
- **Fragment-Route Parsing Rule (Critical):** The parameters `iic`, `tin`, `crtd`, `ord`, `bu`, `cr`, `sw`, and `prc` sit inside the **URL hash fragment after `#`** (`#/verify?...`), **NOT** in standard `Uri.queryParameters` (which will be empty!). Parsers MUST:
  1. Validate `uri.scheme == 'https'`, `uri.host == 'mapr.tax.gov.me'`, `uri.path == '/ic/'`, and no credentials.
  2. Extract `uri.fragment` and verify it starts with `/verify?`.
  3. Parse the substring after `/verify?` with `Uri.splitQueryString` (rejecting duplicate keys and validating `prc` as a positive dot-decimal EUR amount into integer euro-cents).
- **Online-Only:** Merchant display name, store address, and line items require online verification at `mapr.tax.gov.me` (never fetched silently).

---

## 4. Sanitized Synthetic Test Fixture Schema & Catalog

Downstream parser test suites (`app/test/fixtures/qr/` in `#28` and `#29`) MUST use strictly synthetic, non-PII fixtures conforming to the JSON schema below. Real personal names, real bank accounts, real PIB/JMBG identifiers, and live customer invoices MUST NEVER be committed.

### 4.1 Fixture JSON Schema

Every fixture MUST specify **exactly one** payload source (`rawPayload` OR `rawPayloadGenerator`), and every `"parsed"` result MUST specify a non-null `classification`. Note that `networkFetchAttempted: false` and `autoExecutePayment: false` are declarative contract expectations that downstream `#28`/`#29` test runners MUST verify through observed behavior (e.g., injecting a throwing/recording HTTP client and URL launcher and asserting zero calls).

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "title": "ErwinQrParserFixture",
  "type": "object",
  "required": ["id", "format", "barcodeType", "expected"],
  "oneOf": [
    {
      "required": ["rawPayload"],
      "not": { "required": ["rawPayloadGenerator"] }
    },
    {
      "required": ["rawPayloadGenerator"],
      "not": { "required": ["rawPayload"] }
    }
  ],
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
        "hr_fiskalizacija",
        "si_upn_qr",
        "ch_qr_bill",
        "me_efi_qr",
        "unknown"
      ]
    },
    "barcodeType": { "type": "string", "enum": ["qr", "pdf417"] },
    "rawPayload": { "type": "string", "minLength": 1 },
    "rawPayloadGenerator": {
      "type": "object",
      "description": "Deterministic generator for oversized payloads so fixtures stay readable in git. Restricted to 1-byte ASCII repeatChar so utf8ByteLength is unambiguous.",
      "required": ["repeatChar", "utf8ByteLength"],
      "properties": {
        "repeatChar": { "type": "string", "pattern": "^[\\x20-\\x7E]$" },
        "utf8ByteLength": { "type": "integer", "minimum": 1 }
      }
    },
    "expected": {
      "type": "object",
      "required": ["status", "networkFetchAttempted", "autoExecutePayment"],
      "allOf": [
        {
          "if": { "properties": { "status": { "const": "parsed" } } },
          "then": {
            "required": ["classification"],
            "properties": {
              "classification": { "enum": ["payment_intent", "fiscal_receipt"] }
            }
          }
        }
      ],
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
        "verifiedOnline": { "type": "boolean" },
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

### 4.2 Sanitized Synthetic Fixtures (12 Examples: 7 Valid, 5 Malformed/Malicious)

All account numbers, IBANs, Model-97 references, and TaxCore v3 structural payloads below are strictly synthetic and mathematically valid under their respective checksum/layout rules.

```json
[
  {
    "id": "nbs_ips_valid_rsd_comma",
    "description": "Valid Serbian NBS IPS QR (K:PR) with RSD comma decimal amount, valid MOD-97 18-digit account, and valid model-97 RO checksum (98 - (34567890 * 100 mod 97) = 98).",
    "format": "nbs_ips_qr",
    "barcodeType": "qr",
    "rawPayload": "K:PR|V:01|C:1|R:265000000000012326|N:Primer Komunalije DOO\nBeograd|I:RSD1500,50|P:Test Korisnik\nNovi Sad|SF:289|S:Racun za april 2026|RO:979834567890",
    "expected": {
      "status": "parsed",
      "classification": "payment_intent",
      "errorCode": null,
      "merchantName": "Primer Komunalije DOO",
      "recipientAccount": "265000000000012326",
      "amountMinorUnits": 150050,
      "currency": "RSD",
      "description": "Racun za april 2026",
      "reference": "979834567890",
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
    "id": "rs_efiskalizacija_url_candidate_offline_fallback",
    "description": "Valid Serbian eFiskalizacija HTTPS verification URL with synthetic 332-byte TaxCore v3-shaped Base64 payload; recognized as an unverified fiscal_receipt URL candidate with zero network calls and manual offline amount fallback.",
    "format": "rs_efiskalizacija",
    "barcodeType": "qr",
    "rawPayload": "https://suf.purs.gov.rs/v/?vl=A1RFU1QwMDAxVEVTVDAwMDIAAAABAAAAAQAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA%3D",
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
      "verificationUrl": "https://suf.purs.gov.rs/v/?vl=A1RFU1QwMDAxVEVTVDAwMDIAAAABAAAAAQAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA%3D",
      "verifiedOnline": false,
      "offlineAmountAvailable": false,
      "requiresUserConsentForNetwork": true,
      "networkFetchAttempted": false,
      "autoExecutePayment": false
    }
  },
  {
    "id": "epc_sepa_valid_eur",
    "description": "Valid EPC SEPA Credit Transfer QR (BCD v002, UTF-8, EEA IBAN without BIC, no trailing newline after line 11 per EPC069-12 §4.1) with dot-decimal EUR amount.",
    "format": "epc_sepa_qr",
    "barcodeType": "qr",
    "rawPayload": "BCD\n002\n1\nSCT\n\nExample Energy GmbH\nDE89370400440532013000\nEUR42.75\nGDDS\n\nInvoice 2026-0412",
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
    "id": "hr_hub3a_valid_pdf417_eur",
    "description": "Valid Croatian HUB-3A PDF417 2D barcode with 15-digit zero-padded euro-cent amount and valid synthetic HR IBAN.",
    "format": "hr_hub3a",
    "barcodeType": "pdf417",
    "rawPayload": "HRVHUB30\nEUR\n000000000012345\nTest Platitelj\nUlica primjera 1\n10000 Zagreb\nPrimjer Komunalno d.o.o.\nAvenija primjera 2\n10000 Zagreb\nHR6023600001101234567\nHR00\n2026-04-001\nCOST\nRacun za usluge 04/2026",
    "expected": {
      "status": "parsed",
      "classification": "payment_intent",
      "errorCode": null,
      "merchantName": "Primjer Komunalno d.o.o.",
      "recipientAccount": "HR6023600001101234567",
      "amountMinorUnits": 12345,
      "currency": "EUR",
      "description": "Racun za usluge 04/2026",
      "reference": "HR00 2026-04-001",
      "verificationUrl": null,
      "offlineAmountAvailable": true,
      "requiresUserConsentForNetwork": false,
      "networkFetchAttempted": false,
      "autoExecutePayment": false
    }
  },
  {
    "id": "epc_sepa_valid_csv_formula_neutralization",
    "description": "Valid EPC SEPA QR whose beneficiary name starts with '=' (harmless formula string); parser preserves clean display text while CSV export layer neutralizes leading '=' with a single quote.",
    "format": "epc_sepa_qr",
    "barcodeType": "qr",
    "rawPayload": "BCD\n002\n1\nSCT\n\n=SUM(A1:A2)\nDE89370400440532013000\nEUR10.00\nGDDS\n\nFormula export test",
    "expected": {
      "status": "parsed",
      "classification": "payment_intent",
      "errorCode": null,
      "merchantName": "=SUM(A1:A2)",
      "recipientAccount": "DE89370400440532013000",
      "amountMinorUnits": 1000,
      "currency": "EUR",
      "description": "Formula export test",
      "reference": null,
      "verificationUrl": null,
      "offlineAmountAvailable": true,
      "requiresUserConsentForNetwork": false,
      "csvExportNeutralizedMerchantName": "'=SUM(A1:A2)",
      "networkFetchAttempted": false,
      "autoExecutePayment": false
    }
  },
  {
    "id": "malformed_oversized_payload",
    "description": "Oversized payload exceeding 4096-byte security cap; must be rejected before regex/parser execution.",
    "format": "unknown",
    "barcodeType": "qr",
    "rawPayloadGenerator": {
      "repeatChar": "A",
      "utf8ByteLength": 4097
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
    "id": "malformed_nbs_ips_invalid_model97_ro",
    "description": "Single-failure negative case: valid NBS IPS QR except RO:971234567890 has invalid model-97 check digits (12 instead of 98).",
    "format": "nbs_ips_qr",
    "barcodeType": "qr",
    "rawPayload": "K:PR|V:01|C:1|R:265000000000012326|N:Primer Komunalije DOO|I:RSD1500,50|SF:289|S:Racun za april 2026|RO:971234567890",
    "expected": {
      "status": "rejected",
      "classification": null,
      "errorCode": "invalid_reference",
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
    "id": "malformed_rs_efiskalizacija_invalid_structure",
    "description": "Allowlisted eFiskalizacija host/path with valid Base64 ('Hello', 5 bytes) that fails TaxCore v3 structural length/version validation.",
    "format": "rs_efiskalizacija",
    "barcodeType": "qr",
    "rawPayload": "https://suf.purs.gov.rs/v/?vl=SGVsbG8%3D",
    "expected": {
      "status": "rejected",
      "classification": null,
      "errorCode": "invalid_receipt_structure",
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
    "id": "malicious_untrusted_javascript_scheme",
    "description": "Untrusted non-HTTPS scheme (javascript:) must be rejected immediately without executing or extracting fields.",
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
      "csvExportNeutralizedMerchantName": null,
      "networkFetchAttempted": false,
      "autoExecutePayment": false
    }
  }
]
```

---

## 5. Primary Official References

1. **[1] National Bank of Serbia (NBS) — NBS IPS QR Code (`K:PR`):**  
   *Decision on General Rules for Executing Instant Credit Transfers* (*Odluka o opštim pravilima za izvršavanje instant transfera odobrenja*, Official Gazette of RS No. 65/2018, as amended) and Annex: *Technical Specification for Preparation and Printing of NBS IPS QR Code on Bills/Invoices* (*Tehnička specifikacija za pripremu i štampanje NBS IPS QR koda*, §2–§4, official NBS IPS documentation at `https://ips.nbs.rs/sr/qr-validacija-generisanje/tehnicka-dokumentacija`).
2. **[2] Tax Administration of the Republic of Serbia (PURS) — eFiskalizacija & TaxCore `vl` Format:**  
   *Law on Fiscalization* (*Zakon o fiskalizaciji*, Official Gazette of RS No. 153/2020, 96/2021, 138/2022) and *Technical Guide for eFiskalizacija / TaxCore Verification URL Specification* (v3 `vl` parameter binary structure, official PURS TAP documentation at `https://tap.sandbox.suf.purs.gov.rs/Help/view/167629436/Verification-URL`).
3. **[3] European Payments Council (EPC) — SEPA Credit Transfer QR Code:**  
   *Quick Response Code: Guidelines to Enable the Data Capture for the Initiation of a SEPA Credit Transfer*, Document **EPC069-12** (Version 2.1 / Version 3.0, §4.1 Element Specification & §4.2 Character Set Rules, `https://www.europeanpaymentscouncil.eu/document-library/guidance-documents/quick-response-code-guidelines-enable-data-capture-initiation`).
4. **[4] Croatian Banking Association (HUB) — HUB-3A 2D Barcode:**  
   *HUB 3A 2D Barcode Specification (PDF417)* (EUR adaptation, 2023, Field Table & Line-by-Line Layout, `https://www.hub.hr/hr/hub-3a`).
5. **[5] Tax Administration of the Republic of Croatia — Fiskalizacija QR Code:**  
   *Technical Specification for Users — Fiscalization in Cash Transactions* (*Tehnička specifikacija za korisnike — Fiskalizacija u prometu gotovinom*, QR Code Verification URL `/rn` specification, `https://www.porezna-uprava.hr/HR_Fiskalizacija/Stranice/Fiskalizacija.aspx`).
6. **[6] Bank Association of Slovenia (ZBS) — UPN QR:**  
   *Technical Standard for UPN QR Form* (*Tehnični standard za obrazec UPN QR*, §3 Record Structure & §4 Control Sum Calculation, `https://www.upn-qr.si/uploads/files/NavodilaZaProgramerjeUPNQR.pdf`).
7. **[7] SIX Interbank Clearing AG — Swiss QR-bill:**  
   *Swiss Implementation Guidelines QR-bill*, Version 2.2 / 2.3 (§4.2 Data Structure & §4.3 Field Validation Rules, `https://www.paymentstandards.ch/en/home/standardization/iso-20022/swiss-implementation-guidelines.html`).
8. **[8] Revenue and Customs Administration of Montenegro — EFI:**  
   *Electronic Fiscalization (EFI) Functional and Technical Specification — Invoice Verification QR Code* (`#/verify` fragment-route parameters, `https://www.gov.me/upc`).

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
