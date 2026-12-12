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
2. **Character Encoding, Pre-UTF-8 Header Inspection & Control-Character Rejection:**
   - **Pipeline Order (Raw Bytes vs. Scanner-Decoded Strings):**
     - When **raw scanner bytes** are supplied (preferred on platforms/SDKs that expose raw byte buffers):
       1. Enforce the 4,096-byte payload length cap first.
       2. **Pre-UTF-8 ASCII Header Probe for Legacy Non-UTF-8 Formats:**
          - **EPC SEPA QR (`BCD`):** Inspect the pure-ASCII 3-line header prefix (`^BCD\r?\n(001|002)\r?\n([1-8])\r?\n`) **before** strict UTF-8 decoding. If line 3 (Character Set per EPC069-12 v3.1 §4.2, Ref. [3]) is `2`–`8` (ISO 8859-1/2/4/5/7/10/15), immediately reject with `unsupported_charset` — even if subsequent lines contain non-UTF-8 high bytes (e.g., ISO 8859-1 `0xE9` for `é`). This guarantees `unsupported_charset` is deterministic for genuine legacy non-UTF-8 EPC payloads rather than failing earlier with `invalid_utf8`.
          - **Slovenian UPN QR (`UPNQR`):** If raw bytes begin with ASCII `UPNQR\n` and are not valid UTF-8, apply the explicit ISO-8859-2 -> UTF-8 transcoding adapter (Ref. [6] §3) before entering the shared UTF-8 gate.
       3. Decode all remaining raw byte payloads with **strict UTF-8** validation (rejecting invalid UTF-8 byte sequences with `invalid_utf8`).
     - When a platform scanner SDK only exposes an **already-decoded `String`** (no raw bytes available):
       - Any undecodable/corrupted replacement character (`U+FFFD`) emitted by the SDK is rejected with `invalid_encoding`; an intact string whose EPC line 3 is `2`–`8` is rejected with `unsupported_charset`.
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
     - **NBS IPS QR (`K:PR`):** `RSD0,01` to `RSD999999999999,99` (`1` to `99,999,999,999,999` para; 5–18 chars total per Ref. [1] Recommendations item 12), plus explicit no-prefilled-amount zero forms `RSD0,00` / `RSD0,0` / `RSD0,` per Ref. [1] Annex 1 Tag `I` definition.
     - **EPC SEPA QR (`BCD`):** `EUR0.01` to `EUR999999999.99` (`1` to `99,999,999,999` euro-cents per Ref. [3] EPC069-12 v3.1 §4.1).
     - **Croatian HUB-3A (`HRVHUB30`):** `000000000000001` to `099999999999999` (`1` to `99,999,999,999,999` euro-cents; `000000000000000` = unspecified, per Ref. [4] §2–§3).
     - **Slovenian UPN QR (`UPNQR`):** `00000000001` to `99999999999` (`1` to `99,999,999,999` euro-cents; 11 digits, or empty = unspecified, per Ref. [6] §3).
     - **Swiss QR-bill (`SPC`):** `0.01` to `999999999.99` (`1` to `99,999,999,999` minor units in `CHF`/`EUR` per Ref. [7] SIX IG QR-bill v2.3 §4.2–§4.3, or empty = unspecified).
5. **CSV / Spreadsheet Formula-Injection Sanitization:**
   - Untrusted QR text fields (merchant name, payment purpose, reference) may start with spreadsheet formula triggers (`=`, `+`, `-`, `@`, `\t`, `\r`).
   - Parsers MUST store clean display text (with unsafe control/bidi characters removed) without silently corrupting legitimate names, AND any CSV export layer MUST enforce RFC 4180 quoting plus formula-prefix neutralization (prefixing cells starting with `=`, `+`, `-`, `@`, `\t`, or `\r` with `'`) when serializing to CSV/spreadsheet formats.
6. **Graceful Unknown-QR Fallback:**
   - Unrecognized payloads (e.g., Wi-Fi QR codes, vCards, plain URLs, marketing QR codes) MUST return a structured `QrParseResult.unsupported` without throwing exceptions, without opening links, and without persisting anything.

---

## 2. Priority 1 — Serbian Standards

Priority 1 targets Serbia first and forms the exact scope of `#28`.

### 2.1 NBS IPS QR — Bill/Invoice Payment (`K:PR`)

- **Primary Specification:** National Bank of Serbia (*Narodna banka Srbije* — NBS), *Decision on General Rules on Instant Credit Transfers* (*Odluka o opštim pravilima za izvršavanje instant transfera odobrenja*, Official Gazette of RS No. 65/2018, 78/2018, 20/2019, 125/2020), **Annex 1: Standardised Two-Dimensional Code (QR Quick Response)** and *NBS Recommendations for Preparation and Validation of NBS IPS QR Code* (v2, items 2, 7, 12, Ref. [1]).
- **Barcode Type:** QR Code (ISO/IEC 18004), UTF-8 (`C:1`), ECC Level M or L (Annex 1 §3).
- **Classification:** `payment_intent` (unpaid payment instruction).
- **Offline-Parseable:** Yes — 100% deterministic offline parsing.

#### Scope Boundary: `K:PR` Only in Priority 1 (`#28`)
- Priority 1 (`#28`) implements **exclusively the published bill/invoice grammar (`K:PR` — *Plaćanje računa*, Ref. [1] Recommendations item 7)**.
- Other NBS IPS protocol codes—POS merchant-presented (`K:PT`), e-commerce (`K:EK`), and customer-presented *IPS Pokaži* (`K:PK`, which uses separate tags such as `RP`, `O`, `JS`)—are **deferred / out-of-scope for `#28`** because they follow separate POS/e-commerce/customer-token specifications. If scanned in `#28`, any `K` value other than `PR` MUST be returned as `unsupported` (and `K:PK` MUST NEVER be parsed as a merchant bill or expense).

