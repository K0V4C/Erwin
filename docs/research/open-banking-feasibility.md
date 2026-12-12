# Open Banking / PSD2 Consented Read-Only Feasibility Study

- **Status:** Research Complete — Implementation Cloud-Blocked ([`#45`](https://github.com/K0V4C/Erwin/issues/45))
- **Tracking Issues:** Research [`#14`](https://github.com/K0V4C/Erwin/issues/14) -> Cloud-Blocked Implementation [`#45`](https://github.com/K0V4C/Erwin/issues/45)
- **Verification Date:** `2026-12-12`
- **Advisory Notice:** This document is a non-binding technical, regulatory, and security feasibility assessment. It does **not** select a vendor, provision cloud infrastructure, authorize AISP licensing, or commit Erwin to implementing bank connectivity. All vendor, legal, and budget decisions are deferred to explicit owner sign-off in Section 8.

## 1. Executive Summary

- **Licensed read-only Open Banking is feasible for EU and UK accounts, not for non-EU Western Balkan accounts.** Under EU PSD2 and UK Open Banking, licensed Account Information Service Providers (AISPs) can legally fetch consented read-only balances and transactions from regulated banks (`ASPSPs`). However, **Serbia, Bosnia & Herzegovina, Montenegro, North Macedonia, and Albania** sit outside EU PSD2 passporting and have **none or near-zero** licensed retail bank API coverage through major aggregators.
- **Operate under a licensed aggregator's AISP umbrella — do not pursue Erwin's own AISP license.** Direct AISP authorization requires National Competent Authority (NCA) approval, Professional Indemnity Insurance (PII), security audits, and ongoing regulatory reporting, which is disproportionate for an offline-first personal-finance app.
- **Mandatory backend proxy architecture with zero client secrets.** Client binaries (`android`, `ios`, `macos`, `linux`, `windows`, `web`) must never contain aggregator API secrets, QWAC/QSEAL certificates, or bank OAuth tokens. All token exchanges, refresh calls, and revocations must run behind an authenticated Erwin backend proxy with deny-by-default per-user authorization aligned with [`docs/cloud-setup.html`](../cloud-setup.html).
- **Design consent UX for the conservative 90-day SCA worst case.** While EU RTS amendments extend the SCA exemption window to 180 days and the UK uses 90-day TPP reconfirmation, many ASPSPs and aggregators still enforce 90-day renewal or shorter bank-specific policies, plus a 4-requests-per-day cap on unattended background refreshes.
- **Permanent hard prohibitions apply across all jurisdictions.** Credential screen-scraping, reverse-engineered private bank APIs, non-PSD2 scraping connectors, Payment Initiation (PISP), and client-side privileged credentials are permanently out of scope.
- **Recommendation:** Keep [`#45`](https://github.com/K0V4C/Erwin/issues/45) deferred until Erwin's offline-first core (manual transactions [`#22`](https://github.com/K0V4C/Erwin/issues/22), QR capture [`#28`](https://github.com/K0V4C/Erwin/issues/28)/[`#29`](https://github.com/K0V4C/Erwin/issues/29), CSV import [`#37`](https://github.com/K0V4C/Erwin/issues/37)) and cloud auth foundation ([`#40`](https://github.com/K0V4C/Erwin/issues/40)) are shipped, and only proceed if EU/UK user demand justifies recurring aggregator and backend proxy costs.

---

## 2. Regulatory & Licensing Framework

### 2.1 EU PSD2, EBA RTS on SCA & CSC, and PSD3 / PSR Trajectory

- **EU PSD2 (Directive (EU) 2015/2366):** Establishes regulated **Account Information Service Providers (AISPs)** and requires EU/EEA Account Servicing Payment Service Providers (`ASPSPs`, i.e., banks) to expose dedicated or fallback interfaces for consented read-only account access (AIS) without requiring commercial contracts with each bank.
- **EBA RTS on SCA & CSC (Commission Delegated Regulation (EU) 2018/389, amended by (EU) 2022/2360):**
  - **90-day baseline vs. 180-day exemption update:** Original Article 10 permitted an SCA exemption for account information access up to **90 days**. Commission Delegated Regulation (EU) 2022/2360 (applicable from July 2023) extended the Article 10a AISP exemption window to **180 days** when accessing balances and the last 90 days of transactions through an AISP. In practice, individual banks and aggregators still vary (some default to 90 days or shorter bank-defined limits), so Erwin's UX must treat **90 days** as the conservative design baseline.
  - **Transaction history >90 days:** Accessing transaction history older than 90 days generally triggers fresh Strong Customer Authentication (SCA) with the bank at consent time.
  - **Unattended background refresh cap:** Article 36(5) limits AISPs to **at most 4 unattended requests per 24-hour period per account** when the Payment Service User (PSU) is not actively requesting data. Active user-initiated refreshes are separate, though individual ASPSPs still enforce endpoint-level throttling.
- **EU PSD3 & Payment Services Regulation (PSR) Trajectory:** The EU PSD3/PSR legislative package refines Open Banking by replacing parts of the directive with directly applicable regulation (PSR), mandating **customer permission dashboards** at banks (making user-side bank revocation easier and more frequent), tightening dedicated API reliability and parity requirements, and clarifying SCA rules. Erwin's architecture must assume users will revoke consents directly inside their bank's permission dashboard without notifying Erwin first.

### 2.2 UK Open Banking (Post-Brexit Perimeter)

- **Separate Regulatory Regime:** Post-Brexit, EU/EEA AISP authorizations do **not** passport into the United Kingdom, and UK FCA authorizations do **not** passport into the EEA. Supporting both EU and UK accounts requires an aggregator holding **both** an EEA NCA authorization and a UK **Financial Conduct Authority (FCA)** AISP authorization under the **Payment Services Regulations 2017 (PSRs 2017)**, aligned with **Open Banking Ltd (OBL)** standards.
- **UK 90-Day Reconfirmation Rule:** Under FCA amendments to UK SCA-RTS, UK users do not have to perform full bank-side SCA every 90 days for continuous AISP access; instead, they perform **90-day reconfirmation directly with the AISP/TPP** (explicitly confirming they wish to continue sharing data). If reconfirmation is missed, access expires and full bank SCA is required to reconnect.

### 2.3 Operating Under a Licensed Aggregator vs. Own AISP License

| Dimension | Licensed Aggregator Umbrella (Recommended if `#45` proceeds) | Erwin's Own AISP License |
| :--- | :--- | :--- |
| **Regulatory Authorization** | Aggregator is the regulated AISP (EEA NCA and/or UK FCA); Erwin acts as a technical/partner application under the aggregator's licensed flow. | Erwin must incorporate a regulated legal entity in the EEA (and separately in the UK for UK coverage) and obtain NCA/FCA AISP registration. |
| **Approval Timeline** | Weeks (commercial onboarding, KYB/due diligence, technical integration). | Typically 6–18+ months per jurisdiction (EEA + separate UK application). |
| **Capital & PII Insurance** | Covered by the aggregator's license (Erwin still carries normal business/commercial terms). | Mandatory Professional Indemnity Insurance (PII) or comparable guarantee calculated under EBA guidelines, plus legal/compliance advisory fees. |
| **Certificates & NCA Audits** | Aggregator manages eIDAS QWAC/QSEAL certificates, OBIE directory certs, and regulatory incident reporting. | Erwin must procure/rotate eIDAS QWAC/QSEAL certificates, maintain security audit trails, and submit periodic NCA regulatory returns. |
| **Bank Connector Maintenance** | Aggregator absorbs ASPSP API breaking changes, per-bank quirks, and outage monitoring. | Erwin must integrate and maintain hundreds of fragmented Berlin Group / STET / PolishAPI / UK OB bank adapters directly. |
| **GDPR Roles & Duties** | Aggregator acts as independent controller (or regulated AISP) for bank retrieval; Erwin is **data controller** for data stored/processed in Erwin and must execute a DPA, privacy notice, and deletion workflows. | Erwin is sole regulated AISP and sole GDPR data controller with full statutory liability across all data flows. |
| **User-Facing AISP Attribution** | **Mandatory:** Consent screens and bank redirects display the **licensed aggregator's regulated entity name** (e.g., GoCardless SAS/Ltd, Tink AB, Yapily Connect Ltd) as the AISP alongside Erwin's app name. | Erwin's own regulated entity name appears directly on bank consent screens. |
| **Fit for Erwin** | **Viable** once EU/UK scale and budget justify recurring vendor fees. | **Not viable** — extreme regulatory, legal, and maintenance overhead for a personal-finance app. |

---

## 3. Regional Coverage Reality (EU vs. Non-EU Balkans)

Erwin's core roadmap explicitly serves English and Balkan users. Open Banking feasibility splits sharply along the **EU/EEA legal boundary**.

> **Critical Distinction — SEPA Accession Is Not PSD2 Passporting:** Albania, Montenegro, North Macedonia, and Serbia entered the Single Euro Payments Area (SEPA) geographical scope between late 2024 and 2025 (with operational SEPA credit transfers launching in 2025–2026), and Bosnia & Herzegovina has applied. **SEPA membership enables cross-border euro credit transfers; it does NOT grant EU PSD2 AISP passporting or force domestic banks to expose EU-standardized AIS APIs to EEA-licensed aggregators.**

| Country | Code | EU / PSD2 Status | Licensed Aggregator Retail Bank Coverage (AIS) | Practical Reality & Erwin Fallback |
| :--- | :--- | :--- | :--- | :--- |
| **Croatia** | `HR` | EU Member (PSD2 applies) | **Broad** across major retail banks (ZABA, PBZ, Erste, Raiffeisen, OTP, HPB, etc.) via EU-licensed AISPs. | Mandatory PSD2 APIs exist, but per-bank quirks (short token TTLs, inconsistent merchant fields, occasional bank API downtime) require defensive sync UX. |
| **Slovenia** | `SI` | EU Member (PSD2 applies) | **Broad** across major retail banks (NLB, OTP/SKB, Intesa Sanpaolo, UniCredit, etc.) via EU-licensed AISPs. | Same PSD2 mandate as `HR`; verify exact bank-by-bank transaction history depth during Gate 3 sandbox testing. |
| **Bulgaria** | `BG` | EU Member (PSD2 applies) | **Broad** across major retail banks (DSK, UniCredit Bulbank, UBB, Postbank, Fibank, etc.) via EU-licensed AISPs. | PSD2-mandated APIs; real-world API uptime and pending-transaction formatting vary by bank. |
| **Romania** | `RO` | EU Member (PSD2 applies) | **Broad** across major retail banks (Banca Transilvania, BCR, BRD, ING, Raiffeisen, CEC, etc.) via EU-licensed AISPs. | PSD2-mandated APIs; verify RON/EUR multi-currency account representation during Gate 3. |
| **Greece** | `GR` | EU Member (PSD2 applies) | **Broad** across systemic banks (NBG, Eurobank, Alpha Bank, Piraeus) via EU-licensed AISPs. | PSD2-mandated APIs; verify per-bank consent duration and transaction categorization quality during Gate 3. |
| **Serbia** | `RS` | **Non-EU** (PSD2 inapplicable) | **None / Near-zero** via EU/UK-licensed PSD2 aggregators. Domestic payment law has evolved toward EU alignment (including NBS IPS and SEPA scope), but EU AISP passporting does not apply. | **Offline-first fallback is primary:** manual entry ([`#22`](https://github.com/K0V4C/Erwin/issues/22)), Serbian IPS & eFiskalizacija QR scanning ([`#28`](https://github.com/K0V4C/Erwin/issues/28)), and bank CSV import ([`#37`](https://github.com/K0V4C/Erwin/issues/37)). |
| **Bosnia & Herzegovina** | `BA` | **Non-EU** (PSD2 inapplicable) | **None** via licensed PSD2 aggregators. Outside EEA and not yet operationally in SEPA. | **Offline-first fallback is primary:** manual entry ([`#22`](https://github.com/K0V4C/Erwin/issues/22)), Balkan QR formats ([`#29`](https://github.com/K0V4C/Erwin/issues/29)), and CSV import ([`#37`](https://github.com/K0V4C/Erwin/issues/37)). |
| **Montenegro** | `ME` | **Non-EU** (PSD2 inapplicable) | **None** via licensed PSD2 aggregators despite SEPA transfer admission. | **Offline-first fallback is primary:** manual entry ([`#22`](https://github.com/K0V4C/Erwin/issues/22)), Balkan QR formats ([`#29`](https://github.com/K0V4C/Erwin/issues/29)), and CSV import ([`#37`](https://github.com/K0V4C/Erwin/issues/37)). |
| **North Macedonia** | `MK` | **Non-EU** (PSD2 inapplicable) | **None** via licensed PSD2 aggregators despite SEPA transfer admission. | **Offline-first fallback is primary:** manual entry ([`#22`](https://github.com/K0V4C/Erwin/issues/22)), Balkan QR formats ([`#29`](https://github.com/K0V4C/Erwin/issues/29)), and CSV import ([`#37`](https://github.com/K0V4C/Erwin/issues/37)). |
| **Albania** | `AL` | **Non-EU** (PSD2 inapplicable) | **None** via licensed PSD2 aggregators despite SEPA transfer admission and domestic fast-payment rollout. | **Offline-first fallback is primary:** manual entry ([`#22`](https://github.com/K0V4C/Erwin/issues/22)), Balkan QR formats ([`#29`](https://github.com/K0V4C/Erwin/issues/29)), and CSV import ([`#37`](https://github.com/K0V4C/Erwin/issues/37)). |
| **United Kingdom** | `UK` | **Non-EU, UK OB applies** | **Broad** across major UK retail banks under FCA PSRs 2017 / Open Banking Ltd standards. | Requires an aggregator holding a separate UK FCA AISP license (not just EEA). |

### Scraping-Connector Trap Warning

Some global aggregators advertise "50+ countries" including non-EU Balkan banks by mixing **regulated EU PSD2/UK OB API connectors** with **non-PSD2 credential-scraping or screen-automation connectors**. Enabling non-PSD2 connectors violates Erwin's security and legal policy (Section 7). If Erwin ever integrates an aggregator, the backend proxy **must enforce an explicit allowlist restricting connections strictly to regulated PSD2 / UK Open Banking API connectors** and reject non-API/scraping connectors at the API layer.

---

## 4. Licensed Read-Only Aggregator Comparison Matrix

All facts below were checked against official documentation as of **`2026-12-12`**. Per Erwin's engineering honesty standard ([`docs/product-spec.md`](../product-spec.md) §1), unpublished commercial rates are explicitly marked **sales-gated** rather than estimated from third-party blogs.

| Provider | AISP Model (EU / UK) | EU Balkan Coverage (`HR, SI, BG, RO, GR`) | Non-EU Balkan Licensed Coverage (`RS, BA, ME, MK, AL`) | Commercial Tiers & Pricing | Sandbox Access | Consent Window & Rate Limits | Read-Only (AIS) Guarantee |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **GoCardless Bank Account Data** *(formerly Nordigen)* | **EU:** GoCardless SAS (authorized AISP across EEA). **UK:** GoCardless Ltd (FCA-authorized AISP). | **Supported** across EEA PSD2 markets (institution list exposed dynamically via Bank Account Data API). | **None** (EEA/UK PSD2 scope only). | Sales-gated / quote required — verify at Decision Gate 3 *(historically offered a self-serve free tier for legacy Nordigen accounts; commercial packaging and self-serve eligibility must be re-verified directly with GoCardless before commitment)*. | Developer sandbox / test institution (`SANDBOXFINANCE_SFIN0000`) available via docs/onboarding; verify live account eligibility at Gate 3. | Up to 90 days continuous access (or bank-permitted RTS window up to 180 days) and up to 24 months initial history where bank permits; banks enforce down to **4 API calls/day per account per endpoint** (details, balances, transactions). | **Yes — AIS-only product** (Bank Account Data is strictly read-only account information; GoCardless payment products are separate APIs/contracts). |
| **Tink** *(a Visa solution)* | **EU:** Tink AB (Swedish FSA / Finansinspektionen authorized AISP/PISP, EEA-passported). **UK:** FCA-authorized UK entity. | **Partial to Broad** — strong in Western/Northern Europe; exact institution depth in `HR, SI, BG, RO, GR` must be verified against Tink's live market list at Gate 3. | **None** (EEA + UK Open Banking scope). | Sales-gated / quote required — verify at Decision Gate 3 *(enterprise/usage-based per product; monthly minimums typically apply)*. | Tink Console provides developer sandbox with demo banks; production requires commercial onboarding and KYB. | Follows EU PSD2/RTS (90–180 days depending on bank) and UK 90-day reconfirmation; respects PSD2 4x/day unattended background refresh cap. | **Yes — scope-enforced** (Tink offers both AIS and PIS; Erwin must contract and configure **AIS/Transactions scopes only**, disabling PIS at contract and OAuth app level). |
| **Salt Edge** | **EU:** EEA-licensed AISP (via EU entity). **UK:** FCA-authorized AISP (Salt Edge Ltd). Also sells TPP/ASPSP compliance tooling. | **Broad** across EU PSD2 markets (`HR, SI, BG, RO, GR`). | **None via licensed PSD2 APIs.** *(Warning: Salt Edge's broader global catalog includes non-PSD2/non-API connectors in non-EU countries; those are **prohibited** for Erwin.)* | Sales-gated / quote required — verify at Decision Gate 3 *(tier-based commercial plans with per-connection/API usage fees)*. | Sandbox with fake/test providers available upon developer registration; live PSD2 access requires KYB and commercial agreement. | PSD2/RTS consent lifecycle (90–180 days per bank) + UK 90-day reconfirmation; enforces 4x/day unattended refresh cap on PSD2 connectors. | **Yes — scope-enforced** (Salt Edge supports AIS and PIS; Erwin must contract AIS-only and enforce PSD2-only API connectors, blocking scraping connectors). |
| **Yapily** | **EU:** Authorized AISP/PISP in EEA (Bank of Lithuania). **UK:** Yapily Connect Ltd (FCA-authorized AISP/PISP). | **Partial** — strong in UK, DE, FR, IT, NL, IE; exact retail bank depth in `HR, SI, BG, RO, GR` varies and must be verified at Gate 3. | **None** (EEA + UK Open Banking scope). | Sales-gated / quote required — verify at Decision Gate 3 *(custom commercial pricing by volume and stage)*. | Developer dashboard and sandbox institutions available; production requires commercial contract and compliance review. | PSD2/RTS 90–180 day consent lifecycle and UK 90-day reconfirmation; bank-enforced 4x/day unattended refresh cap. | **Yes — scope-enforced** (Yapily exposes separate AIS Data and PIS Payment APIs; Erwin must provision AIS-only credentials and disable PIS). |
| **Plaid** *(Europe / UK)* | **UK:** Plaid Financial Ltd (FCA-authorized AISP/PISP). **EU:** Plaid B.V. (Dutch Central Bank / DNB-authorized AISP/PISP, EEA-passported). | **Limited / Selective** — Plaid Europe focuses heavily on UK and major Western European markets (DE, FR, ES, NL, IE, etc.); `HR, SI, BG, RO, GR` coverage is sparse or absent — must be verified in Plaid's live Coverage Explorer at Gate 3. | **None** for licensed retail Open Banking. | Sales-gated / quote required — verify at Decision Gate 3 *(usage-based per-connected-account / API call; European production tiers require sales approval)*. | Free Sandbox environment with synthetic test institutions; Production requires application review and security questionnaire. | UK 90-day reconfirmation and EU PSD2/RTS consent windows; enforces ASPSP background refresh limits (4x/day cap). | **Yes — scope-enforced** (Plaid offers Transactions/Balance AIS products separate from Payment Initiation; Erwin must request only read-only AIS products). |

> **Note on Additional EU-Focused Alternatives:** If owners evaluate EU-only specialists at Decision Gate 3, **Enable Banking** (Nordic/EEA PSD2 aggregator) and **TrueLayer** (UK/Western EU focus) are notable licensed AISPs to benchmark against the five primary candidates above, subject to the same sales-gated pricing verification and non-EU Balkan coverage constraints.

### Key Vendor Tradeoffs for Erwin

1. **GoCardless Bank Account Data** is the only candidate whose target product is **architecturally AIS-only** with broad EEA coverage including EU Balkan states, but owners must verify current commercial pricing and self-serve availability at Gate 3 before relying on it.
2. **Salt Edge** offers wide EU Balkan PSD2 coverage, but requires strict technical and contractual guardrails so non-PSD2/scraping connectors are never enabled.
3. **Tink, Yapily, and Plaid** are enterprise-grade platforms with strong UK/Western EU reliability, but carry sales-gated minimums and thinner coverage in Southeastern Europe (`HR, SI, BG, RO, GR`) that must be validated bank-by-bank against Erwin's user base.

---

## 5. Consent Lifecycle, 90-Day SCA UX & Cross-Platform Handoff

### 5.1 Consent State Machine

Erwin tracks each linked bank consent independently per user on the backend and mirrors non-sensitive status metadata to the client:

```text
                       [User initiates link]
                                 |
                                 v
                           +-----------+
                           | unlinked  |
                           +-----------+
                                 |  Backend creates consent + single-use OAuth state;
                                 |  client opens OS browser to Aggregator -> Bank SCA
                                 v
                          +-------------+
                          | pending_sca |----(timeout / user cancels / SCA error)---> [sync_error / unlinked]
                          +-------------+
                                 |  Bank callback -> Backend exchanges code -> stores encrypted token
                                 v
                            +--------+
              +------------>| active |<------------+
              |             +--------+             |
              |               |    |               |  User completes re-consent (SCA or UK reconfirmation)
              |               |    |               |
   (sync recovers)            |    | (<= 14 days   |
              |               |    |  before exp)  |
              |               v    v               |
         +------------+   +---------------+        |
         | sync_error |   | expiring_soon |--------+
         +------------+   +---------------+
              ^               |      |
              |   (window     |      | (bank portal revoke / 401-403)
              |    elapses)   v      v
              |          +---------+ +--------------+
              +----------| expired | | bank_revoked |
                         +---------+ +--------------+
                                 |
                    [User clicks Disconnect in Erwin]
                                 v
                         +--------------+
                         | user_revoked |  (Backend revokes at aggregator + purges tokens)
                         +--------------+
```

### 5.2 90-Day Re-Consent UX & Resilient Offline-First States

Even where EU banks honor the 180-day RTS exemption, Erwin must design UX around the **90-day worst-case re-consent cadence** (and UK 90-day reconfirmation). Bank connectivity is strictly an optional import feed — **Erwin's local ledger, budgets, savings, QR scanning, and CSV workflows must remain 100% functional regardless of bank connection state.**

| UX State | Trigger | User-Facing Behavior in Erwin | Offline-First Impact |
| :--- | :--- | :--- | :--- |
| **Loading / Syncing** | Initial account link or manual/scheduled sync in progress. | Non-blocking inline progress indicator on the Linked Accounts card with last-synced timestamp. | Zero blockage; user can add manual expenses, scan QRs, or browse budgets normally. |
| **Empty / Unsupported Country** | User selects a non-EU Balkan country (`RS, BA, ME, MK, AL`) or an unsupported bank. | Honest, plain-language explanation that regulated Open Banking APIs are unavailable for that bank/country, with direct CTAs to **Manual Entry**, **QR Receipt Scan**, and **CSV Import**. Never suggest workarounds or third-party scraping tools. | Guides user seamlessly to Erwin's full offline-first toolset. |
| **Expiring Soon (`expiring_soon`)** | Within 14 days (and again at 3 days) of the 90/180-day consent expiry. | Dismissible banner on Home / Linked Accounts explaining why renewal is legally required (PSD2/UK OB), showing the exact expiry date and a single **Renew Read-Only Access** CTA. | Historical imported transactions remain intact locally. |
| **Expired / Bank-Revoked (`expired`, `bank_revoked`)** | Consent passed expiry or was revoked in the bank's permission dashboard. | Clear status badge ("Sync paused — bank consent expired/revoked"), preserving all previously imported transactions; one-tap **Reconnect** or **Disconnect** actions. | Local data is never deleted automatically on expiry or bank-side revocation. |
| **Rate-Limited (4x/day Cap)** | PSD2 4-requests/day unattended cap or bank endpoint throttling hit (`HTTP 429`). | Display "Up to date as of `<timestamp>` — next automatic check at `<time>`" rather than a scary red error; suppress redundant retry loops via backend backoff. | Zero impact on local features. |
| **Bank Outage / Sync Error (`sync_error`)** | ASPSP maintenance window or aggregator transient `5xx`. | Calm degraded-state notice attributing the delay to the bank's Open Banking API, showing last successful sync time and a rate-limited **Retry** option. | Zero impact on local features. |

### 5.3 Cross-Platform SCA Browser Handoff (Embedded WebViews Forbidden)

**Embedded WebViews (`WebView`, `WKWebView`, `InAppWebView`) are permanently forbidden for bank authentication and SCA.** Bank login pages, passkeys, and bank-app redirects require the operating system's trusted browser context so Erwin can never intercept bank credentials, cookies, or MFA inputs.

| Platform | Approved SCA Browser Mechanism | Callback & Completion Handoff | Platform-Specific Notes |
| :--- | :--- | :--- | :--- |
| **Android** | **Chrome Custom Tabs** (system browser session). | Verified **Android App Links** (`https://<erwin-domain>/open-banking/callback`) or backend HTTPS landing page returning to app. | Supports app-to-app handoff to native bank authenticator apps installed on the device. |
| **iOS** | **`ASWebAuthenticationSession`** (ephemeral/system Safari session). | Verified **Universal Links** (`https://<erwin-domain>/open-banking/callback`) or registered callback scheme bound to single-use server `state`. | Supports native bank app Universal Link handoffs required by EU/UK banks. |
| **macOS** | **System default browser** (or `ASWebAuthenticationSession`). | Bank redirects to **Erwin Backend HTTPS callback URL** (`https://<erwin-domain>/open-banking/callback`); desktop app polls authenticated backend status endpoint (`GET /v1/open-banking/consents/{id}/status`) or receives deep-link signal. | Avoids unverified custom URI hijacking; works cleanly with sandboxed macOS builds. |
| **Windows** | **System default browser**. | Backend HTTPS callback URL + authenticated status polling (or exact loopback callback only if aligned with `docs/cloud-setup.html` desktop OAuth rules). | Per [`docs/cloud-setup.html`](../cloud-setup.html), if Firebase were chosen as the cloud provider, desktop Auth SDK support is uneven/beta; backend REST/proxy auth is mandatory. |
| **Linux** | **System default browser** (`xdg-open`). | Backend HTTPS callback URL + authenticated status polling. | Per [`docs/cloud-setup.html`](../cloud-setup.html), official FlutterFire plugins are **not broadly supported on Linux**; Linux Open Banking must rely on Erwin's backend HTTPS API/proxy (or Supabase pure-Dart auth) rather than native mobile plugins. |
| **Web** | **Top-level HTTPS navigation** (or controlled popup with `noopener` considerations; never an `<iframe>`). | Strict HTTPS redirect to allowlisted origin + server-side `state`/nonce validation. | Enforce CSP `frame-ancestors 'none'` and strict origin validation to prevent clickjacking and CSRF. |

---

## 6. Mandatory Backend Proxy Security & Privacy Architecture

### 6.1 Trust-Boundary Architecture

```text
+--------------------------------------------------+
|          Erwin Client (6 Platforms)              |
|  - Holds ONLY short-lived Erwin User JWT         |
|  - ZERO aggregator API keys / client secrets     |
|  - ZERO QWAC/QSEAL certificates                  |
|  - ZERO bank OAuth access or refresh tokens      |
+------------------------+-------------------------+
                         |
                         | HTTPS (TLS 1.3) + Erwin User JWT
                         | (Authenticated user-scoped endpoints only)
                         v
+--------------------------------------------------+
|             Erwin Backend Proxy                  |
|  - Validates Erwin User JWT & per-user AuthZ     |
|    (deny-by-default RLS / Security Rules)        |
|  - Generates cryptographic OAuth state/nonce     |
|  - Secret Vault: Aggregator keys / mTLS certs    |
|  - Encrypted Token Store (envelope encryption)   |
|  - Normalizes amounts to integer minor units     |
|  - Enforces AIS-only + PSD2/UK-OB allowlist      |
|  - Scrubs PII / IBANs from logs & telemetry      |
+------------------------+-------------------------+
                         |
                         | HTTPS (mTLS / Server API Key + OAuth Token)
                         | AIS_READ_ONLY scopes strictly enforced
                         v
+--------------------------------------------------+
|         Licensed Aggregator (AISP)               |
|  (EEA NCA and/or UK FCA authorized)              |
+------------------------+-------------------------+
                         |
                         | Regulated PSD2 / UK Open Banking API
                         v
+--------------------------------------------------+
|               User's Bank (ASPSP)                |
+--------------------------------------------------+
```

### 6.2 Secret Isolation & Per-User Authorization

- **Zero Client Secrets or Bank Tokens:** Aggregator `client_secret`, API keys, webhook signing secrets, eIDAS certificates, and bank OAuth access/refresh tokens **must never** be bundled in Flutter builds, `.env` client assets, local device storage, or Git history.
- **Encrypted Server-Side Storage:** Bank OAuth tokens and requisition/consent tokens stored in the backend must be encrypted at rest using envelope encryption (KMS-managed key encryption keys with rotation), separated from application logs.
- **Deny-by-Default Per-User Authorization:** Every consent record, sync job, and cached normalization record must be bound to the authenticated Erwin `user_id` (`auth.uid()` under PostgreSQL RLS or `request.auth.uid` under Firestore Security Rules, aligned with [`docs/cloud-setup.html`](../cloud-setup.html)). Direct client reads/writes to server-managed token tables are **denied by default** — only the backend proxy service identity accesses encrypted bank tokens.

### 6.3 OAuth Hardening & Financial Normalization

- **OAuth `state` & Callback Hardening:**
  - Generate a cryptographically random, high-entropy `state` / nonce server-side bound to `(erwin_user_id, institution_id, provider, created_at)`.
  - Enforce a short TTL (e.g., 10 minutes), **single-use consumption** (replay immediately rejected), and a strict server-side redirect URI allowlist.
  - Verify aggregator webhook signatures (HMAC / asymmetric signature) before processing async consent or transaction notifications.
- **Currency-Safe Normalization & Deterministic Deduplication:**
  - Per [`docs/product-spec.md`](../product-spec.md) §4.1, convert all bank-supplied decimal amount strings into **exact integer minor units** paired with explicit **ISO-4217 currency codes** (never IEEE-754 floating-point math).
  - Deduplicate imported transactions deterministically using `(institution_id, account_external_id, transaction_external_id)` with a secondary booked-vs-pending reconciliation rule so a pending card hold that settles into a booked transaction does not create duplicate expenses in Erwin.

### 6.4 User-Visible Consent Audit Log

Every user must be able to inspect a human-readable **Consent Audit Log** in Erwin's Settings / Linked Accounts screen backed by an append-only server audit table:

| Field | Type / Constraint | Purpose |
| :--- | :--- | :--- |
| `consent_id` | UUID (internal) + opaque provider ref | Correlates Erwin consent state with aggregator without exposing secrets. |
| `provider` | Enum (licensed AISP identifier) | Transparently discloses which regulated AISP holds bank authorization. |
| `institution_id` | String + display name | Identifies the specific bank (`ASPSP`) granted access. |
| `scope` | Constant `AIS_READ_ONLY` | Immutable proof that only read-only account information was requested. |
| `granted_at` | UTC ISO-8601 timestamp | When user completed SCA and granted consent. |
| `expires_at` | UTC ISO-8601 timestamp | Expected 90/180-day expiry used for renewal reminders. |
| `last_synced_at` | UTC ISO-8601 timestamp (nullable) | Last successful balance/transaction sync shown in UI. |
| `revoked_at` | UTC ISO-8601 timestamp (nullable) | Timestamp of user-initiated or bank-detected revocation. |
| `status` | State machine enum (§5.1) | Current authoritative lifecycle state (`active`, `expired`, `user_revoked`, `bank_revoked`, etc.). |

### 6.5 End-to-End Revocation & Deletion Flow

1. **User-Initiated Revocation in Erwin:**
   - Client calls authenticated `POST /v1/open-banking/consents/{consent_id}/revoke`.
   - Backend calls the aggregator's revoke/delete-consent endpoint to terminate bank access upstream.
   - Backend **immediately purges** stored encrypted bank OAuth/requisition tokens and cancels scheduled background sync jobs for that consent (even if the upstream bank is temporarily unreachable, local server tokens are destroyed immediately and upstream revocation is retried idempotently).
   - Backend records `revoked_at` and sets `status = user_revoked` in the audit log.
   - Erwin prompts the user with an explicit choice for **already-imported local transactions**: **Keep imported transactions in local ledger** (default for personal finance continuity) or **Delete all transactions imported from this connection**.
2. **Bank-Side Revocation (PSD3 Permission Dashboard / Bank App):**
   - On next sync, aggregator returns revoked/unauthorized status (`401`/`403` or provider revocation webhook).
   - Backend immediately purges stored encrypted tokens, transitions consent to `bank_revoked`, records `revoked_at`, and surfaces a calm status notice in Erwin without deleting local ledger entries.
3. **Full Erwin Account Deletion (aligned with `#40`):**
   - Deleting the user's Erwin cloud account must automatically revoke all active aggregator consents, purge all encrypted tokens, and delete server-side consent metadata.

### 6.6 GDPR Data Minimization & Telemetry Scrubbing

- **Minimal AIS Scopes:** Request only the minimum read-only scopes required (`accounts`, `balances`, `transactions`). Do **not** request identity/KYC documents, standing orders, direct debits, or beneficiary lists unless explicitly justified and separately consented.
- **Ephemeral Server Pass-Through:** Normalize raw bank payloads into Erwin's minimal transaction schema (date, minor-unit amount, currency, merchant/description, status, external ID) and avoid retaining raw unredacted bank JSON dumps on the server beyond short-lived sync processing.
- **PII & IBAN Log Scrubbing:** Backend structured logs, crash reports, and analytics must **never** record IBANs, full account numbers, counterparty names, transaction descriptions, OAuth codes, `state` tokens, or raw aggregator HTTP bodies. Mask account identifiers to last 4 characters only when displaying to the authenticated owner.

---

## 7. Explicit Permanent Prohibitions

The following practices are **permanently out of scope** for Erwin across all jurisdictions (EU, UK, non-EU Balkans, and globally) and may not be introduced via feature flags, plugins, or third-party connectors:

1. **No Credential Screen-Scraping:** Erwin will never ask users for their online banking username, password, PIN, or MFA codes, nor run automated headless browsers against bank web portals.
2. **No Reverse-Engineered Private Bank APIs:** Erwin will never integrate undocumented mobile-banking or web-banking private endpoints.
3. **No Unlicensed Bank Access or Non-PSD2 Scraping Connectors:** Even when using a licensed aggregator that also markets non-PSD2/non-API connectors for non-EU countries (e.g., Western Balkans), Erwin's backend proxy must strictly reject non-PSD2 / non-UK-OB connectors.
4. **No Payment Initiation (PISP) or Moving User Funds:** Erwin is strictly read-only for bank integrations. No payment initiation, fund transfers, standing order creation, or brokerage execution may be enabled on aggregator contracts or API scopes.
5. **No Client-Side Privileged Credentials or Bank Tokens:** Aggregator API keys, client secrets, QWAC/QSEAL certificates, and bank OAuth access/refresh tokens are strictly forbidden inside client builds or local client storage.

---

## 8. Owner Decision Gates, Recommendation & Primary Sources

Implementation issue [`#45`](https://github.com/K0V4C/Erwin/issues/45) remains **`blocked:cloud`**, **`blocked:dependency`**, **`blocked:research`**, and **`factory:needs-info`** until all five owner gates below are explicitly satisfied:

### Owner Decision Gates (`Gate 1`–`Gate 5`)

- **Gate 1 — Market Viability:** Owners confirm that **EU + UK-only** licensed coverage (with explicit non-EU Balkan gaps in `RS, BA, ME, MK, AL` handled via offline manual/QR/CSV workflows) delivers sufficient user value to justify recurring aggregator and backend hosting costs.
- **Gate 2 — Regulatory & Legal Sign-Off:** Owners confirm the **aggregator-umbrella AISP model** (rejecting Erwin's own AISP license), approve target jurisdictions (EEA and/or UK), publish updated Privacy Policy / GDPR controller disclosures and vendor DPA, and approve displaying the licensed aggregator's regulated entity name in Erwin's consent UX.
- **Gate 3 — Vendor Selection & Hard Budget Controls:** Owners select **one** licensed aggregator from Section 4, verify live per-connection pricing, monthly minimums, and exact bank coverage in target countries (`HR, SI, BG, RO, GR`, UK, etc.) directly with vendor sales, execute the commercial contract (AIS-only), and configure **hard application-level connection and sync-rate caps** (acknowledging the [`docs/cloud-setup.html`](../cloud-setup.html) warning that cloud billing alerts are **not** a hard spend cap).
- **Gate 4 — Cloud & Backend Proxy Prerequisites:** Merge prerequisite issues [`#14`](https://github.com/K0V4C/Erwin/issues/14), [`#40`](https://github.com/K0V4C/Erwin/issues/40) (Cloud Auth), and [`#22`](https://github.com/K0V4C/Erwin/issues/22) (Expenses), and complete the **Non-Secret Readiness Handoff** in [`docs/cloud-setup.html`](../cloud-setup.html) confirming:
  - Backend proxy runtime (server-side Edge Functions / Cloud Functions / API service) and secret vault;
  - Encrypted server-side token store with KMS key rotation;
  - Deny-by-default RLS / Firestore Security Rules verified via two-user isolation tests;
  - Production HTTPS callback and per-platform redirect URLs across supported targets (noting desktop/Linux SDK caveats).
- **Gate 5 — Security Sign-Off & Issue Unblocking:** Owners confirm AIS-only scope lock (PISP contractually and technically disabled), approve the consent audit log and end-to-end revocation/deletion contract (§6.4–§6.5), assign an operational key-rotation owner, and explicitly remove `factory:needs-info`, `blocked:cloud`, `blocked:dependency`, and `blocked:research` from [`#45`](https://github.com/K0V4C/Erwin/issues/45).

### Honest Feasibility Recommendation

**Defer [`#45`](https://github.com/K0V4C/Erwin/issues/45) until after Phase 5 (offline-first core) and [`#40`](https://github.com/K0V4C/Erwin/issues/40) (Cloud Auth) are complete.** For Erwin's initial Balkan and offline-first audience, manual entry ([`#22`](https://github.com/K0V4C/Erwin/issues/22)), Serbian & Balkan QR receipt/payment scanning ([`#28`](https://github.com/K0V4C/Erwin/issues/28), [`#29`](https://github.com/K0V4C/Erwin/issues/29)), and bank CSV import ([`#37`](https://github.com/K0V4C/Erwin/issues/37)) deliver universal coverage across **both** EU and non-EU Balkan countries at zero recurring aggregator cost and zero regulatory burden. When EU/UK user adoption justifies a recurring vendor contract, **GoCardless Bank Account Data** (subject to live Gate 3 pricing/self-serve verification) or **Salt Edge** (strictly locked to regulated PSD2/UK-OB AIS connectors) should be benchmarked first for EU Balkan bank depth, with **Tink** or **Yapily** evaluated if Western EU / UK depth dominates.

### Primary Sources (Verified `2026-12-12`)

- **Regulatory & Standards:**
  - EU PSD2 — Directive (EU) 2015/2366 (EUR-Lex): <https://eur-lex.europa.eu/eli/dir/2015/2366/oj/eng>
  - EBA RTS on SCA & CSC — Commission Delegated Regulation (EU) 2018/389 (EUR-Lex): <https://eur-lex.europa.eu/eli/reg_del/2018/389/oj/eng>
  - EU RTS 180-Day SCA Exemption Amendment — Commission Delegated Regulation (EU) 2022/2360 (EUR-Lex): <https://eur-lex.europa.eu/eli/reg_del/2022/2360/oj/eng>
  - UK Open Banking / FCA PS21/19 — 90-Day Reconfirmation Rule (Open Banking Ltd): <https://www.openbanking.org.uk/news/fca-publishes-changes-to-90-day-reauthentication-rules/>
  - World Bank — Western Balkans SEPA Accession Overview (`2026-03-25`, illustrating SEPA transfer scope vs. EU PSD2): <https://www.worldbank.org/en/news/feature/2026/03/25/cheaper-and-faster-payments-sepa-opens-new-horizons-for-the-western-balkans>
- **Licensed Aggregator Official Documentation:**
  - GoCardless Bank Account Data Overview & Rate Limits: <https://docs.gocardless.com/docs/bank-account-data>
  - Tink (Visa) Open Banking Overview & Consent Management Docs: <https://www.visa.com/en-us/products/tink> and <https://docs.tink.com/resources/transactions/managing-consents>
  - Salt Edge API Documentation & PSD2 Overview: <https://docs.saltedge.com/general/v5/> and <https://www.saltedge.com/products/psd2_compliance>
  - Yapily Official Developer Documentation: <https://docs.yapily.com/>
  - Plaid European Coverage Documentation: <https://plaid.com/docs/institutions/europe/>
- **Erwin Internal Specifications:**
  - Product Specification: [`docs/product-spec.md`](../product-spec.md)
  - Phased Roadmap Index: [`docs/roadmap.md`](../roadmap.md)
  - Provider-Neutral Cloud Setup Guide: [`docs/cloud-setup.html`](../cloud-setup.html)
