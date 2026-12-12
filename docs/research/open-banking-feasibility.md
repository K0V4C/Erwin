# Open Banking / PSD2 Consented Read-Only Feasibility Study

- **Status:** Research Complete — Implementation Cloud-Blocked ([`#45`](https://github.com/K0V4C/Erwin/issues/45))
- **Tracking Issues:** Research [`#14`](https://github.com/K0V4C/Erwin/issues/14) -> Cloud-Blocked Implementation [`#45`](https://github.com/K0V4C/Erwin/issues/45)
- **Verification Date:** `2026-12-12`
- **Advisory Notice:** This document is a non-binding technical, regulatory, and security feasibility assessment. It does **not** select a vendor, provision cloud infrastructure, authorize AISP licensing, or commit Erwin to implementing bank connectivity. All vendor, legal, and budget decisions are deferred to explicit owner sign-off in Section 8.

## 1. Executive Summary

- **Licensed read-only Open Banking is feasible for EU and UK accounts, while non-EU Western Balkan states have no confirmed eligible production connectors among the five evaluated aggregators.** Under EU PSD2 and UK Open Banking, licensed Account Information Service Providers (AISPs) can legally fetch consented read-only balances and transactions from regulated banks (`ASPSPs`). However, **Serbia, Bosnia & Herzegovina, Montenegro, North Macedonia, and Albania** sit outside EU PSD2 passporting, and none of the five evaluated aggregators publish confirmed eligible read-only regulated production connectors there.
- **Do not pursue Erwin's own AISP registration — and verify whether an aggregator flow still requires registered-agent status.** Direct AISP registration requires National Competent Authority (NCA) / FCA registration, Professional Indemnity Insurance (PII) or a comparable guarantee, security controls, and ongoing reporting. Conversely, partnering with a licensed aggregator does **not** automatically exempt a personal finance management (PFM) app from registered-agent requirements (notably in the UK); legal counsel must verify Erwin's exact regulatory role (TSP vs. registered agent vs. independent AISP) at Gate 2.
- **Mandatory backend proxy architecture with zero client secrets.** Client binaries (`android`, `ios`, `macos`, `linux`, `windows`, `web`) must never contain aggregator API secrets, QWAC/QSEAL certificates, or bank OAuth tokens. All provider callbacks, token exchanges/confirmations, refresh calls, and revocations must run behind an authenticated Erwin backend proxy with deny-by-default per-user authorization aligned with [`docs/cloud-setup.html`](../cloud-setup.html).
- **Design consent UX for the conservative 90-day planning baseline.** Although EU RTS Article 10a mandates a 180-day SCA exemption interval for eligible AISP access (balances and ≤90 days of transactions) and UK SCA-RTS uses 90-day TPP reconfirmation, UK rules require pausing access if 90-day reconfirmation is missed and aggregators/products vary; Erwin therefore designs UX reminders around **90 days** while separating **consent validity** from **sync health**.
- **Permanent hard prohibitions apply across all jurisdictions.** Credential screen-scraping, reverse-engineered private bank APIs, non-PSD2/unlicensed scraping connectors, Payment Initiation (PISP), and client-side privileged credentials are permanently out of scope.
- **Recommendation:** Keep [`#45`](https://github.com/K0V4C/Erwin/issues/45) deferred until Erwin's offline-first core (manual transactions [`#22`](https://github.com/K0V4C/Erwin/issues/22), QR capture [`#28`](https://github.com/K0V4C/Erwin/issues/28)/[`#29`](https://github.com/K0V4C/Erwin/issues/29), CSV import [`#37`](https://github.com/K0V4C/Erwin/issues/37)) and cloud auth foundation ([`#40`](https://github.com/K0V4C/Erwin/issues/40)) are shipped, and only proceed if EU/UK user demand justifies recurring aggregator, legal/agency, and backend proxy costs.

---

## 2. Regulatory & Licensing Framework

### 2.1 EU PSD2, EBA RTS on SCA & CSC, and PSD3 / PSR Legislative Status

- **EU PSD2 (Directive (EU) 2015/2366 — currently enacted and applicable law):** Establishes regulated **Account Information Service Providers (AISPs)** and requires EU/EEA Account Servicing Payment Service Providers (`ASPSPs`, i.e., banks) to expose dedicated or fallback interfaces for consented read-only account access (AIS) without requiring commercial contracts with each bank.
- **EBA RTS on SCA & CSC (Commission Delegated Regulation (EU) 2018/389, as amended by Commission Delegated Regulation (EU) 2022/2360 — currently enacted and applicable law):**
  - **Mandatory Article 10a AISP SCA exemption (180-day interval):** Amended **Article 10a** makes the limited AISP SCA exemption **mandatory** for ASPSPs (rather than optional) when a Payment Service User (PSU) accesses balances and/or transactions executed in the **last 90 days** through an AISP, **except** when: (1) it is the PSU's **first access** through that AISP, (2) **more than 180 days** have elapsed since the last time SCA was applied for that AISP, or (3) the ASPSP has **objectively justified and duly evidenced reasons relating to unauthorized or fraudulent access** to apply SCA earlier.
  - **180-day SCA interval vs. consent lifetime & UX planning baseline:** The 180-day period in Article 10a is an **SCA exemption renewal interval**, **not** a statutory consent lifetime and **not** a discretionary shorter bank SCA policy. However, because product-level aggregator defaults (e.g., GoCardless's documented 90-day default continuous access window) and UK 90-day reconfirmation rules still apply in practice, Erwin retains **90 days** as its conservative **UX planning assumption** while tracking each connection's actual provider-reported renewal/reconfirmation deadline (`renewal_due_at`).
  - **Transaction history older than 90 days:** Accessing transaction history **older than 90 days** falls **outside the Article 10a exemption** at any point in the lifecycle — not merely at initial consent. Any request for >90-day history may trigger fresh bank-side SCA.
  - **Unattended background refresh cap (Article 36(5)(b)) vs. API endpoint rate limits:** **Article 36(5)(b)** limits AISPs to a default of **4 unattended accesses per 24-hour period** when the PSU is not actively requesting data, **unless a higher frequency is agreed between the AISP and the ASPSP with the PSU's consent**. This regulatory unattended-access cap is distinct from **provider/ASPSP API endpoint rate limits** (HTTP `429` throttling or per-endpoint daily quotas enforced by an aggregator or bank).
- **EU PSD3 & Payment Services Regulation (PSR) Legislative Status (as of `2026-12-12` — Proposed / Provisional, Not Yet Applicable Law):**
  - Following the European Commission's 28 June 2023 proposals, the European Parliament and Council reached a **provisional agreement on 27 November 2025**; the Council published its first-reading position on **29 October 2026** and the EP ECON committee adopted its draft second-reading recommendation on **20 November 2026**, with the European Parliament plenary vote scheduled for **December 2026** (per the European Parliament Legislative Train Schedule and EPRS briefing `EPRS_ATA(2026)799344`).
  - **Distinction from current law:** PSD3/PSR provisions — including proposed **mandatory ASPSP permission dashboards** (allowing users to view and revoke third-party permissions directly inside their bank) and harmonized PSR conduct-of-business rules — are **provisional / pending final adoption, Official Journal publication, and future transposition/application dates**, not yet applicable law. Erwin's architecture nevertheless designs defensively for bank-side revocation today because many EU and UK banks already offer permission revocation in their banking apps.

### 2.2 UK Open Banking (Post-Brexit Perimeter)

- **Separate Regulatory Regime:** Post-Brexit, EU/EEA AISP authorizations do **not** passport into the United Kingdom, and UK Financial Conduct Authority (FCA) authorizations do **not** passport into the EEA. Supporting both EU and UK accounts requires regulated coverage under **both** an EEA NCA and the UK **FCA** under the **Payment Services Regulations 2017 (PSRs 2017)**, aligned with **Open Banking Ltd (OBL)** technical standards.
- **UK 90-Day TPP Reconfirmation Rule (FCA PS21/19 — UK SCA-RTS Articles 10A & 36(6)):**
  - Under FCA Policy Statement **PS21/19**, **UK SCA-RTS Article 10A** permits ASPSPs (optionally) to exempt AISP access from 90-day bank-side SCA, while **Article 36(6)** requires the TPP/AISP to obtain **explicit reconfirmation of customer consent at least every 90 days**.
  - **Mandatory pause on missed reconfirmation:** If a UK user does not reconfirm consent within 90 days, the AISP **must pause access** until the user reconfirms (or re-authenticates).
  - **TPP reconfirmation vs. fresh bank-side SCA:** Routine 90-day reconfirmation happens inside the AISP/Erwin UX without redirecting to the bank **only when** the ASPSP has adopted Article 10A and the request stays within the exemption. Fresh **bank-side SCA** is still required on initial link, if the ASPSP has not adopted Article 10A, if transaction history older than 90 days is requested, or if the ASPSP applies SCA on fraud/unauthorized-access grounds.

### 2.3 Regulatory Role Comparison: Aggregator Flow vs. Own AISP Registration

Under **PSD2 Articles 7 and 33** (and the equivalent **UK PSRs 2017** registered-AISP regime), **AIS-only providers** follow a registration regime that is lighter than full payment institution authorization: **there is no statutory initial regulatory capital minimum for AIS-only providers** (unlike other payment services under PSD2 Article 7, which carry €20,000–€125,000 initial capital minimums). However, an AIS-only entity must still hold **Professional Indemnity Insurance (PII) or a comparable guarantee** calculated under EBA guidelines, maintain compliant security/incident-reporting controls, and register with each relevant NCA (and separately with the FCA for the UK).

> **Critical Legal Warning — Do Not Assume Automatic Umbrella Coverage:** Partnering technically with a licensed aggregator does **not** automatically exempt Erwin from regulatory registration. Displaying consolidated account/transaction data back to end users in a personal finance management (PFM) app can legally require **registered-agent status** under the principal AISP (for example, UK FCA agent registration is explicitly required by Yapily Connect Ltd and Salt Edge Ltd for UK PFM apps showing consolidated transaction data back to UK PSUs) or independent AISP registration, depending on jurisdiction and exact UX flow. Gate 2 requires formal legal verification before any build starts.

| Dimension | Licensed Aggregator Partnership (TSP or Registered Agent — Verify at Gate 2) | Erwin's Own Independent AISP Registration |
| :--- | :--- | :--- |
| **Regulatory Role & Authorization** | Aggregator is the regulated AISP (EEA NCA and/or UK FCA). Depending on jurisdiction and UX flow, Erwin operates as a **Technical Service Provider (TSP)** or as a **registered agent** of the principal AISP (e.g., listed on the FCA register as the principal's agent for UK PFM display). | Erwin incorporates regulated legal entity(ies) in the EEA (and separately in the UK for UK coverage) and applies directly for AISP registration under **PSD2 Art. 33** / **UK PSRs 2017**. |
| **Approval & Onboarding Timeline** | Commercial onboarding, KYB/due diligence, and (where required) FCA/NCA agent registration; exact duration is **jurisdiction- and regulator-dependent** and must be scoped at Gate 2. | Direct NCA/FCA AISP registration; exact duration is **jurisdiction- and regulator-dependent** and must be scoped with counsel at Gate 2. |
| **Capital & PII Insurance** | Principal AISP maintains regulatory PII; Erwin may still face contractual insurance, compliance, and agency-oversight obligations. | **No AIS-only initial regulatory capital minimum** (PSD2 Art. 33 / UK PSRs 2017, unlike other Art. 7 payment services), **but mandatory PII insurance or comparable guarantee** plus legal/audit fees. |
| **Certificates & NCA Audits** | Principal AISP manages eIDAS QWAC/QSEAL certificates, OBIE directory certs, and statutory incident reporting (agents remain subject to principal oversight). | Erwin must procure/rotate eIDAS QWAC/QSEAL certificates, maintain security audit trails, and file periodic NCA/FCA regulatory returns. |
| **Bank Connector Maintenance** | Aggregator absorbs ASPSP API breaking changes, per-bank quirks, and outage monitoring. | Erwin must integrate and maintain fragmented Berlin Group / STET / PolishAPI / UK OB bank adapters directly. |
| **GDPR Roles & Agreements (Per Data Flow)** | **Determined per data flow:** The licensed AISP typically acts as an **independent data controller** for regulated ASPSP retrieval and statutory compliance; Erwin acts as an **independent data controller** for personal-finance data stored and processed in Erwin; the aggregator acts as a **data processor** only for strictly instructed non-regulated infrastructure/enrichment services (if any). Execute the **appropriate agreement per role** (controller-to-controller data sharing terms/notices vs. GDPR **Article 28 DPA** only where a processor relationship exists). | Erwin is sole regulated AISP and sole GDPR data controller across all data flows, with full statutory liability. |
| **User-Facing AISP Attribution** | **Mandatory:** Consent screens and bank redirects display the **licensed aggregator's regulated entity name** (and agent disclosure where applicable) alongside Erwin's app name. | Erwin's own regulated entity name appears directly on bank consent screens. |
| **Fit for Erwin** | **Potentially viable** only after Gate 2 confirms lawful TSP/agent structure and EU/UK demand justifies recurring vendor and compliance costs. | **Not viable** — disproportionate regulatory, PII, legal, and connector-maintenance overhead for an offline-first personal-finance app. |

---

## 3. Regional Coverage Reality (EU vs. Non-EU Balkans)

Erwin's core roadmap explicitly serves English and Balkan users. Open Banking feasibility splits sharply along the **EU/EEA legal boundary**.

> **Critical Distinction — SEPA Accession Is Not PSD2 Passporting:** Albania, Montenegro, North Macedonia, and Serbia entered the Single Euro Payments Area (SEPA) geographical scope between late 2024 and 2025 (with operational SEPA credit transfers launching in 2025–2026), and Bosnia & Herzegovina has applied. **SEPA membership enables cross-border euro credit transfers; it does NOT grant EU PSD2 AISP passporting or require domestic banks to expose EU-standardized AIS APIs to EEA-licensed aggregators.**

| Country | Code | EU / PSD2 Status | Regulated Read-Only Coverage Among the 5 Evaluated Aggregators | Practical Reality & Erwin Fallback |
| :--- | :--- | :--- | :--- | :--- |
| **Croatia** | `HR` | EU Member (PSD2 applies) | **PSD2-eligible EEA market**; exact retail bank institution list, history depth, and uptime per vendor are **Unverified** from static public docs (exposed dynamically via vendor APIs / Coverage Explorers) and must be verified at Gate 3. | Mandatory PSD2 APIs exist at ASPSPs, but per-bank quirks (short token TTLs, inconsistent merchant fields, bank API downtime) require defensive sync UX. |
| **Slovenia** | `SI` | EU Member (PSD2 applies) | **PSD2-eligible EEA market**; exact retail bank institution coverage per vendor is **Unverified** — verify dynamically at Gate 3. | Same PSD2 mandate as `HR`; verify bank-by-bank history depth and pending-transaction behavior during Gate 3 sandbox testing. |
| **Bulgaria** | `BG` | EU Member (PSD2 applies) | **PSD2-eligible EEA market**; exact retail bank institution coverage per vendor is **Unverified** — verify dynamically at Gate 3. | PSD2-mandated APIs; real-world API uptime and pending-transaction formatting vary by bank. |
| **Romania** | `RO` | EU Member (PSD2 applies) | **PSD2-eligible EEA market**; exact retail bank institution coverage per vendor is **Unverified** — verify dynamically at Gate 3. | PSD2-mandated APIs; verify RON/EUR multi-currency account representation during Gate 3. |
| **Greece** | `GR` | EU Member (PSD2 applies) | **PSD2-eligible EEA market**; exact retail bank institution coverage per vendor is **Unverified** — verify dynamically at Gate 3. | PSD2-mandated APIs; verify per-bank consent behavior and transaction metadata quality during Gate 3. |
| **Serbia** | `RS` | **Non-EU** (EU PSD2 inapplicable) | **No confirmed eligible read-only regulated production connectors** among the 5 evaluated aggregators. *(Does not imply domestic licensed AIS under Serbian law is legally impossible — only that none of the 5 evaluated EU/UK aggregators confirm regulated production connectors here.)* | **Offline-first fallback is primary:** manual entry ([`#22`](https://github.com/K0V4C/Erwin/issues/22)), Serbian IPS & eFiskalizacija QR scanning ([`#28`](https://github.com/K0V4C/Erwin/issues/28)), and bank CSV import ([`#37`](https://github.com/K0V4C/Erwin/issues/37)). |
| **Bosnia & Herzegovina** | `BA` | **Non-EU** (EU PSD2 inapplicable) | **No confirmed eligible read-only regulated production connectors** among the 5 evaluated aggregators. | **Offline-first fallback is primary:** manual entry ([`#22`](https://github.com/K0V4C/Erwin/issues/22)), Balkan QR formats ([`#29`](https://github.com/K0V4C/Erwin/issues/29)), and CSV import ([`#37`](https://github.com/K0V4C/Erwin/issues/37)). |
| **Montenegro** | `ME` | **Non-EU** (EU PSD2 inapplicable) | **No confirmed eligible read-only regulated production connectors** among the 5 evaluated aggregators despite SEPA transfer admission. | **Offline-first fallback is primary:** manual entry ([`#22`](https://github.com/K0V4C/Erwin/issues/22)), Balkan QR formats ([`#29`](https://github.com/K0V4C/Erwin/issues/29)), and CSV import ([`#37`](https://github.com/K0V4C/Erwin/issues/37)). |
| **North Macedonia** | `MK` | **Non-EU** (EU PSD2 inapplicable) | **No confirmed eligible read-only regulated production connectors** among the 5 evaluated aggregators despite SEPA transfer admission. | **Offline-first fallback is primary:** manual entry ([`#22`](https://github.com/K0V4C/Erwin/issues/22)), Balkan QR formats ([`#29`](https://github.com/K0V4C/Erwin/issues/29)), and CSV import ([`#37`](https://github.com/K0V4C/Erwin/issues/37)). |
| **Albania** | `AL` | **Non-EU** (EU PSD2 inapplicable) | **No confirmed eligible read-only regulated production connectors** among the 5 evaluated aggregators despite SEPA transfer admission. | **Offline-first fallback is primary:** manual entry ([`#22`](https://github.com/K0V4C/Erwin/issues/22)), Balkan QR formats ([`#29`](https://github.com/K0V4C/Erwin/issues/29)), and CSV import ([`#37`](https://github.com/K0V4C/Erwin/issues/37)). |
| **United Kingdom** | `UK` | **Non-EU, UK OB applies** | **UK OB-eligible market** via FCA-authorized AISPs; exact institution list per vendor must be verified at Gate 3. | Requires UK FCA AISP authorization (and potentially UK FCA agent registration for PFM display — verify at Gate 2). |

### Scraping-Connector Trap Warning

Some global aggregators advertise "50+ countries" including non-EU Balkan banks by mixing **regulated EU PSD2/UK OB API connectors** with **non-PSD2 credential-scraping or screen-automation connectors**. Enabling non-PSD2 connectors violates Erwin's security and legal policy (Section 7). If Erwin ever integrates an aggregator, the backend proxy **must enforce an explicit allowlist restricting connections strictly to regulated PSD2 / UK Open Banking API connectors** and reject non-API/scraping connectors at the API layer.

---

## 4. Licensed Read-Only Aggregator Comparison Matrix

All facts below were checked against official public vendor documentation and legal disclosures as of **`2026-12-12`**. Per Erwin's engineering honesty standard ([`docs/product-spec.md`](../product-spec.md) §1), any coverage depth, onboarding requirement, pricing structure, or rate-limit/quota detail not explicitly confirmed in public primary documentation is marked **`Unverified`** or **`Sales-gated`** rather than asserted.

| Provider | Verified Regulated AISP Entity & Customer-Facing Flow Notes | EU Balkan Coverage (`HR, SI, BG, RO, GR`) | Non-EU Balkan Regulated Coverage (`RS, BA, ME, MK, AL`) | Commercial Tiers & Pricing | Sandbox & Production Onboarding | Consent Window & Rate Limits | Read-Only (AIS) Guarantee |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **GoCardless Bank Account Data** *(formerly Nordigen)* | **Verified (official docs):** **EU:** `GoCardless SAS` (EEA authorized AISP). **UK:** `GoCardless Ltd.` (UK FCA authorized AISP). Whether customer-facing PFM display requires UK FCA agency registration is **Unverified** in public overview docs — verify at Gate 2. | **EEA PSD2 scope confirmed** in official overview (`all EEA countries subject to PSD2`); exact live bank counts/depth in `HR, SI, BG, RO, GR` are **Unverified** (retrieved dynamically via API) — verify at Gate 3. | **No confirmed eligible regulated connectors** (EEA/UK PSD2 scope only). | **Sales-gated** — quote/eligibility required; verify commercial packaging and any self-serve tier directly at Gate 3. | Portal access and API secrets required per official docs; sandbox/production onboarding criteria and approval terms are **Sales-gated / Unverified** — verify at Gate 3. | **Verified (official docs):** Up to **90 days** continuous access and up to **24 months** transaction history (subject to bank); EU RTS Art. 36(5)(b) 4x/day unattended cap applies, while vendor/bank-specific API endpoint quotas are **Unverified** in overview docs — verify at Gate 3. | **Verified (official docs):** Bank Account Data API is an **AIS-only** read-only product (accounts, balances, transactions); GoCardless payment products are separate APIs/contracts. |
| **Tink** *(a Visa solution)* | **Verified (official Legal FAQ):** **EU:** `Tink AB` (Swedish FSA / Finansinspektionen, `SFSA ID: 44059`, AIS/PIS in EEA) and `Tink Germany GmbH` (`BaFin-ID: 10152149`, AIS/PIS in EEA). **UK:** `Tink Financial Services Limited` (FCA `FRN: 988456`, AIS/PIS in UK). Customer-facing PFM umbrella vs. agent rules are **Sales-gated / Unverified** — verify at Gate 2. | **Unverified** — exact retail bank support in `HR, SI, BG, RO, GR` is not publicly itemized per country in the cited docs; verify against Tink's live market list at Gate 3. | **No confirmed eligible regulated connectors** (EEA + UK Open Banking scope). | **Sales-gated** — pricing structure, per-product rates, and monthly minimums are not publicly listed; verify at Gate 3. | Console developer access exists; production KYB, compliance requirements, and onboarding terms are **Sales-gated / Unverified** — verify at Gate 3. | Follows EU RTS Art. 10a (180-day SCA interval) / Art. 36(5)(b) (4x/day unattended default) and UK 90-day reconfirmation; Tink-specific API endpoint rate limits are **Unverified** — verify at Gate 3. | **Scope-enforced:** Tink offers both AIS and PIS; Erwin must contract and configure **AIS-only scopes** and disable PIS at contract and OAuth app level. |
| **Salt Edge** | **Verified (official UK legal terms):** **UK:** `Salt Edge Limited` (FCA registered AISP under PSRs 2017, `FRN: 822499`; UK delegated AIS terms explicitly state the partner app must be **registered with the FCA as Salt Edge's agent**). **EU:** Public Partner Terms reference partner EEA-regulated AISPs (Czech National Bank–regulated entities); Salt Edge's current direct vs. partner EEA AISP structure is **Unverified** — verify register entries at Gate 2. | **Unverified** — exact regulated PSD2-only bank coverage in `HR, SI, BG, RO, GR` must be verified against Salt Edge's live PSD2 provider list at Gate 3 (excluding non-PSD2 connectors). | **No confirmed eligible regulated PSD2 connectors.** *(Warning: Salt Edge's broader catalog includes non-PSD2/non-API connectors in non-EU countries; those are **permanently prohibited** for Erwin.)* | **Sales-gated** — commercial plans and usage fees are not publicly confirmed; verify at Gate 3. | Developer sandbox and production KYB/agency onboarding terms are **Sales-gated / Unverified** — verify at Gate 3. | Subject to EU RTS Art. 10a / Art. 36(5)(b) and UK 90-day reconfirmation on regulated connectors; Salt Edge-specific endpoint quotas are **Unverified** — verify at Gate 3. | **Scope-enforced:** Supports AIS, PIS, and non-PSD2 connectors; Erwin must contract AIS-only and enforce a strict PSD2/UK-OB API-only allowlist. |
| **Yapily** | **Verified (official Yapily Connect docs):** **UK:** `Yapily Connect Ltd` (FCA-authorized AISP/PISP — docs explicitly state that sharing consolidated account/transaction data back to UK PSUs in a PFM app **requires FCA registration as an agent of Yapily Connect Ltd**). **EU:** `Yapily Connect UAB` (EEA AISP/PISP — docs state EEA customers can display account info to EEA PSUs without becoming agents of Yapily Connect UAB; verify register entry and current terms at Gate 2). | **Unverified** — exact retail bank depth in `HR, SI, BG, RO, GR` is not publicly confirmed in cited docs; verify against Yapily's live institution list at Gate 3. | **No confirmed eligible regulated connectors** (EEA + UK Open Banking scope). | **Sales-gated** — custom commercial pricing; verify at Gate 3. | Developer dashboard and production onboarding/agency approval terms are **Sales-gated / Unverified** — verify at Gate 3. | **Verified (official docs):** Up to **90 days** in UK (with 90-day TPP reconfirmation) and up to **180 days** in EEA; EU RTS Art. 36(5)(b) applies; Yapily-specific API endpoint quotas are **Unverified** — verify at Gate 3. | **Scope-enforced:** Exposes separate AIS Data and PIS Payment APIs; Erwin must provision AIS-only credentials and disable PIS. |
| **Plaid** *(Europe / UK)* | **Verified (official UK/EU legal footer):** **UK:** `Plaid Financial Limited` (FCA authorized, `FRN: 804718`, AIS/PIS). **EU:** `Plaid B.V.` (De Nederlandsche Bank / DNB authorized, `R179714`, AIS/PIS under PSD2). Customer-facing PFM umbrella vs. UK agency rules are **Unverified** in cited pages — verify at Gate 2. | **Unverified** — Plaid docs cite ~2,000 European institutions via its interactive Coverage Explorer, but per-country AIS product availability in `HR, SI, BG, RO, GR` is **Unverified** in static docs; verify at Gate 3. | **No confirmed eligible regulated connectors** for retail Open Banking. | **Sales-gated** — European commercial tiers and per-connection/API pricing require sales approval; verify at Gate 3. | Sandbox and production application/security review criteria are **Sales-gated / Unverified** — verify at Gate 3. | Subject to EU RTS Art. 10a / Art. 36(5)(b) and UK 90-day reconfirmation; Plaid-specific endpoint quotas are **Unverified** — verify at Gate 3. | **Scope-enforced:** Offers AIS (Transactions/Balance) separate from Payment Initiation; Erwin must request only read-only AIS products. |

> **Note on Additional EU-Focused Alternatives:** If owners evaluate EU-only specialists at Decision Gate 3, **Enable Banking** and **TrueLayer** are notable licensed AISPs to benchmark against the five primary candidates above, subject to the same register verification, sales-gated pricing review, and non-EU Balkan coverage constraints.

### Key Vendor Tradeoffs for Erwin

1. **GoCardless Bank Account Data** is the only candidate whose target product is **architecturally AIS-only** and explicitly confirms EEA-wide PSD2 scope in public overview docs, but owners must verify current commercial pricing, live EU Balkan bank depth, and UK agency requirements at Gates 2–3.
2. **Yapily** and **Salt Edge** explicitly document the **UK FCA agency requirement** for PFM apps displaying consolidated account data to UK users — a critical legal guardrail Erwin must verify across *all* candidates if UK support is in scope. Salt Edge additionally requires strict technical and contractual guardrails so non-PSD2/scraping connectors are never enabled.
3. **Tink** and **Plaid** publish clear EU/UK regulated entity credentials (`SFSA`/`BaFin`/`DNB`/`FCA`), but EU Balkan (`HR, SI, BG, RO, GR`) institution depth, PFM agency rules, and commercial minimums are `Sales-gated / Unverified` and must be validated directly at Gates 2–3.

---

## 5. Consent Lifecycle, 90-Day SCA UX & Cross-Platform Handoff

### 5.1 Separated Consent Validity & Sync Health State Machines

Erwin models **Consent Validity** and **Sync Health** as **two strictly separate state machines** per linked connection. A transient sync failure (`sync_error`) or offline device (`stale_offline`) never invalidates an active consent, and **a sync retry can NEVER restore an `expired`, `bank_revoked`, or `user_revoked` consent back to `active`**.

#### A. Consent Validity State Machine (Authoritative Backend State)

```text
  +----------+  user initiates link      +-------------+
  | unlinked |-------------------------->| pending_sca |<--------------------------+
  +----------+                           +-------------+                           |
       ^                                    |       |                              |
       |  cancel / timeout / pre-grant err  |       | backend callback validates   |
       +------------------------------------+       | state + provider confirms    |
                                                    v                              |
                                               +--------+                          |
                     +------------------------>| active |                          |
                     |                         +--------+                          |
                     |                           |    |                            |
                     |  UK 90-day TPP reconfirm  |    | <= 14 days before          |
                     |  (Art. 10A, no bank SCA)  |    | renewal_due_at             |
                     |                           |    v                            |
                     |                   +---------------+                         |
                     +-------------------| expiring_soon |                         |
                                         +---------------+                         |
                                           |           |                           |
         From active OR expiring_soon:     |           |                           |
         - deadline elapses -------------->+           |                           |
         - confirmed bank revocation ----------------->+                           |
         - user initiates bank SCA (from expiring_soon)--------------------------->+
                                           v           v                           |
                                     +---------+ +--------------+                  |
                                     | expired | | bank_revoked |                  |
                                     +---------+ +--------------+                  |
                                       |     |     |          |                    |
         Reconnect (fresh bank SCA) ---+-----+-----+----------+--------------------+
                                             |     |
         Disconnect (from ANY linked state:  |     |
         active, expiring_soon, expired,     v     v
         or bank_revoked)             +--------------+
                                      | user_revoked |  [TERMINAL for consent_id]
                                      +--------------+  (Re-link starts at unlinked)
```

#### Authoritative Consent Validity Transition Table

| From State | Allowed Next States | Trigger / Guard |
| :--- | :--- | :--- |
| `unlinked` | `pending_sca` | User starts bank link; backend creates consent record + single-use cryptographic `state`. |
| `pending_sca` | `active` | Backend-only HTTPS callback validates `state` and completes provider-specific exchange/confirmation. |
| `pending_sca` | `unlinked` | User cancels, `state` expires, or bank/provider returns a pre-grant SCA error. |
| `active` | `expiring_soon` | Current time enters the <= 14-day warning window before `renewal_due_at`. |
| `active` | `expired` | `renewal_due_at` elapses (including while device was offline or warning was missed); UK missed 90-day reconfirmation **must pause access**. |
| `active` | `bank_revoked` | Provider confirms revocation via signed revocation webhook or provider-specific revocation error code (never bare HTTP `401`/`403` alone). |
| `active` | `user_revoked` | User clicks **Disconnect** in Erwin. |
| `expiring_soon` | `active` | UK 90-day TPP reconfirmation succeeds in-app without bank SCA (only where ASPSP honors UK SCA-RTS Art. 10A). |
| `expiring_soon` | `pending_sca` | User initiates bank SCA renewal (EU Art. 10a >180-day renewal, >90-day history request, or UK bank without Art. 10A). |
| `expiring_soon` | `expired` | `renewal_due_at` elapses without renewal/reconfirmation. |
| `expiring_soon` | `bank_revoked` | Confirmed provider revocation signal/webhook. |
| `expiring_soon` | `user_revoked` | User clicks **Disconnect** in Erwin. |
| `expired` | `pending_sca` | User clicks **Reconnect** (fresh bank SCA or provider renewal flow). **Sync retry is forbidden.** |
| `expired` | `user_revoked` | User clicks **Disconnect** in Erwin. |
| `bank_revoked` | `pending_sca` | User clicks **Reconnect** (fresh bank SCA). **Sync retry is forbidden.** |
| `bank_revoked` | `user_revoked` | User clicks **Disconnect** in Erwin. |
| `user_revoked` | *(none — terminal)* | Terminal state for this `consent_id`. Re-linking the same bank creates a brand-new consent record starting from `unlinked` -> `pending_sca`. |

#### B. Sync Health State Machine (Orthogonal — Runs Only While Consent Is `active` or `expiring_soon`)

```text
                  +------+   sync triggered    +---------+
                  | idle |-------------------->| syncing |
                  +------+                     +---------+
                     ^                         /    |    \
                     |          +-------------+     |     +-------------+
                     |          v                   v                   v
                     |      +------+        +--------------+      +------------+
                     |      |  ok  |        | empty_import |      | sync_error |
                     |      +------+        +--------------+      +------------+
                     |          |                   |                   |
                     +----------+-------------------+-------------------+
                                  (next sync cycle / rate-limited retry)

  Offline / no network at any time ---> [stale_offline] (renders cached local ledger + last_synced_at)
```

- **Hard invariant:** Sync execution is gated on `consent_status IN ('active', 'expiring_soon')`. Whenever Consent Validity transitions to `expired`, `bank_revoked`, or `user_revoked`, scheduled syncs stop immediately and any in-flight sync response is discarded.

### 5.2 90-Day Re-Consent UX & Resilient Offline-First States

Even where EU banks honor the mandatory 180-day Article 10a SCA interval, Erwin designs UX around the conservative **90-day planning baseline** (matching UK 90-day TPP reconfirmation and common aggregator defaults). Bank connectivity is strictly an optional import feed — **Erwin's local ledger, budgets, savings, QR scanning, and CSV workflows must remain 100% functional regardless of bank connection or network state.**

| UX State | Underlying State(s) | Trigger | User-Facing Behavior in Erwin | Offline-First Impact |
| :--- | :--- | :--- | :--- | :--- |
| **Loading / Syncing** | Consent `active`/`expiring_soon` + Sync `syncing` | Initial account link or manual/scheduled sync in progress. | Non-blocking inline progress indicator on the Linked Accounts card with previous `last_synced_at`. | Zero blockage; user can add manual expenses, scan QRs, or browse budgets normally. |
| **Synced — New Transactions** | Consent `active`/`expiring_soon` + Sync `ok` | Sync succeeded and imported >= 1 new/updated transaction. | Subtle confirmation showing count of imported items and updated `last_synced_at`. | Full local ledger updated deterministically. |
| **Synced — Zero New Transactions (`empty_import`)** | Consent `active`/`expiring_soon` + Sync `empty_import` | Sync succeeded with valid consent, but bank returned zero new transactions since last cursor. | Calm neutral state: `"Up to date as of <last_synced_at> — no new transactions"` (distinct from unsupported country/bank and distinct from `sync_error`). | Full local ledger remains intact and editable. |
| **Offline / Stale Cached Data (`stale_offline`)** | Any consent state + Sync `stale_offline` | Device is offline or background sync has not completed within the expected freshness window. | Display locally cached ledger with a calm offline badge and prominent **`Last synced: <last_synced_at>`** timestamp (distinct from unsupported coverage and bank outages). | 100% of offline-first features remain usable. |
| **Unsupported Country / Bank** | Consent `unlinked` | User selects a non-EU Balkan country (`RS, BA, ME, MK, AL`) or an unsupported bank. | Honest, plain-language explanation that regulated Open Banking APIs are unavailable for that bank/country among supported providers, with direct CTAs to **Manual Entry**, **QR Receipt Scan**, and **CSV Import**. Never suggest workarounds or scraping tools. | Guides user seamlessly to Erwin's full offline-first toolset. |
| **Expiring Soon (`expiring_soon`)** | Consent `expiring_soon` | Within 14 days (and again at 3 days) of `renewal_due_at`. | Dismissible banner explaining why renewal/reconfirmation is legally required (EU RTS Art. 10a / UK FCA Art. 36(6)), showing exact due date and a single **Renew / Reconfirm Read-Only Access** CTA (in-app reconfirmation for eligible UK Art. 10A banks; OS-browser SCA otherwise). | Historical imported transactions remain intact locally. |
| **Expired / Bank-Revoked (`expired`, `bank_revoked`)** | Consent `expired` or `bank_revoked` | Renewal/reconfirmation deadline elapsed (including paused UK access on missed 90-day reconfirmation) or confirmed bank-side revocation. | Clear status badge (`"Sync paused — bank consent expired/revoked"`), preserving all previously imported transactions; one-tap **Reconnect** (starts `pending_sca`) or **Disconnect** (`user_revoked`) actions. | Local data is never deleted automatically on expiry or bank-side revocation. |
| **Rate-Limited (Art. 36(5)(b) vs. Endpoint `429`)** | Consent `active`/`expiring_soon` + Sync `ok`/`idle` | EU RTS Art. 36(5)(b) 4x/day unattended cap reached **or** provider/ASPSP API endpoint returns `HTTP 429`. | Display `"Up to date as of <last_synced_at> — next automatic check at <time>"` rather than a red error; backend suppresses redundant retries via backoff. | Zero impact on local features. |
| **Bank Outage / Sync Error (`sync_error`)** | Consent `active`/`expiring_soon` + Sync `sync_error` | ASPSP maintenance window or aggregator transient `5xx` / timeout. | Calm degraded-state notice attributing the delay to the bank's Open Banking API, showing `last_synced_at` and a rate-limited **Retry** option (never mutating an invalid consent back to `active`). | Zero impact on local features. |

### 5.3 Cross-Platform OS-Browser SCA Handoff & Backend-Only Callback (WebViews Forbidden)

**Embedded WebViews (`WebView`, `WKWebView`, `InAppWebView`) are permanently forbidden for bank authentication and SCA.** Bank login pages, passkeys, and bank-app redirects require the operating system's trusted browser context so Erwin can never intercept bank credentials, cookies, or MFA inputs.

**Universal Backend-Only Callback Invariant (All 6 Platforms):**
- Every provider redirect/callback **must terminate exclusively at a backend-only HTTPS callback endpoint** (e.g., `https://api.<erwin-domain>/v1/open-banking/callback`).
- The backend validates the single-use `state`/nonce and performs the **provider-specific exchange or confirmation** (e.g., OAuth code exchange, requisition status confirmation, or consent token retrieval — not assuming every provider returns a bank OAuth authorization code).
- **Never** share the backend callback URL with mobile Android App Links / iOS Universal Links, and **never** pass provider authorization codes, tokens, or raw provider callback parameters to the Flutter client.
- After server-side validation completes, the backend signals completion to the client strictly via a **separate non-secret app/browser return link** (e.g., `https://app.<erwin-domain>/open-banking/return?status=complete`, carrying zero provider codes/tokens) and/or **authenticated client status polling** (`GET /v1/open-banking/consents/{id}/status`).

| Platform | Approved OS-Browser SCA Mechanism | Provider Callback (Backend-Only) | Client Completion Handoff (Zero Secrets/Codes) | Platform-Specific Notes |
| :--- | :--- | :--- | :--- | :--- |
| **Android** | **Chrome Custom Tabs** (system browser session). | `https://api.<erwin-domain>/v1/open-banking/callback` (never bound to Android App Links). | Backend redirects browser to a **separate** verified Android App Link (`https://app.<erwin-domain>/open-banking/return?status=...`) carrying no provider codes/tokens; app then fetches authoritative state via authenticated `GET /v1/open-banking/consents/{id}/status`. | Supports OS app-to-app handoff to native bank authenticator apps installed on the device. |
| **iOS** | **`ASWebAuthenticationSession`** (system Safari session). | `https://api.<erwin-domain>/v1/open-banking/callback` (never bound to Universal Links). | Backend redirects to a **separate** verified Universal Link (`https://app.<erwin-domain>/open-banking/return?status=...`) or ephemeral completion scheme carrying **only** a non-secret status flag; app confirms state via authenticated status endpoint. | Supports native bank app Universal Link handoffs required by EU/UK banks. |
| **macOS** | **System default browser** (or `ASWebAuthenticationSession`). | `https://api.<erwin-domain>/v1/open-banking/callback`. | Backend renders a clean "Return to Erwin" completion page; desktop app polls authenticated `GET /v1/open-banking/consents/{id}/status` (no secrets ever placed on loopback or custom URI schemes). | Works cleanly with sandboxed macOS builds and avoids custom URI hijacking. |
| **Windows** | **System default browser**. | `https://api.<erwin-domain>/v1/open-banking/callback`. | Backend completion page + authenticated status polling (`GET /v1/open-banking/consents/{id}/status`). | Per [`docs/cloud-setup.html`](../cloud-setup.html), if Firebase were chosen as the cloud provider, desktop Auth SDK support is uneven/beta; backend REST/proxy auth is mandatory. |
| **Linux** | **System default browser** (`xdg-open`). | `https://api.<erwin-domain>/v1/open-banking/callback`. | Backend completion page + authenticated status polling (`GET /v1/open-banking/consents/{id}/status`). | Per [`docs/cloud-setup.html`](../cloud-setup.html), official FlutterFire plugins are **not broadly supported on Linux**; Linux Open Banking must rely on Erwin's backend HTTPS API/proxy (or Supabase pure-Dart auth) rather than native mobile plugins. |
| **Web** | **Top-level HTTPS navigation** (primary flow; never an `<iframe>`, and avoid `noopener` popups that cannot signal `window.opener`). | `https://api.<erwin-domain>/v1/open-banking/callback`. | Backend validates `state` and completes provider exchange/confirmation, then performs a top-level HTTPS redirect back to the allowlisted Erwin Web origin (`/open-banking/return`) where the authenticated Web client loads updated consent status. | Enforce CSP `frame-ancestors 'none'` and strict origin validation to prevent clickjacking and CSRF. |

---

## 6. Mandatory Backend Proxy Security & Privacy Architecture

### 6.1 Trust-Boundary Architecture

```text
+--------------------------------------------------+
|          Erwin Client (6 Platforms)              |
|  - Holds ONLY short-lived Erwin User JWT         |
|  - ZERO aggregator API keys / client secrets     |
|  - ZERO QWAC/QSEAL certificates                  |
|  - ZERO bank OAuth codes or access/refresh tokens|
+------------------------+-------------------------+
                         |
                         | HTTPS (TLS 1.3) + Erwin User JWT
                         | (Authenticated user-scoped endpoints only)
                         v
+--------------------------------------------------+
|             Erwin Backend Proxy                  |
|  - Validates Erwin User JWT & per-user AuthZ     |
|    (deny-by-default RLS / Security Rules)        |
|  - Terminates backend-only HTTPS SCA callbacks   |
|  - Generates cryptographic OAuth state/nonce     |
|  - Secret Vault: Aggregator keys / mTLS certs    |
|  - Encrypted Token Store (envelope encryption)   |
|  - Enforces billable-usage limiter (fail-closed) |
|  - Normalizes amounts to integer minor units     |
|  - Enforces AIS-only + PSD2/UK-OB allowlist      |
|  - Scrubs PII / IBANs from logs & telemetry      |
+------------------------+-------------------------+
                         |
                         | HTTPS (mTLS / Server API Key + Provider Token)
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

- **Zero Client Secrets or Bank Tokens:** Aggregator `client_secret`, API keys, webhook signing secrets, eIDAS certificates, provider authorization codes, and bank OAuth access/refresh tokens **must never** be bundled in Flutter builds, `.env` client assets, local device storage, or Git history.
- **Encrypted Server-Side Storage:** Bank access/refresh tokens and requisition/consent credentials stored in the backend must be encrypted at rest using envelope encryption (KMS-managed key encryption keys with rotation), separated from application logs.
- **Deny-by-Default Per-User Authorization:** Every consent record, lifecycle event, sync job, and cached normalization record must be bound to the authenticated Erwin `user_id` (`auth.uid()` under PostgreSQL RLS or `request.auth.uid` under Firestore Security Rules, aligned with [`docs/cloud-setup.html`](../cloud-setup.html)). Direct client reads/writes to server-managed token tables are **denied by default** — only the backend proxy service identity accesses encrypted bank tokens.

### 6.3 OAuth Hardening & Financial Normalization

- **Callback `state` & Webhook Hardening:**
  - Generate a cryptographically random, high-entropy `state` / nonce server-side bound to `(erwin_user_id, institution_id, provider, created_at)`.
  - Enforce a short TTL (e.g., 10 minutes), **single-use consumption** (replay immediately rejected), and a strict server-side redirect URI allowlist pointing exclusively to the backend callback endpoint.
  - Verify aggregator webhook signatures (HMAC / asymmetric signature) before processing async consent, revocation, or transaction notifications.
- **Currency-Safe Normalization & Deterministic Deduplication:**
  - Per [`docs/product-spec.md`](../product-spec.md) §4.1, convert all bank-supplied decimal amount strings into **exact integer minor units** paired with explicit **ISO-4217 currency codes** (never IEEE-754 floating-point math).
  - Deduplicate imported transactions deterministically using `(institution_id, account_external_id, transaction_external_id)` with a secondary booked-vs-pending reconciliation rule so a pending card hold that settles into a booked transaction does not create duplicate expenses in Erwin.

### 6.4 User-Visible Consent Record & Append-Only Lifecycle Event Log

Every user must be able to inspect their connections and consent history in Erwin's Settings / Linked Accounts screen. To maintain clean data modeling and audit integrity, the backend separates **(a) a stateful current consent record** from **(b) an append-only consent lifecycle event log** (subject to GDPR erasure rules in §6.5):

1. **Stateful Consent Record (`open_banking_consents` — mutable current state):**

| Field | Type / Constraint | Purpose |
| :--- | :--- | :--- |
| `consent_id` | UUID (internal) + opaque provider ref | Correlates Erwin consent state with aggregator without exposing secrets. |
| `provider` | Enum (licensed AISP identifier) | Transparently discloses which regulated AISP holds bank authorization. |
| `institution_id` | String + display name | Identifies the specific bank (`ASPSP`) granted access. |
| `scope` | Constant `AIS_READ_ONLY` | Proof that only read-only account information was requested. |
| `granted_at` | UTC ISO-8601 timestamp | When user completed initial SCA and granted consent. |
| `renewal_due_at` | UTC ISO-8601 timestamp | Next SCA renewal (EU Art. 10a) or 90-day TPP reconfirmation deadline (UK Art. 36(6)). |
| `renewal_mode` | Enum (`bank_sca` / `uk_tpp_reconfirm`) | Drives accurate renewal UX copy and flow. |
| `consent_status` | Consent Validity enum (§5.1A) | Authoritative consent validity (`active`, `expiring_soon`, `expired`, `bank_revoked`, `user_revoked`, etc.). |
| `sync_health` | Sync Health enum (§5.1B) | Orthogonal sync state (`idle`, `syncing`, `ok`, `empty_import`, `stale_offline`, `sync_error`). |
| `last_synced_at` | UTC ISO-8601 timestamp (nullable) | Last successful sync timestamp displayed in UI (including `empty_import` and `stale_offline`). |
| `disconnected_at` | UTC ISO-8601 timestamp (nullable) | Timestamp of local disablement / user disconnect. |
| `upstream_revoked_at` | UTC ISO-8601 timestamp (nullable) | Timestamp when aggregator confirmed upstream revocation (distinct from `disconnected_at`). |

2. **Append-Only Consent Lifecycle Event Log (`open_banking_consent_events` — immutable rows):**
   - Appends an immutable timestamped row for every state transition (`created`, `sca_completed`, `reconfirmed`, `sync_succeeded`, `disconnect_requested`, `upstream_revoked`, `bank_revoked`, `expired`), recording `(event_id, consent_id, event_type, occurred_at, actor_type, provider_reason_code)` with zero IBANs or transaction PII.

### 6.5 End-to-End Disconnect, Upstream Revocation & Deletion Flow

1. **User-Initiated Disconnect in Erwin (`POST /v1/open-banking/consents/{consent_id}/disconnect`):**
   - **Immediate local disablement & in-flight discard:** Backend immediately transitions `consent_status = user_revoked` (recording `disconnected_at` and appending `disconnect_requested`), stops scheduling new syncs, cancels active sync workers, and **discards any in-flight sync results** so a racing job cannot persist transactions after Disconnect.
   - **Purge read-access tokens while retaining an isolated revoke-only reference:** Backend immediately destroys all stored read-access / refresh tokens used to fetch balances or transactions. To support reliable idempotent upstream revocation if the aggregator/bank is temporarily unreachable, the backend retains **only an isolated, least-privilege revoke-only reference/credential** (e.g., opaque `consent_id`/`requisition_id` invoked with the server-side revoke API key, incapable of reading account data once read tokens are purged) until upstream revocation is confirmed (recording `upstream_revoked_at` and appending `upstream_revoked`) or a bounded retry TTL expires, after which the revoke reference is purged. Gate 3 must confirm the chosen vendor supports this revoke mechanism.
   - **Local & server data cleanup:** Backend immediately deletes any **server-side synced copies or normalization caches** for that connection. On the client, Erwin prompts the user with an explicit choice for **already-imported local transactions**: **Keep imported transactions in local ledger** (default for personal finance continuity) or **Delete all local transactions imported from this connection** (connection-scoped deletion via `consent_id` / `connection_id` provenance tag).
2. **Bank-Side Revocation (Bank App / Permission Dashboard):**
   - **Never infer permanent `bank_revoked` from a bare HTTP `401`/`403` alone** (which can reflect transient aggregator token refresh failure, server credential rotation, or temporary ASPSP errors).
   - Transition to `bank_revoked` **only** after verifying a **signed provider revocation webhook** or a **documented provider-specific consent-revoked error code**.
   - Upon confirmed bank revocation, backend immediately stops scheduled syncs, discards in-flight results, purges stored read tokens, records `bank_revoked` in the consent record and event log, and surfaces a calm status notice in Erwin without deleting local ledger entries.
3. **Full Erwin Account Deletion (aligned with `#40`):**
   - Deleting the user's Erwin cloud account triggers immediate disconnect and upstream revocation of all active aggregator consents (using the isolated revoke mechanism), purges all encrypted tokens and server-side synced copies/caches, and erases user-identifiable consent metadata and lifecycle event logs per GDPR Article 17 — retaining only strictly legally mandated or irreversibly anonymized security/audit records if required by Gate 2 legal sign-off.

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
5. **No Client-Side Privileged Credentials or Bank Tokens:** Aggregator API keys, client secrets, QWAC/QSEAL certificates, provider callback codes, and bank OAuth access/refresh tokens are strictly forbidden inside client builds or local client storage.

---

## 8. Owner Decision Gates, Recommendation & Primary Sources

Implementation issue [`#45`](https://github.com/K0V4C/Erwin/issues/45) remains **`blocked:cloud`**, **`blocked:dependency`**, **`blocked:research`**, and **`factory:needs-info`** until all five owner gates below are explicitly satisfied:

### Owner Decision Gates (`Gate 1`–`Gate 5`)

- **Gate 1 — Market Viability:** Owners confirm that **EU + UK-only** licensed coverage (with explicit non-EU Balkan gaps in `RS, BA, ME, MK, AL` handled via offline manual/QR/CSV workflows) delivers sufficient user value to justify recurring aggregator, legal/agency, and backend hosting costs.
- **Gate 2 — Regulatory Role & GDPR Legal Sign-Off:** Owners obtain legal sign-off confirming:
  - Target jurisdictions (EEA and/or UK) and whether Erwin operates as a **Technical Service Provider (TSP)**, a **registered agent** of the principal AISP (e.g., UK FCA agency registration for PFM display), or an **independently regulated AISP** under PSD2 Art. 33 / UK PSRs 2017 for the exact proposed UX flow;
  - Official NCA/FCA register verification of the selected vendor's contracting AISP entity(ies);
  - Per-data-flow **GDPR controller/processor role mapping** and execution of the appropriate agreements per role (controller-to-controller data sharing terms/notices where both parties are independent controllers; GDPR Article 28 DPA only where a processor relationship exists), plus privacy notice and account-deletion erasure/retention policy;
  - Approval of mandatory user-facing AISP (and agent, if applicable) attribution in Erwin's consent UX.
- **Gate 3 — Vendor Selection, Coverage Verification & Hard Spend Cap:** Owners select **one** licensed aggregator from Section 4, verify live per-connection pricing, monthly minimums, exact bank institution coverage in target countries (`HR, SI, BG, RO, GR`, UK, etc.), API endpoint quotas, and vendor-supported upstream revocation directly with vendor sales, execute the AIS-only commercial contract, and enforce **either a vendor/contractual hard spend cap or a fail-closed application-level billable-usage limiter** in the backend proxy (rejecting new links / billable calls once the owner-approved monthly budget ceiling is hit — explicitly distinct from passive cloud billing alerts, which [`docs/cloud-setup.html`](../cloud-setup.html) warns are **not** a hard spend cap).
- **Gate 4 — Cloud & Backend Proxy Prerequisites + Readiness Handoff:** Merge prerequisite issues [`#14`](https://github.com/K0V4C/Erwin/issues/14), [`#40`](https://github.com/K0V4C/Erwin/issues/40) (Cloud Auth), and [`#22`](https://github.com/K0V4C/Erwin/issues/22) (Expenses), complete the **Non-Secret Readiness Handoff** in [`docs/cloud-setup.html#readiness-handoff`](../cloud-setup.html#readiness-handoff), and **post the completed non-secret readiness handoff directly as a comment on [`#45`](https://github.com/K0V4C/Erwin/issues/45)** confirming:
  - Backend proxy runtime (server-side Edge Functions / Cloud Functions / API service) and secret vault;
  - Encrypted server-side token store with KMS key rotation;
  - Deny-by-default RLS / Firestore Security Rules verified via two-user isolation tests;
  - Backend-only HTTPS callback URL and separate non-secret per-platform return URLs across supported targets (noting desktop/Linux SDK caveats).
- **Gate 5 — Security Sign-Off & Issue Unblocking:** Owners confirm AIS-only scope lock (PISP contractually and technically disabled), approve the separated consent/sync state machines, lifecycle event log, and end-to-end disconnect/revocation/deletion contract (§5.1, §6.4–§6.5), assign an operational key-rotation owner, confirm the non-secret readiness handoff is posted on [`#45`](https://github.com/K0V4C/Erwin/issues/45), and only then remove `factory:needs-info`, `blocked:cloud`, `blocked:dependency`, and `blocked:research` from [`#45`](https://github.com/K0V4C/Erwin/issues/45).

### Honest Feasibility Recommendation

**Defer [`#45`](https://github.com/K0V4C/Erwin/issues/45) until after Phase 5 (offline-first core) and [`#40`](https://github.com/K0V4C/Erwin/issues/40) (Cloud Auth) are complete.** For Erwin's initial Balkan and offline-first audience, manual entry ([`#22`](https://github.com/K0V4C/Erwin/issues/22)), Serbian & Balkan QR receipt/payment scanning ([`#28`](https://github.com/K0V4C/Erwin/issues/28), [`#29`](https://github.com/K0V4C/Erwin/issues/29)), and bank CSV import ([`#37`](https://github.com/K0V4C/Erwin/issues/37)) deliver universal coverage across **both** EU and non-EU Balkan countries at zero recurring aggregator cost and zero regulatory burden. When EU/UK user adoption justifies recurring vendor and legal/agency costs, benchmark **GoCardless Bank Account Data** (architecturally AIS-only; EEA PSD2 scope documented) alongside **Salt Edge** (strictly locked to regulated PSD2/UK-OB AIS connectors), **Tink**, **Yapily**, and **Plaid** against live bank lists, PFM agency requirements, and commercial quotes at Gates 2–3.

### Primary Sources (Verified `2026-12-12`)

- **Regulatory & Legislative Sources:**
  - EU PSD2 — Directive (EU) 2015/2366 (Articles 7 & 33 on capital/AISP registration; EUR-Lex): <https://eur-lex.europa.eu/eli/dir/2015/2366/oj/eng>
  - EBA RTS on SCA & CSC — Commission Delegated Regulation (EU) 2018/389 (Article 36(5)(b) unattended access cap; EUR-Lex): <https://eur-lex.europa.eu/eli/reg_del/2018/389/oj/eng>
  - EU RTS Mandatory 180-Day AISP SCA Exemption Amendment — Commission Delegated Regulation (EU) 2022/2360 (Article 10a; EUR-Lex): <https://eur-lex.europa.eu/eli/reg_del/2022/2360/oj/eng>
  - EU PSD3 / PSR Legislative Status (provisional agreement Nov 2025, Council first-reading position Oct 2026, EP plenary vote Dec 2026):
    - European Parliament Legislative Train Schedule (`2026-11-20`): <https://www.europarl.europa.eu/legislative-train/spotlight-JD%2023-24/file-payment-services-and-electronic-money-services-(directive)>
    - European Parliament Research Service (EPRS, `2026-12-07`, `EPRS_ATA(2026)799344`): <https://research.europarl.europa.eu/EPRS_ATA(2026)799344>
  - UK FCA Strong Customer Authentication & PS21/19 (UK SCA-RTS Articles 10A & 36(6) 90-day reconfirmation): <https://www.fca.org.uk/firms/strong-customer-authentication>
  - World Bank — Western Balkans SEPA Accession Overview (`2026-03-25`, illustrating SEPA transfer scope vs. EU PSD2): <https://www.worldbank.org/en/news/feature/2026/03/25/cheaper-and-faster-payments-sepa-opens-new-horizons-for-the-western-balkans>
- **Licensed Aggregator Official Documentation & Legal Disclosures:**
  - GoCardless Bank Account Data Overview & Endpoints (canonical developer docs): <https://docs.gocardless.com/docs/bank-account-data> and <https://docs.gocardless.com/docs/bank-account-data/endpoints>
  - Tink (Visa) Legal FAQ (SFSA/BaFin/FCA entity registrations) & Consent Management Docs: <https://tink.com/legal/faq/> and <https://docs.tink.com/resources/transactions/managing-consents>
  - Salt Edge UK Delegated AIS Terms (FCA `FRN: 822499` & UK agency model) & Partner Terms: <https://www.saltedge.com/legal/delegated_ais_uk_terms> and <https://www.saltedge.com/legal/partner_terms_of_use>
  - Yapily Connect Overview & AIS UX Guidelines (Yapily Connect Ltd UK FCA agency rule & Yapily Connect UAB EEA rules): <https://docs.yapily.com/tools-and-services/yapily-connect/overview> and <https://docs.yapily.com/tools-and-services/yapily-connect/yapilyconnect-ux-ais-guidelines>
  - Plaid Europe Legal Disclosures (`Plaid Financial Limited` FCA `FRN: 804718`; `Plaid B.V.` DNB `R179714`) & European Coverage Docs: <https://plaid.com/en-gb/> and <https://plaid.com/docs/institutions/europe/>
- **Erwin Internal Specifications:**
  - Product Specification: [`docs/product-spec.md`](../product-spec.md)
  - Phased Roadmap Index: [`docs/roadmap.md`](../roadmap.md)
  - Provider-Neutral Cloud Setup Guide & Readiness Handoff: [`docs/cloud-setup.html`](../cloud-setup.html) ([`#readiness-handoff`](../cloud-setup.html#readiness-handoff))