#### Syntax & Delimiters (Ref. [1] Annex 1 & Recommendations item 2)
- Pipe-delimited (`|`) `TAG:VALUE` pairs in a single payload string.
- No trailing pipe (`|`). Optional tags MUST NOT be emitted with empty values (Ref. [1] Recommendations item 2).
- Tag names are uppercase ASCII (`[A-Z]{1,2}`). The first `:` separates tag from value; values MUST NOT contain `|`.
- Duplicate tags MUST be rejected (`duplicate_tag`). Unknown tags outside the `K:PR` bill set (`K`, `V`, `C`, `R`, `N`, `I`, `P`, `SF`, `S`, `RO`, `RL`) MUST be rejected (`unknown_tag`) in strict `K:PR` mode.

#### Field-by-Field Tag Specification (`K:PR`, Ref. [1] Annex 1 Table 1 & Recommendations items 7–12)

| Tag | Meaning (Serbian / English) | Requirement (`K:PR`) | Format & Validation Rules | Erwin Field Mapping |
| --- | --- | --- | --- | --- |
| `K` | *Kod* (Identification code) | **Mandatory** | Fixed `PR` for Priority 1 (`#28`, Ref. [1] Recommendations item 7). No trailing spaces/newlines. Any other code (`PT`, `EK`, `PK`) returns `unsupported`. | Protocol gate (`nbs_ips_qr`). |
| `V` | *Verzija* (Version) | **Mandatory** | Fixed `01` (2 ASCII digits, Ref. [1] Annex 1). | Format version validation. |
| `C` | *Znakovni skup* (Character set) | **Mandatory** | Fixed `1` (UTF-8, Ref. [1] Annex 1). Reject any other value. | Charset validation. |
| `R` | *Račun primaoca* (Payee account) | **Mandatory** | Exactly **18 digits** (`^[0-9]{18}$`), no hyphens (Ref. [1] Annex 1). Normalized Serbian bank account: 3-digit bank code + 13-digit zero-padded account body + 2-digit check (`KK`). Must pass exact `KK == 98 - ((first16 * 100) mod 97)` check (`KK` in `02..98`). | Payee account metadata (`recipientAccount`). |
| `N` | *Naziv i mesto primaoca* (Payee name & address) | **Mandatory** | 1–70 UTF-8 characters (Serbian Latin `ČĆĐŠŽčćđšž` and Cyrillic `А–Ш, Ђ, Ј, Љ, Њ, Ћ, Џ` supported). Up to 3 lines separated by `\r\n` or `\n` (Ref. [1] Annex 1 & Recommendations). | Merchant / payee name (`merchantName`, first line as primary display name, full normalized text preserved). |
| `I` | *Iznos* (Currency & Amount) | **Mandatory** (`K:PR`, Ref. [1] Recommendations item 12) | **Tag omission vs. no-prefilled-amount (Ref. [1] Annex 1 Tag `I` & Recommendations item 12):** Tag `I` is **mandatory** in `K:PR` (5–18 chars); **omitting tag `I` MUST be rejected with `missing_required_tag`**. When a printed bill/invoice has no prefilled amount, NBS Annex 1 explicitly allows the payee to encode zero dinars (`RSD0,00`, `RSD0,0`, or `RSD0,`): parsers MUST accept these zero forms as **no prefilled amount** (`amountMinorUnits: null`, `currency: "RSD"`, `offlineAmountAvailable: false`, prompting manual amount entry in the review UI). For positive amounts: `RSD` + 1–12 integer digits + `,` + 0–2 fractional digits (`RSD0,01` to `RSD999999999999,99`, 5–18 chars total; e.g., `RSD1500,50` -> `150050`, `RSD1500,5` -> `150050`, `RSD1500,` -> `150000`). Reject empty `I:`, missing comma, leading zeros (`RSD00,50`/`RSD001,00`), missing integer digit (`RSD,50`), `.` separator, negative values, >2 decimals, >18 chars, or non-`RSD` currency with `invalid_amount`. | `amountMinorUnits` (`int?`, in *para*) + `currency: "RSD"`. |
| `P` | *Naziv i mesto platioca* (Payer name & address) | Optional | Max 70 UTF-8 characters, up to 3 lines (`\r\n` or `\n`, Ref. [1] Recommendations). | Payer metadata (not required for expense entry). |
| `SF` | *Šifra plaćanja* (Payment code) | **Mandatory** | Exactly 3 digits (`^[12][0-9]{2}$`, e.g., `289` cashless citizen payment, `221` utilities/goods, `253` taxes/fees; `1xx` cash, `2xx` cashless; Ref. [1] Annex 1). | Payment code metadata (`paymentCode`); optional category hint. |
| `S` | *Svrha plaćanja* (Payment purpose) | Optional | Max 35 UTF-8 characters (Ref. [1] Annex 1). | Expense description / memo (`description`). |
| `RO` | *Poziv na broj odobrenja* (Creditor reference) | Optional | Max 25 characters (Ref. [1] Annex 1 & Recommendations). Starts with 2-digit model (e.g., `97`, `00`) + reference body. When model is `97`, MUST pass ISO 7064 MOD 97-10 check (see below); reject invalid checksum or separator-only body with `invalid_reference`. | Payment reference (`reference`). |
| `RL` | *Referenca primaoca* (Payee reference) | Optional | Max 140 UTF-8 characters (Ref. [1] Annex 1). | Extended invoice reference (`payeeReference`). |

#### 18-Digit Account Normalization & Checksum Invariant (Ref. [1] Annex 1)
- Serbian domestic accounts are written in human-readable form as `BBB-M...M-KK` (3-digit bank code, 1–13 digit account number, 2-digit check number).
- In NBS IPS QR `R:`, the account MUST already be normalized to 18 digits with zero-padding on the left of the middle segment and no hyphens (e.g., `265-123-26` -> `265000000000012326`).
- **Exact Checksum Rule:** Split into `first16 = r.substring(0, 16)` and `kk = int.parse(r.substring(16, 18))`. Compute:
  ```text
  expectedKK = 98 - ((BigInt.parse(first16) * BigInt.from(100)) % BigInt.from(97)).toInt()
  ```
  Require `kk == expectedKK` (which strictly constrains `kk` to the canonical range `02..98` and rejects non-canonical `01` when `(first16 * 100) mod 97 == 0`, unlike checking `BigInt(18_digits) % 97 == 1` alone).

#### Model-97 Reference (`RO`) Validation Invariant (Ref. [1] Annex 1 Tag `RO`)
- When `RO` is present and begins with model `97` (`RO:97<KK><Body>`):
  1. Require total length `5..25` characters (`97` + 2-digit `KK` + raw `<Body>`).
  2. Extract `kk = int.parse(ro.substring(2, 4))` (must be 2 ASCII digits in `02..98`).
  3. Strip removable separators (hyphens `-` and spaces) from `<Body>` (note: Ref. [1] Annex 1 specifies omitting dashes when generating model-97 references, while Erwin defensively normalizes legacy separators).
  4. **Post-Normalization Non-Empty & Character Check (Mandatory before `BigInt.parse`):** Require `normalizedBody.isNotEmpty` AND `^[0-9A-Z]+$` on `normalizedBody`. If the body contained only removable separators (e.g., `RO:9712---` or `RO:9712   `) or any disallowed characters, return `invalid_reference` immediately — NEVER pass an empty string to `BigInt.parse`.
  5. Convert uppercase ASCII letters `A–Z` to `10–35` per ISO 7064 MOD 97-10 to produce `numericBody`.
  6. Compute `expectedKK = 98 - ((BigInt.parse(numericBody) * BigInt.from(100)) % BigInt.from(97)).toInt()`.
  7. Reject with `invalid_reference` if `kk != expectedKK`.
- When `RO` begins with model `00` (unstructured reference), validate max length 25 and allowed characters without MOD-97 check.

#### Serbian Decimal Comma Amount Parsing Invariant (`I` tag, Ref. [1] Annex 1 & Recommendations item 12)
- Input examples: `I:RSD1500,50` (prefilled positive amount), `I:RSD0,00` or `I:RSD0,` (valid no-prefilled-amount representation).
- Steps:
  1. Verify tag `I` is present in `K:PR` (if absent, reject with `missing_required_tag`).
  2. Verify total value length is `5..18` characters and starts with exact uppercase prefix `RSD`.
  3. Split remainder on `,` — MUST contain exactly one `,`.
  4. Integer part: MUST match `^(0|[1-9][0-9]{0,11})$` (forbids leading zeros like `001500` or `00` while permitting single `0` for sub-unit amounts such as `RSD0,50` and zero-amount representations `RSD0,00` / `RSD0,0` / `RSD0,`; no signs, no spaces, max 12 integer digits).
  5. Fractional part: MUST match `^[0-9]{0,2}$` (right-pad with `'0'` to length 2: `""` -> `"00"`, `"5"` -> `"50"`, `"50"` -> `"50"`).
  6. Compute `minorUnits = int.parse(intPart) * 100 + int.parse(fracPartPadded)` (range `0` to `99,999,999,999,999`).
  7. If `minorUnits == 0` (i.e., `RSD0,00`, `RSD0,0`, or `RSD0,`): return `amountMinorUnits: null`, `currency: "RSD"`, `offlineAmountAvailable: false` (valid no-prefilled-amount bill; review UI prompts manual amount entry).
  8. If `minorUnits > 0`: return `amountMinorUnits: minorUnits`, `currency: "RSD"`, `offlineAmountAvailable: true`.
- Float conversion (`double.parse`) is strictly forbidden.

---

### 2.2 Serbian eFiskalizacija Fiscal Receipt QR

- **Primary Specification:** Tax Administration of the Republic of Serbia (*Poreska uprava Republike Srbije* — PURS), *Law on Fiscalization* (*Zakon o fiskalizaciji*, Official Gazette of RS No. 153/2020, 96/2021, 138/2022) and official PURS SUF / TaxCore documentation (*Create Verification URL*, *Verify Invoice*, and *Fiscalization APDU / Encrypted Internal Data*, Ref. [2]).
- **Barcode Type:** QR Code (ISO/IEC 18004).
- **Classification:** `fiscal_receipt` (specifically an **unverified offline verification URL candidate** until online verification is performed by user choice).
- **Offline-Parseable:** **Partial (URL + TaxCore v3 structural check offline; authoritative total, merchant name, itemized lines, VAT breakdown, and cryptographic verification are online-only).**

#### Verification URL Structure & Deterministic Validation Rules (Ref. [2] Create Verification URL)
Production Serbian eFiskalizacija receipt QR codes encode an HTTPS verification URL hosted by the Tax Administration's Invoice Management System (SUF — *Sistem za upravljanje fiskalizacijom*):

```text
https://suf.purs.gov.rs/v/?vl=<Base64Payload>
```

Deterministic URL and token shape checks required in `#28`:
1. **Allowlisted Origin & Path:** Exact scheme `https`, exact host `suf.purs.gov.rs`, exact path `/v/`, no credentials, no fragment. Reject `suf.sandbox.suf.purs.gov.rs` as non-production (`untrusted_host`).
2. **Raw Query Parsing, Percent-Escape Validation & Decoded-Key Duplicate Rejection:**
   - Do **NOT** call `Uri.queryParameters` directly (which silently collapses duplicate keys).
   - Split raw `uri.query` on `&` into raw `key=value` pairs (reject empty segments or pairs without `=`).
   - Explicitly validate percent-encoding on **both** raw key and raw value before decoding: reject any malformed percent escape (e.g., `%`, `%2`, `%ZZ`, or invalid UTF-8 percent sequence) with `invalid_percent_encoding`.
   - Percent-decode each key **once** (`Uri.decodeQueryComponent`) and compare **decoded keys** in a `Set<String>` BEFORE collapsing to a map, so duplicates including percent-encoded aliases (e.g., `?vl=AAA&vl=BBB` or `?vl=AAA&%76l=BBB`) are rejected with `duplicate_query_param`.
   - Require **exactly one** parameter whose decoded key is `vl` with a non-empty decoded value, and reject missing/empty `vl` or extra unrecognized query parameters with `invalid_receipt_url`.
3. **Strict Base64 Integrity:** Decode the single-percent-decoded `vl` value using strict standard Base64 (rejecting non-Base64 characters or malformed padding with `invalid_base64`).
4. **TaxCore v3 Binary Layout, Variable-Field Bounds & Version Handling:**
   - Fixed v3 header fields total **44 bytes** (`1 + 8 + 8 + 4 + 4 + 8 + 8 + 1 + 1 + 1 = 44`, offsets `0..43`), followed by variable `BuyerId` (`BuyerIdLength` bytes at offset `44..44+L-1`), variable `EncryptedInternalData` (`>= 0` bytes; typically 256 or 512 bytes per TaxCore SE personalization, Ref. [2]), and the fixed **272-byte** cryptographic tail (`256`-byte RSA-2048 `Signature` + `16`-byte `Hash`).
   - **Minimum v3 Length Floor:** `bytes.length >= 316` (`44 + 0 + 0 + 272 = 316` bytes).
   - **Version Check & Unsupported-Version Manual Fallback:** Read `version = bytes[0]`.
     - If `version == 0x03`: read `buyerIdLength = bytes[43]` (`0..255`) and enforce the exact variable-field bounds check:
       ```text
       44 + buyerIdLength + 272 <= bytes.length
       ```
       (equivalently `buyerIdLength <= bytes.length - 316`, guaranteeing `BuyerId` fits strictly before the 272-byte `Signature + Hash` tail and `EncryptedInternalData` length `>= 0`). Reject any out-of-bounds length with `invalid_receipt_structure`.
     - If `version != 0x03` (e.g., legacy v1/v2 or a future TaxCore v4+ format on the allowlisted `https://suf.purs.gov.rs/v/` origin): MUST NOT crash or assume v3 byte offsets; return `status: "rejected"`, `classification: null`, `errorCode: "unsupported_receipt_version"`, and route the user to Erwin's calm manual expense entry fallback (never fetching online silently).

#### TaxCore v3 `vl` Binary Payload Layout vs. Erwin Offline Trust Boundary (Ref. [2])

| Byte Offset | Size | Field | Offline-Readable? | Erwin `#28` Offline Policy |
| --- | --- | --- | --- | --- |
| N/A | Variable | Outer URL (`https://suf.purs.gov.rs/v/?vl=...`) | **Yes** | Validated against allowlist and stored as `verificationUrl` metadata. |
| `0` | 1 B | `Version` (`0x03` for v3) | **Yes** (unverified) | Checked for `0x03`; other versions fail closed to manual fallback (`unsupported_receipt_version`). |
| `1..8` | 8 B | `RequestedBy` UID (ASCII) | **Yes** (unverified) | Structural header only; not cryptographically authentic offline. |
| `9..16` | 8 B | `SignedBy` UID (ASCII) | **Yes** (unverified) | Structural header only; not cryptographically authentic offline. |
| `17..20` | 4 B | `TotalCounter` (`uint32`) | **Yes** (unverified) | Structural header only. |
| `21..24` | 4 B | `TransactionTypeCounter` (`uint32`) | **Yes** (unverified) | Structural header only. |
| `25..32` | 8 B | `TotalAmount` (scaled by `10^4`) | **Header present, NOT cryptographically verified offline** | **Deliberately NOT auto-trusted as a confirmed total in `#28`.** Because the RSA-2048 signature cannot be verified offline against PURS revocation lists, `#28` sets `offlineAmountAvailable: false` and opens an editable draft visibly badged **"Fiscal Receipt (Unverified Offline Candidate)"** so the user enters/confirms the amount manually (or explicitly taps opt-in online verification). |
| `33..40` | 8 B | `SdcDateTime` (Unix ms) | **Header present, NOT verified offline** | Not auto-trusted offline. |
| `41` | 1 B | `InvoiceType` (`uint8`) | **Yes** (unverified) | Structural header only. |
| `42` | 1 B | `TransactionType` (`uint8`) | **Yes** (unverified) | Structural header only. |
| `43` | 1 B | `BuyerIdLength` (`uint8`, `L`) | **Yes** (unverified) | Bounds-checked: MUST satisfy `44 + L + 272 <= bytes.length`. |
| `44 .. 44+L-1` | `L` B | `BuyerId` (optional) | **Yes** (unverified) | Bounds-checked against tail; not trusted offline. |
| `44+L .. N-273` | `>= 0` B | `EncryptedInternalData` (typically 256 or 512 B) | **No** (encrypted) | Opaque encrypted payload; non-negative length guaranteed by bounds check. |
| `N-272 .. N-17` | 256 B | `Signature` (RSA-2048) | **No** (requires PURS PKI) | Opaque cryptographic tail; length verified structurally. |
| `N-16 .. N-1` | 16 B | `Hash` (integrity digest) | **No** (requires PURS PKI) | Opaque cryptographic tail; length verified structurally. |
| N/A | Server-only | Merchant trade name, store address, PIB, itemized products, VAT breakdown, payment method, revocation status | **No (Online-only)** | Absent from QR; obtainable only via explicit user-consented fetch to `https://suf.purs.gov.rs/v/`. |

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
| **Bosnia & Herzegovina** | Entity eFiskalizacija (RS / FBiH) | QR Code | `fiscal_receipt` | **Unverified (provisional)** | **Deferred** — Entity-split regimes; primary official QR specifications not yet verified. |
| **Albania** | e-Fiskalizimi (`efiskalizimi-app.tatime.gov.al`) | QR Code | `fiscal_receipt` | **Unverified (provisional)** | **Deferred** — Primary official URL/QR schema not yet publicly verified for offline parsing. |
| **Bulgaria** | NRA Ordinance N-18 Receipt QR | QR Code | `fiscal_receipt` | **Unverified (provisional)** | **Deferred** — Primary official NRA Ordinance N-18 Annex 22 specification and test vectors not yet verified. |
| **North Macedonia** | UJP Fiscal Receipt (`MojDDV`) | QR Code | `fiscal_receipt` | **Unverified (provisional)** | **Deferred** — Primary official UJP receipt QR specification not yet publicly verified. |
| **Romania** | RoPay (emerging) | QR Code | — | **Unverified (provisional)** | **Deferred** — Primary official consumer receipt or bill QR specification not yet publicly verified. |
| **Greece** | AADE myDATA / e-Send; IRIS | QR Code | `fiscal_receipt` (AADE) | **Unverified (provisional)** | **Deferred** — Primary official AADE / IRIS QR payload specifications not yet publicly verified. |

---

### 3.2 Detailed Priority 2 Specifications (Verified Open Standards)

#### A. EPC QR Code (SEPA Credit Transfer — `BCD`, Ref. [3])
- **Primary Specification:** European Payments Council, *Quick Response Code: Guidelines to Enable the Data Capture for the Initiation of an SCT*, **EPC069-12 Version 3.1** (19 March 2024; superseding **Version 2.1**, 15 June 2016), §4.1 Element Specification Table & §4.2 Character Set Rules (Ref. [3]).
- **Barcode Type:** QR Code (max 331 bytes, ECC M, Ref. [3] §3).
- **Classification:** `payment_intent`.
- **Supported vs. Deferred Charsets & Pre-UTF-8 Inspection:** Erwin `#29` supports **Charset `1` (UTF-8)** directly (Ref. [3] §4.2). Legacy charsets `2`–`8` (ISO 8859-1/2/4/5/7/10/15) are **explicitly deferred** and rejected with `unsupported_charset`. As mandated in Section 1.1 item 2, when raw scanner bytes are provided, the ASCII 3-line EPC header (`BCD`, version, charset) MUST be inspected **after the byte cap and before strict UTF-8 decoding** so genuine legacy non-UTF-8 EPC payloads deterministically return `unsupported_charset` rather than `invalid_utf8`.
- **Structure (Ref. [3] EPC069-12 v3.1 §4.1 Element Specification Table):** Newline-delimited (`\n` or `\r\n`), up to 12 lines, with **NO trailing line separator after the last populated element**:
  1. `BCD` (Service Tag, mandatory)
  2. `001` or `002` (Version, mandatory)
  3. Character Set: `1` (UTF-8, supported in `#29`; `2`–`8` deferred -> `unsupported_charset`, Ref. [3] §4.2)
  4. `SCT` (Identification, mandatory)
  5. BIC (8 or 11 chars): **mandatory in version `001`**; in **version `002`**, **optional for EEA IBANs** and **mandatory for SEPA payment transactions involving SCT scheme participants from non-EEA countries** (e.g., `CH`, `GB`, `MC`, `SM`, `AD`, `VA`, `GI`, per **EPC069-12 v3.1 §4.1 Element Specification Table, element `BIC` / AT-C002**, and **EPC069-12 v2.1 §4.1, element `BIC` / AT-23 Footnote 1**).
  6. Beneficiary Name (mandatory, max 70 chars)
  7. Beneficiary IBAN (mandatory, valid ISO 13616 MOD-97 IBAN, max 34 chars)
  8. Amount (optional): `EUR` + decimal with **dot (`.`)** (e.g., `EUR42.75`, range `EUR0.01`–`EUR999999999.99`, max 2 decimals -> integer euro-cents, Ref. [3] §4.1)
  9. Purpose (optional, 4-char ISO 20022 code)
  10. Structured Remittance Reference (optional, ISO 11649, max 35 chars; mutually exclusive with line 11)
  11. Unstructured Remittance Text (optional, max 140 chars; mutually exclusive with line 10)
  12. Beneficiary-to-Originator Information (optional, max 70 chars)

#### B. Croatian HUB-3A (`HRVHUB30`, Ref. [4])
- **Primary Specification:** Croatian Banking Association (*Hrvatska udruga banaka* — HUB), *Format zapisa PDF417 2D bar-koda prema HUB 3 standardu (EUR)* (§2–§3 Field Table, Ref. [4]).
- **Barcode Type:** **PDF417 2D stacked barcode (NOT a QR code).**
  - **Scanner Implication:** The Flutter camera module MUST enable `BarcodeFormat.pdf417` alongside `BarcodeFormat.qrCode`, and the scan overlay should guide users for wide rectangular barcodes.
- **Classification:** `payment_intent`.
- **Structure (Ref. [4] §2–§3, Figure 2 — Header + 13 data fields):** Newline-delimited (`\n`, LF), UTF-8, 14 lines:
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
- **Primary Specification:** SIX Interbank Clearing AG, *Swiss Implementation Guidelines QR-bill*, **Version 2.3** (valid from 21 November 2025, §4.2 Data Structure & §4.3 Field Validation Rules; replacing v2.2 of 22 February 2021, Ref. [7]). Note: from 21 November 2025 (v2.3), only structured address type `S` is permitted on newly issued bills; parsers may optionally tolerate legacy v2.2 `K` addresses on older invoices.
- **Barcode Type:** QR Code (UTF-8, ECC M).
- **Classification:** `payment_intent`.
- **Structure (Ref. [7] §4.2–§4.3):** Newline-delimited (`\r\n` or `\n`), structured 31+ lines:
  - Line 1: `SPC` (fixed)
  - Line 2: `0200` (fixed version)
  - Line 3: `1` (UTF-8)
  - Line 4: Creditor IBAN / QR-IBAN (`CH` or `LI`, 21 chars, MOD-97 validated)
  - Lines 5–11: Creditor Address (`S` structured per v2.3, or legacy `K` combined + Name, Street/Line1, Building/Line2, Postal Code, City, Country)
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
- **Primary Specification:** Tax Administration / Revenue and Customs Administration of Montenegro, *Fiscalization Service — Functional Specification* (*Fiskalni Servis – Funkcionalna specifikacija*, v1.0, QR Code Verification section) and *Montenegro EFI Technical Overview* (v1.0, `#/verify` QR URL parameter table, Ref. [8]).
- **Barcode Type:** QR Code.
- **Classification:** `fiscal_receipt` (unverified offline candidate).
- **URL Structure (Hash-Fragment Route, Ref. [8]):**
  ```text
  https://mapr.tax.gov.me/ic/#/verify?iic=<32hex>&tin=<PIB>&crtd=<ISO8601>&ord=<int>&bu=<code10>&cr=<code10>&sw=<code10>&prc=<decimal_eur>
  ```
- **Fragment-Route Parsing Rule (Critical):** The parameters `iic`, `tin`, `crtd`, `ord`, `bu`, `cr`, `sw`, and `prc` sit inside the **URL hash fragment after `#`** (`#/verify?...`), **NOT** in standard `Uri.queryParameters` (which will be empty!). Furthermore, parsers MUST **NOT** call `Uri.splitQueryString` (because it returns a `Map<String, String>` and silently collapses/discards duplicate keys). Parsers MUST:
  1. Validate `uri.scheme == 'https'`, `uri.host == 'mapr.tax.gov.me'`, `uri.path == '/ic/'`, no credentials, and empty `uri.query`.
  2. Extract raw `uri.fragment` and verify it starts with `/verify?`.
  3. Split the raw substring after `/verify?` on `&` into raw `key=value` pairs without collapsing them (reject empty segments or pairs missing `=`).
  4. Validate percent-encoding on each raw key and value (reject malformed `%` escapes with `invalid_percent_encoding`), percent-decode each key **once** (`Uri.decodeQueryComponent`), and track seen decoded keys in a `Set<String>`. If any decoded key appears more than once (including percent-encoded aliases such as `prc` and `%70rc`), reject immediately with `duplicate_query_param` **before** mapping fields.
  5. Validate required parameters (`iic`, `tin`, `crtd`, `ord`, `bu`, `cr`, `sw`, `prc`) and parse `prc` as a positive dot-decimal EUR amount into integer euro-cents.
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
        },
        {
          "if": { "properties": { "status": { "enum": ["rejected", "unsupported"] } } },
          "then": {
            "properties": {
              "classification": { "const": null }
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

### 4.2 Sanitized Synthetic Fixtures (16 Examples: 8 Valid, 8 Malformed/Malicious)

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
    "id": "nbs_ips_valid_no_prefilled_amount",
    "description": "Valid NBS IPS QR (K:PR) with mandatory tag I set to NBS Annex 1 no-prefilled-amount zero representation (RSD0,00); parsed as payment_intent with null amount and manual entry fallback.",
    "format": "nbs_ips_qr",
    "barcodeType": "qr",
    "rawPayload": "K:PR|V:01|C:1|R:265000000000012326|N:Primer Udruzenje\nBeograd|I:RSD0,00|SF:289|S:Dobrovoljna uplata",
    "expected": {
      "status": "parsed",
      "classification": "payment_intent",
      "errorCode": null,
      "merchantName": "Primer Udruzenje",
      "recipientAccount": "265000000000012326",
      "amountMinorUnits": null,
      "currency": "RSD",
      "description": "Dobrovoljna uplata",
      "reference": null,
      "verificationUrl": null,
      "offlineAmountAvailable": false,
      "requiresUserConsentForNetwork": false,
      "networkFetchAttempted": false,
      "autoExecutePayment": false
    }
  },
  {
    "id": "rs_efiskalizacija_url_candidate_offline_fallback",
    "description": "Valid Serbian eFiskalizacija HTTPS verification URL with synthetic 332-byte TaxCore v3-shaped Base64 payload (44-byte fixed header with Version=0x03 and BuyerIdLength=0, 16-byte EncryptedInternalData, 256-byte Signature, 16-byte Hash; 44+0+272=316<=332); recognized as an unverified fiscal_receipt URL candidate with zero network calls and manual offline amount fallback.",
    "format": "rs_efiskalizacija",
    "barcodeType": "qr",
    "rawPayload": "https://suf.purs.gov.rs/v/?vl=A1RFU1QwMDAxVEVTVDAwMDIBAAAAAQAAAMDh5AAAAAAAAJY%2BRp0BAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA%3D",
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
      "verificationUrl": "https://suf.purs.gov.rs/v/?vl=A1RFU1QwMDAxVEVTVDAwMDIBAAAAAQAAAMDh5AAAAAAAAJY%2BRp0BAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA%3D",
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
    "id": "malformed_nbs_ips_missing_amount_tag",
    "description": "Invalid counterpart to nbs_ips_valid_no_prefilled_amount: K:PR payload omitting mandatory tag I (NBS Recommendations item 12) must be rejected with missing_required_tag.",
    "format": "nbs_ips_qr",
    "barcodeType": "qr",
    "rawPayload": "K:PR|V:01|C:1|R:265000000000012326|N:Primer Udruzenje|SF:289|S:Missing I tag",
    "expected": {
      "status": "rejected",
      "classification": null,
      "errorCode": "missing_required_tag",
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
    "description": "Allowlisted eFiskalizacija host/path with valid Base64 ('Hello', 5 bytes) that fails TaxCore v3 minimum-length gate (<316 bytes).",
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
    "id": "malformed_rs_efiskalizacija_buyer_id_out_of_bounds",
    "description": "Allowlisted eFiskalizacija URL with valid Base64, 316-byte length (passes >=316 minimum), and Version=0x03, but BuyerIdLength=16 at offset 43 so 44+16+272=332>316; must be rejected with invalid_receipt_structure.",
    "format": "rs_efiskalizacija",
    "barcodeType": "qr",
    "rawPayload": "https://suf.purs.gov.rs/v/?vl=A1RFU1QwMDAxVEVTVDAwMDIBAAAAAQAAAMDh5AAAAAAAAJY%2BRp0BAAAAABAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA%3D%3D",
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
    "id": "malformed_me_efi_duplicate_fragment_param",
    "description": "Montenegro EFI hash-fragment URL containing a repeated prc parameter; must reject duplicate decoded keys before field mapping instead of collapsing them via Uri.splitQueryString.",
    "format": "me_efi_qr",
    "barcodeType": "qr",
    "rawPayload": "https://mapr.tax.gov.me/ic/#/verify?iic=EA26D5BE7F45827026108F825A8A512B&tin=91806031&crtd=2026-04-12T13:50:13%2B02:00&ord=6&bu=bg517kw842&cr=xb131ap287&sw=gz434bv927&prc=19.90&prc=1.00",
    "expected": {
      "status": "rejected",
      "classification": null,
      "errorCode": "duplicate_query_param",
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
   - *Decision on General Rules on Instant Credit Transfers* (*Odluka o opštim pravilima za izvršavanje instant transfera odobrenja*, Official Gazette of RS No. 65/2018, 78/2018, 20/2019, 125/2020), **Annex 1: Standardised Two-Dimensional Code (QR Quick Response)** (Table 1 tag definitions, Tag `I` amount & `RSD0,00`/`RSD0,` rule, Tag `RO` model-97 rule; official PDF: `https://www.nbs.rs/export/sites/NBS_site/documents-eng/propisi/propisi-ps/instant_odobrenja_e_201810_prilog.pdf`).
   - *NBS Recommendations for Preparation and Validation of NBS IPS QR Code* (Version 2, items 2, 7, 12 — `K:PR` mandatory Tag `I` 5–18 chars; official English PDF: `https://ips.nbs.rs/PDF/pdfPreporukeValidacijaEng.pdf`, Serbian PDF: `https://ips.nbs.rs/PDF/pdfPreporukeValidacija.pdf`).
2. **[2] Tax Administration of the Republic of Serbia (PURS) — eFiskalizacija & TaxCore `vl` Format:**
   - *Law on Fiscalization* (*Zakon o fiskalizaciji*, Official Gazette of RS No. 153/2020, 96/2021, 138/2022).
   - *PURS SUF / TaxCore Official Documentation — Create Verification URL* (`https://tap.suf.purs.gov.rs/help/view/1920647237/Create-Verification-URL/en-US`), *Verify Invoice* (`https://tap.suf.purs.gov.rs/help/view/1342300506/Verify-Invoice/en-US`), and *TaxCore Fiscalization APDU & Encrypted Internal Data* (`https://tap.sandbox.taxcore.online/help/view/1060897340/Fiscalization/en-US`).
3. **[3] European Payments Council (EPC) — SEPA Credit Transfer QR Code:**
   - *Quick Response Code: Guidelines to Enable the Data Capture for the Initiation of an SCT*, **EPC069-12 Version 3.1** (issued & effective 19 March 2024, §4.1 Element Specification Table including AT-C002 non-EEA BIC rule and trailing-separator rule, §4.2 Character Sets; official PDF: `https://www.europeanpaymentscouncil.eu/sites/default/files/kb/file/2024-03/EPC069-12%20v3.1%20Quick%20Response%20Code%20-%20Guidelines%20to%20Enable%20the%20Data%20Capture%20for%20the%20Initiation%20of%20an%20SCT.pdf`) and **Version 2.1** (15 June 2016, §4.1 AT-23 Footnote 1; official PDF: `https://www.europeanpaymentscouncil.eu/sites/default/files/KB/files/EPC069-12%20v2.1%20Quick%20Response%20Code%20-%20Guidelines%20to%20Enable%20the%20Data%20Capture%20for%20the%20Initiation%20of%20a%20SCT.pdf`).
4. **[4] Croatian Banking Association (HUB) — HUB-3A 2D Barcode:**
   - *Format zapisa PDF417 2D bar-koda prema HUB 3 standardu (EUR)* (§2–§3 Field Table & Figure 2; official PDF: `https://www.hub.hr/sites/default/files/inline-files/2DBK_EUR_Uputa_1.pdf`).
5. **[5] Tax Administration of the Republic of Croatia — Fiskalizacija QR Code:**
   - *Fiskalizacija — Tehnička specifikacija za korisnike*, **Version 2.0** (QR Code `/rn` URL format for `jir`/`zki`, `datv`, `izn`; official PDF: `https://porezna-uprava.gov.hr/UserDocsImages/arhiva/HR_Fiskalizacija/Documents/Fiskalizacija%20-%20Tehnicka%20specifikacija%20za%20korisnike_v2.0.pdf`) and **Version 2.7** (21 July 2026; official PDF: `https://porezna-uprava.gov.hr/UserDocsImages/Fiskalizacija/Tehni%C4%8Dke%20specifikacije/Fiskalizacija%20-%20Tehnicka%20specifikacija%20za%20korisnike_v2.7%20(21.07.2026.).pdf`).
6. **[6] Bank Association of Slovenia (ZBS) — UPN QR:**
   - *Navodila za programerje — Tehnični standard za obrazec UPN QR* (§3 Record Structure & §4 Control Sum Calculation; official PDF: `https://www.upn-qr.si/uploads/files/NavodilaZaProgramerjeUPNQR.pdf`).
7. **[7] SIX Interbank Clearing AG — Swiss QR-bill:**
   - *Swiss Implementation Guidelines QR-bill*, **Version 2.3** (valid from 21 November 2025, §4.2 Data Structure & §4.3 Field Validation Rules; official PDF: `https://www.six-group.com/dam/download/banking-services/standardization/qr-bill/ig-qr-bill-v2.3-en.pdf`).
8. **[8] Tax Administration / Revenue and Customs Administration of Montenegro — EFI:**
   - *Fiscalization Service — Functional Specification* (*Fiskalni Servis – Funkcionalna specifikacija*, Version 1.0, QR Code Verification section; official Government of Montenegro PDF: `https://wapi.gov.me/download/ba79970b-b6ac-48b5-b034-d5ce6230dcab?version=1.0`).
   - *Montenegro Electronic Fiscalization (EFI) Technical Overview* (Version 1.0, QR URL `#/verify` query parameter table `iic`/`tin`/`crtd`/`ord`/`bu`/`cr`/`sw`/`prc`; official Government of Montenegro document: `https://wapi.gov.me/download-preview/250128d9-1e8c-4a5f-a394-b5543d75e601?version=1.0`).

---

## 6. Downstream Parser Invariants (`#28` & `#29`)

Every parser implementation in `#28` (Serbian Priority 1) and `#29` (Balkan & European Priority 2) MUST uphold these non-negotiable invariants:

1. **Registry & Determinism (`QrPayloadParserRegistry`):**
   - Pure Dart functions with zero Flutter UI imports and zero network/disk side effects.
   - Shared pre-parser gate enforces the 4,096-byte length cap, pre-UTF-8 ASCII header probe (EPC charset `2`–`8` / UPN ISO-8859-2 transcoding when raw bytes are supplied), strict UTF-8/control-char/bidi sanitization, and scheme checks before dispatching to format parsers.
   - Parsers are tried in deterministic priority order; ambiguous or partially valid payloads MUST fail closed (`rejected`), never silently misclassify.
2. **Strict Classification Preservation (Scoped to Successful `parsed` Results):**
   - **On successful `parsed` results (`status == "parsed"`):**
     - `nbs_ips_qr`, `epc_sepa_qr`, `hr_hub3a`, `si_upn_qr`, and `ch_qr_bill` MUST ALWAYS return `classification = payment_intent`.
     - `rs_efiskalizacija`, `me_efi_qr`, and `hr_fiskalizacija` MUST ALWAYS return `classification = fiscal_receipt`.
   - **On `rejected` and `unsupported` results (`status == "rejected"` or `status == "unsupported"`):**
     - `classification` MUST be `null` (or absent in strongly typed sealed result variants that do not carry a classification), even when a candidate format was identified before failing validation (e.g., rejected `nbs_ips_qr`, `rs_efiskalizacija`, or `me_efi_qr` payloads).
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
