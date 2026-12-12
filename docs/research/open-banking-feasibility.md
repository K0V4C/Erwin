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

- **EU PSD2 (Directive (EU) 2015/2366 — currently enacted and applicable law):** Establishes regulated **Account Information Service Providers (AISPs)** and requires EU/EEA Account Servicing Payment Service Providers (`ASPSPs`, i.e., banks) to provide regulated access for consented read-only account information (AIS) without requiring commercial contracts with each bank. PSD2 does **not** mandate a dedicated API at every ASPSP: under **EBA RTS Article 31**, each ASPSP chooses between two access-interface options — (1) a **dedicated interface** or (2) allowing TPPs to access the **modified customer-facing interface**. Where an ASPSP chooses a dedicated interface, **RTS Article 33** additionally requires a **contingency mechanism (fallback)** via the customer-facing interface unless the ASPSP receives an explicit exemption from its National Competent Authority (NCA).
- **EBA RTS on SCA & CSC (Commission Delegated Regulation (EU) 2018/389, as amended by Commission Delegated Regulation (EU) 2022/2360 — currently enacted and applicable law):**
  - **Mandatory Article 10a AISP SCA exemption (180-day interval):** Amended **Article 10a** makes the limited AISP SCA exemption **mandatory** for ASPSPs (rather than optional) when a Payment Service User (PSU) accesses balances and/or transactions executed in the **last 90 days** through an AISP, **except** when: (1) it is the PSU's **first access** through that AISP, (2) **more than 180 days** have elapsed since the last time SCA was applied for that AISP, or (3) the ASPSP has **objectively justified and duly evidenced reasons relating to unauthorized or fraudulent access** to apply SCA earlier.
  - **180-day SCA interval vs. consent lifetime & UX planning baseline:** The 180-day period in Article 10a is an **SCA exemption renewal interval**, **not** a statutory consent lifetime and **not** a discretionary shorter bank SCA policy. Product-level aggregator defaults (e.g., GoCardless's documented 90-day default continuous access window) and UK 90-day TPP reconfirmation rules still apply in practice, so Erwin uses **90 days** strictly as a conservative **UX planning baseline** (never as a universal consent expiry timer) while tracking separate provider-reported deadlines (`sca_due_at`, `reconfirmation_due_at`, and `consent_expires_at`).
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

Under **PSD2 Articles 7, 28, and 33** (and the equivalent UK **Payment Services Regulations 2017 (`PSRs 2017`), Regulations 17–19** registered-AISP provisions — specifically **Reg. 17** for registration application and **Reg. 18** for registration conditions), **AIS-only providers** follow a registration regime that is lighter than full payment institution authorization: **there is no statutory initial regulatory capital minimum for AIS-only providers** (unlike other payment services under PSD2 Article 7, which carry €20,000–€125,000 initial capital minimums). However, an AIS-only entity must still hold **Professional Indemnity Insurance (PII) or a comparable guarantee** calculated under EBA guidelines, maintain compliant security/incident-reporting controls, and complete **home-state NCA registration plus the EEA cross-border passporting notification process** under **PSD2 Articles 28 and 33** for EEA cross-border service — and separately register with the UK **FCA** under **PSRs 2017 Regulations 17 and 18** for UK coverage.

> **Critical Legal Warning — Do Not Assume Automatic Umbrella Coverage:** Partnering technically with a licensed aggregator does **not** automatically exempt Erwin from regulatory registration. Displaying consolidated account/transaction data back to end users in a personal finance management (PFM) app can legally require **registered-agent status** under the principal AISP (for example, UK FCA agent registration is explicitly required by Yapily Connect Ltd and Salt Edge Ltd for UK PFM apps showing consolidated transaction data back to UK PSUs) or independent AISP registration, depending on jurisdiction and exact UX flow. Gate 2 requires formal legal verification before any build starts.

| Dimension | Licensed Aggregator Partnership (TSP or Registered Agent — Verify at Gate 2) | Erwin's Own Independent AISP Registration |
| :--- | :--- | :--- |
| **Regulatory Role & Authorization** | Aggregator is the regulated AISP (EEA NCA with passporting and/or UK FCA). Depending on jurisdiction and UX flow, Erwin operates as a **Technical Service Provider (TSP)** or as a **registered agent** of the principal AISP (e.g., listed on the FCA register as the principal's agent for UK PFM display). | Erwin incorporates regulated legal entity(ies) in an EEA home state (completing **home-state NCA registration plus EEA passporting notification** under **PSD2 Arts. 28 & 33**) and separately registers with the UK **FCA** under **UK PSRs 2017 Regulations 17 & 18** for UK coverage. |
| **Approval & Onboarding Timeline** | Commercial onboarding, KYB/due diligence, and (where required) FCA/NCA agent registration; exact duration is **jurisdiction- and regulator-dependent** and must be scoped at Gate 2. | Direct home-state NCA registration + EEA passporting notification and/or separate UK FCA AISP registration; exact duration is **jurisdiction- and regulator-dependent** and must be scoped with counsel at Gate 2. |
| **Capital & PII Insurance** | Principal AISP maintains regulatory PII; Erwin may still face contractual insurance, compliance, and agency-oversight obligations. | **No AIS-only initial regulatory capital minimum** (PSD2 Art. 33 / UK PSRs 2017 Regs. 17–18, unlike other Art. 7 payment services), **but mandatory PII insurance or comparable guarantee** plus legal/audit fees. |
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
| **Croatia** | `HR` | EU Member (PSD2 applies) | **PSD2-eligible EEA market**; exact retail bank institution list, history depth, and uptime per vendor are **Unverified** from static public docs (exposed dynamically via vendor APIs / Coverage Explorers) and must be verified at Gate 3. | Compliant PSD2 AIS access interfaces are required at ASPSPs (dedicated interface or modified customer-facing interface per RTS Art. 31, not necessarily a dedicated API at every bank); per-bank quirks (short token TTLs, inconsistent merchant fields, bank downtime) require defensive sync UX. |
| **Slovenia** | `SI` | EU Member (PSD2 applies) | **PSD2-eligible EEA market**; exact retail bank institution coverage per vendor is **Unverified** — verify dynamically at Gate 3. | Compliant PSD2 AIS access interfaces required per RTS Art. 31; verify bank-by-bank history depth and pending-transaction behavior during Gate 3 sandbox testing. |
| **Bulgaria** | `BG` | EU Member (PSD2 applies) | **PSD2-eligible EEA market**; exact retail bank institution coverage per vendor is **Unverified** — verify dynamically at Gate 3. | Compliant PSD2 AIS access interfaces required per RTS Art. 31; real-world uptime and pending-transaction formatting vary by bank. |
| **Romania** | `RO` | EU Member (PSD2 applies) | **PSD2-eligible EEA market**; exact retail bank institution coverage per vendor is **Unverified** — verify dynamically at Gate 3. | Compliant PSD2 AIS access interfaces required per RTS Art. 31; verify RON/EUR multi-currency account representation during Gate 3. |
| **Greece** | `GR` | EU Member (PSD2 applies) | **PSD2-eligible EEA market**; exact retail bank institution coverage per vendor is **Unverified** — verify dynamically at Gate 3. | Compliant PSD2 AIS access interfaces required per RTS Art. 31; verify per-bank consent behavior and transaction metadata quality during Gate 3. |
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
| **GoCardless Bank Account Data** *(formerly Nordigen)* | **Product-to-entity mapping `Unverified` in cited product/endpoint docs:** The cited Bank Account Data overview and endpoint docs do not themselves include product-specific legal terms or NCA/FCA register entries binding a specific GoCardless legal entity to **Bank Account Data** in each EEA/UK jurisdiction. Confirm exact contracting AISP entity(ies), regulator register entries, and whether UK PFM display requires FCA agency registration at Gates 2–3. | **Sourced product availability:** Official overview states EEA PSD2 scope (`all EEA countries subject to PSD2`). **Live bank depth (`Unverified`):** Exact live bank counts, retail coverage, and history depth in `HR, SI, BG, RO, GR` are retrieved dynamically via API and must be verified at Gate 3. | **No confirmed eligible regulated connectors** (EEA/UK PSD2 scope only). | **Sales-gated** — quote/eligibility required; verify commercial packaging and any self-serve tier directly at Gate 3. | Portal access and API secrets required per official docs; sandbox eligibility and production onboarding/approval criteria are **Sales-gated / Unverified** — verify at Gate 3. | **Verified (official docs):** Up to **90 days** continuous access and up to **24 months** transaction history (subject to bank); EU RTS Art. 36(5)(b) 4x/day unattended cap applies, while vendor/bank-specific API endpoint quotas are **Unverified** in overview docs — verify at Gate 3. | **Verified (official docs):** Bank Account Data API is an **AIS-only** read-only product (accounts, balances, transactions); GoCardless payment products are separate APIs/contracts. |
| **Tink** *(a Visa solution)* | **Verified (official Legal FAQ):** **EU:** `Tink AB` (Swedish FSA / Finansinspektionen, `SFSA ID: 44059`, AIS/PIS in EEA) and `Tink Germany GmbH` (`BaFin-ID: 10152149`, AIS/PIS in EEA). **UK:** `Tink Financial Services Limited` (FCA `FRN: 988456`, AIS/PIS in UK). Customer-facing PFM umbrella vs. agent rules are **Sales-gated / Unverified** — verify at Gate 2. | **Country-level AIS availability in `HR, SI, BG, RO, GR`: `Unverified`** (cited legal FAQ confirms EEA + UK regulatory perimeter only, not a country-by-country AIS product matrix). **Live bank depth:** `Unverified` — verify country availability and retail bank depth against Tink's live market list at Gate 3. | **No confirmed eligible regulated connectors** (EEA + UK Open Banking scope). | **Sales-gated** — pricing structure, per-product rates, and monthly minimums are not publicly listed; verify at Gate 3. | **Sandbox:** `Unverified` in cited docs (verify Console sandbox availability/eligibility directly). **Production:** Production KYB, compliance requirements, and onboarding terms are **Sales-gated / Unverified** — verify at Gate 3. | Follows EU RTS Art. 10a (180-day SCA interval) / Art. 36(5)(b) (4x/day unattended default) and UK 90-day reconfirmation; Tink-specific API endpoint rate limits are **Unverified** — verify at Gate 3. | **Scope-enforced:** Tink offers both AIS and PIS; Erwin must contract and configure **AIS-only scopes** and disable PIS at contract and OAuth app level. |
| **Salt Edge** | **Verified (official UK legal terms):** **UK:** `Salt Edge Limited` (FCA registered AISP under PSRs 2017, `FRN: 822499`; UK delegated AIS terms explicitly state the partner app must be **registered with the FCA as Salt Edge's agent**). **EU:** Public Partner Terms reference partner EEA-regulated AISPs (Czech National Bank–regulated entities); Salt Edge's current direct vs. partner EEA AISP structure is **Unverified** — verify register entries at Gate 2. | **Country-level regulated PSD2 AIS availability in `HR, SI, BG, RO, GR`: `Unverified`** in cited legal terms (regulated PSD2 connectors coexist with prohibited non-PSD2 connectors in Salt Edge's broader catalog). **Live bank depth:** `Unverified` — verify exact country-level regulated PSD2-only provider list at Gate 3. | **No confirmed eligible regulated PSD2 connectors.** *(Warning: Salt Edge's broader catalog includes non-PSD2/non-API connectors in non-EU countries; those are **permanently prohibited** for Erwin.)* | **Sales-gated** — commercial plans and usage fees are not publicly confirmed; verify at Gate 3. | **Sandbox:** `Unverified` in cited legal terms (verify sandbox access terms directly). **Production:** Production KYB and UK agency onboarding terms are **Sales-gated / Unverified** — verify at Gate 3. | Subject to EU RTS Art. 10a / Art. 36(5)(b) and UK 90-day reconfirmation on regulated connectors; Salt Edge-specific endpoint quotas are **Unverified** — verify at Gate 3. | **Scope-enforced:** Supports AIS, PIS, and non-PSD2 connectors; Erwin must contract AIS-only and enforce a strict PSD2/UK-OB API-only allowlist. |
| **Yapily** | **Verified (official Yapily Connect docs):** **UK:** `Yapily Connect Ltd` (FCA-authorized AISP/PISP — docs explicitly state that sharing consolidated account/transaction data back to UK PSUs in a PFM app **requires FCA registration as an agent of Yapily Connect Ltd**). **EU:** `Yapily Connect UAB` (EEA AISP/PISP — docs state EEA customers can display account info to EEA PSUs without becoming agents of Yapily Connect UAB; verify register entry and current terms at Gate 2). | **Country-level AIS availability in `HR, SI, BG, RO, GR`: `Unverified`** in cited overview/UX docs (docs confirm EEA + UK regulatory scope, not a dated country-level AIS matrix for all five countries). **Live bank depth:** `Unverified` — verify country availability and live institution list at Gate 3. | **No confirmed eligible regulated connectors** (EEA + UK Open Banking scope). | **Sales-gated** — custom commercial pricing; verify at Gate 3. | **Sandbox:** `Unverified` in cited overview docs (a developer dashboard alone does not establish self-serve sandbox access). **Production:** Production onboarding and UK agency approval terms are **Sales-gated / Unverified** — verify at Gate 3. | **Verified (official docs):** Up to **90 days** in UK (with 90-day TPP reconfirmation) and up to **180 days** in EEA; EU RTS Art. 36(5)(b) applies; Yapily-specific API endpoint quotas are **Unverified** — verify at Gate 3. | **Scope-enforced:** Exposes separate AIS Data and PIS Payment APIs; Erwin must provision AIS-only credentials and disable PIS. |
| **Plaid** *(Europe / UK)* | **Verified (official UK/EU legal footer):** **UK:** `Plaid Financial Limited` (FCA authorized, `FRN: 804718`, AIS/PIS). **EU:** `Plaid B.V.` (De Nederlandsche Bank / DNB authorized, `R179714`, AIS/PIS under PSD2). Customer-facing PFM umbrella vs. UK agency rules are **Unverified** in cited pages — verify at Gate 2. | **Country-level AIS availability in `HR, SI, BG, RO, GR`: `Unverified`** (Plaid's aggregate "~2,000 European institutions" figure does **not** establish per-country AIS product support in `HR, SI, BG, RO, GR`). **Live bank depth:** `Unverified` — verify per-country AIS availability and live bank depth via Plaid's Coverage Explorer / sales at Gate 3. | **No confirmed eligible regulated connectors** for retail Open Banking. | **Sales-gated** — European commercial tiers and per-connection/API pricing require sales approval; verify at Gate 3. | **Sandbox (verified):** Publicly documented [Plaid Sandbox](https://plaid.com/docs/sandbox/) for testing. **Production (`Sales-gated`):** European Production access, application review, and security/compliance criteria require sales/production approval — verify at Gate 3. | Subject to EU RTS Art. 10a / Art. 36(5)(b) and UK 90-day reconfirmation; Plaid-specific endpoint quotas are **Unverified** — verify at Gate 3. | **Scope-enforced:** Offers AIS (Transactions/Balance) separate from Payment Initiation; Erwin must request only read-only AIS products. |

> **Note on Additional EU-Focused Alternatives:** If owners evaluate EU-only specialists at Decision Gate 3, **Enable Banking** and **TrueLayer** are notable licensed AISPs to benchmark against the five primary candidates above, subject to the same register verification, sales-gated pricing review, and non-EU Balkan coverage constraints.

### Key Vendor Tradeoffs for Erwin

1. **GoCardless Bank Account Data** is the only candidate whose target product is **architecturally AIS-only** and explicitly confirms EEA-wide PSD2 scope in public overview docs, but owners must verify current commercial pricing, live EU Balkan bank depth, and UK agency requirements at Gates 2–3.
2. **Yapily** and **Salt Edge** explicitly document the **UK FCA agency requirement** for PFM apps displaying consolidated account data to UK users — a critical legal guardrail Erwin must verify across *all* candidates if UK support is in scope. Salt Edge additionally requires strict technical and contractual guardrails so non-PSD2/scraping connectors are never enabled.
3. **Tink** and **Plaid** publish clear EU/UK regulated entity credentials (`SFSA`/`BaFin`/`DNB`/`FCA`), but EU Balkan (`HR, SI, BG, RO, GR`) institution depth, PFM agency rules, and commercial minimums are `Sales-gated / Unverified` and must be validated directly at Gates 2–3.

---

## 5. Consent Lifecycle, 90-Day SCA UX & Cross-Platform Handoff

### 5.1 Separated Connection Identity, Consent Grant, SCA Attempt & Sync Health State Machines

Erwin keeps a **stable bank connection identity (`connection_id` in `open_banking_connections`)** separate from individual **upstream consent grants (`consent_id` in `open_banking_consents`, 1:1 with one upstream provider grant reference)**, **transient SCA attempts (`open_banking_sca_attempts`)**, and **Sync Health**:
1. **Stable Bank Connection vs. 1:1 Grant Identity (`connection_id` -> `consent_id`):** Each `open_banking_consents` row maps **strictly 1:1** to a single upstream provider grant reference (`provider_consent_ref`). Reconnecting after expiry must **distinguish same-grant renewal from new-grant issuance**:
   - **Same-grant renewal** (provider extends/refreshes the exact same `provider_consent_ref`): updates only the renewed condition(s) on the existing `consent_id`.
   - **New-grant issuance** (provider returns a brand-new upstream grant reference, e.g., on reconnect after `expired` or `bank_revoked`): **retains the old expired/revoked `consent_id` row, its original `provider_consent_ref`, and its immutable lifecycle history untouched**, allocates a **new `consent_id`** bound to the same stable `connection_id`, and updates `open_banking_connections.active_consent_id` atomically — keeping local transaction provenance (`connection_id`) continuous without corrupting historical grant audit trails.
2. **Consent Grant Validity (`open_banking_consents.consent_status`)** tracks the authoritative status of a specific bank grant and distinguishes **access paused for SCA re-authentication (`sca_required`)** and **access paused for missed UK 90-day reconfirmation (`reconfirmation_required`)** from **actual grant expiry (`expired`)** and **revocation (`bank_revoked`, `user_revoked`)**.
3. **SCA Attempt (`open_banking_sca_attempts`)** tracks each transient browser/bank authentication attempt (`attempt_id`, `connection_id`, nullable `consent_id`, `attempt_type`, `state`) **without overwriting the existing grant's `consent_status`**. Cancelling or timing out a renewal/reconnect attempt therefore preserves the prior grant status (subject to any concurrent deadline lapse, expiry, revocation, or Disconnect).
4. **Sync Health (`open_banking_connections.sync_health`)** is orthogonal to consent validity: a transient sync failure (`sync_error`) or offline device (`stale_offline`) never invalidates an active consent, and **a sync retry can NEVER restore a `sca_required`, `reconfirmation_required`, `expired`, `bank_revoked`, or `user_revoked` consent back to `active`**.

**Atomic Completion & Full-Deadline Recomputation Invariant:** On every callback, bank SCA completion, or UK in-app reconfirmation, the backend **must atomically**: (a) verify that the attempt is still current/pending and neither the connection nor the grant has been revoked or disconnected, (b) update **only** the deadline/condition actually satisfied by that action (e.g., UK in-app reconfirmation updates `reconfirmation_due_at` and **never** clears an unsatisfied `sca_due_at` bank-SCA hold), and (c) **recompute effective `consent_status` across ALL applicable deadlines** (`sca_due_at`, `reconfirmation_due_at`, `consent_expires_at`) before admitting any AIS read. Where a provider does not return a statutory reconfirmation deadline (e.g., UK SCA-RTS Art. 36(6) 90-day reconfirmation), Erwin **derives `reconfirmation_due_at` locally from the last qualifying consent or reconfirmation timestamp** rather than relying solely on provider-reported dates.

#### A. Consent Grant Validity State Machine (Authoritative Backend State)

```text
  +----------+  initial SCA attempt succeeds   +--------+
  | unlinked |-------------------------------->| active |<----------------------------------+
  +----------+                                 +--------+                                   |
                                                |  |  |  \                                  |
                         <= 14d before earliest |  |  |   \                                 |
                         deadline (sca_due_at,  |  |  |    +--> UK 90-day TPP reconfirm     |
                         reconfirmation_due_at, v  |  |         updates reconfirmation_due_ |
                         or consent_expires_at)    |  |         at; recompute all deadlines |
                                         +---------------+      (active only if all clear)->+
                                         | expiring_soon |                                  |
                                         +---------------+                                  |
                                           |    |    |                                      |
   From active OR expiring_soon:           |    |    |                                      |
   - sca_due_at elapses / bank demands SCA v    |    |                                      |
                                 +--------------+    |                                      |
                                 | sca_required |----+-- bound bank SCA updates sca_due_at; |
                                 +--------------+    |   recompute all deadlines ---------->+
                                                     |                                      |
   - reconfirmation_due_at elapses (UK Art. 36(6))   v                                      |
                                         +-----------------------+                          |
                                         | reconfirmation_       |-- UK reconfirm (updates  |
                                         | required              |   reconfirmation_due_at) |
                                         +-----------------------+   OR bank SCA; recompute |
                                                     |               all deadlines -------->+
   From active, expiring_soon, sca_required, or      |                                      |
   reconfirmation_required:                          |                                      |
   - consent_expires_at elapses -------------------->+---> [ expired ]                      |
                                                     |       |- same-grant renewal -------->+
                                                     |       +- new upstream grant -> RETAIN old
                                                     |          expired consent_id; allocate NEW
                                                     |          consent_id on same connection_id
   - confirmed bank revocation --------------------->+---> [ bank_revoked ] (TERMINAL for
                                                           this consent_id; reconnect MUST
                                                           allocate a NEW consent_id on same
                                                           connection_id)

   Disconnect (from ANY non-terminal state: active, expiring_soon, sca_required,
   reconfirmation_required, expired, or bank_revoked):
     ---> [ user_revoked ]  (TERMINAL for consent_id; invalidates all pending SCA attempts;
                             re-linking MUST create a brand-new grant from unlinked)
```

#### B. Independent SCA Attempt Lifecycle (`open_banking_sca_attempts`)

| Attempt Event | `attempt_status` Transition | Effect on Connection (`connection_id`) & Grant (`consent_id`) |
| :--- | :--- | :--- |
| User starts initial bank link (`initial_link`) | `(new)` -> `pending` | No active grant yet (`unlinked`). Backend creates `connection_id` (if new), `attempt_id`, cryptographic `state`, and PKCE `code_verifier` or pre-created provider reference (§6.3). |
| User starts renewal/reconnect on existing connection (`sca_renewal` / `reconnect`) | `(new)` -> `pending` | Bound to `connection_id` (and current `consent_id`). **Preserves existing `consent_status`** (`active`, `expiring_soon`, `sca_required`, `reconfirmation_required`, or `expired`). Does **not** collapse the grant to `unlinked`. |
| Backend callback validates `(state, attempt_id, connection_id)` + provider confirms | `pending` -> `succeeded` | **Atomically checks** attempt is still `pending` and connection/grant is neither `user_revoked` nor `bank_revoked` (else rejects and immediately revokes any newly minted upstream grant). If provider **extended the same `provider_consent_ref`** (same-grant renewal), updates only the satisfied deadline(s) on the existing `consent_id` and recomputes effective `consent_status` across all deadlines. If provider **issued a new upstream grant reference** (new-grant issuance), **retains the old `consent_id` and its history untouched**, inserts a **new `consent_id`** linked to the same stable `connection_id`, switches `active_consent_id`, and computes effective `consent_status` across all deadlines. |
| User cancels, `state` TTL expires, or pre-grant bank/provider error | `pending` -> `cancelled` / `expired` | **Initial link:** remains `unlinked`. **Existing grant:** prior `consent_status` is preserved (subject to any deadline lapse, expiry, or confirmed bank revocation that occurred while pending). |
| Expiry / `bank_revoked` occurs while attempt is `pending` | Grant updates normally; same-grant renewal attempt -> `invalidated` (if `bank_revoked` requires fresh grant) | Confirmed `bank_revoked` is never overwritten by a stale renewal attempt; reconnecting after confirmed revocation **always allocates a new `consent_id`** on `connection_id`. |
| User clicks **Disconnect** or deletes Erwin account while attempt is `pending` | **All pending attempts immediately -> `invalidated`** (with minimal encrypted references handed off to the isolated revoke workflow before account erasure) | Late or racing callbacks for invalidated attempts are **strictly rejected** and can **never** reactivate a disconnected link; if an upstream grant was minted concurrently, the isolated revoke workflow triggers immediate upstream revocation (§6.5). |

#### Authoritative Consent Grant Validity Transition Table

| From State | Allowed Next States | Trigger / Guard |
| :--- | :--- | :--- |
| `unlinked` | `active` | Initial `pending` SCA attempt succeeds via backend-only callback bound to `(attempt_id, connection_id)` and single-use `state`, and recomputation across all applicable deadlines confirms access is clear. *(Cancellation/timeout of an initial attempt leaves the connection `unlinked`.)* |
| `active` | `expiring_soon` | Current time enters the <= 14-day warning window before the earliest applicable deadline (`sca_due_at`, `reconfirmation_due_at`, or `consent_expires_at`). |
| `active` | `sca_required` | EU RTS Art. 10a `sca_due_at` elapses or bank/ASPSP requires fresh SCA (e.g., >90-day history request or fraud trigger) while the underlying consent grant has not expired. Syncs pause. |
| `active` | `reconfirmation_required` | UK SCA-RTS Art. 36(6) 90-day `reconfirmation_due_at` (provider-reported or locally derived from last qualifying consent/reconfirmation) elapses without user reconfirmation while the underlying grant remains valid. Access **must pause**. |
| `active` | `expired` | Actual underlying grant lifetime `consent_expires_at` elapses (or provider reports explicit grant expiry). |
| `active` | `bank_revoked` | Provider confirms revocation via signed revocation webhook or documented provider-specific revocation error code (never bare HTTP `401`/`403` alone). |
| `active` | `user_revoked` | User clicks **Disconnect** in Erwin (immediately invalidates any pending SCA attempts). |
| `expiring_soon` | `active`, `sca_required`, `reconfirmation_required` | UK 90-day TPP reconfirmation updates `reconfirmation_due_at` (where Art. 10A applies) or bound bank SCA updates `sca_due_at`; backend **atomically verifies** non-revoked status and **recomputes effective status from ALL deadlines** (enters `active` only if no other deadline is elapsed or within the warning window). |
| `expiring_soon` | `expired` | `consent_expires_at` elapses. |
| `expiring_soon` | `bank_revoked` | Confirmed provider revocation signal/webhook. |
| `expiring_soon` | `user_revoked` | User clicks **Disconnect** in Erwin (invalidates any pending SCA attempts). |
| `sca_required` | `active`, `expiring_soon`, `reconfirmation_required` | Bound bank SCA attempt succeeds, updates `sca_due_at` (only what bank SCA satisfied), verifies grant is non-revoked, and **recomputes status across ALL deadlines** (e.g., moves to `reconfirmation_required` if UK reconfirmation is still overdue; moves to `active` only when all deadlines are clear). **Sync retry is forbidden.** |
| `sca_required` | `expired` | `consent_expires_at` elapses while paused. |
| `sca_required` | `bank_revoked` | Confirmed provider revocation signal/webhook. |
| `sca_required` | `user_revoked` | User clicks **Disconnect** in Erwin (invalidates any pending SCA attempts). |
| `reconfirmation_required` | `active`, `expiring_soon`, `sca_required` | UK 90-day TPP reconfirmation updates `reconfirmation_due_at` (without clearing any active `sca_due_at` hold) or bound bank SCA completes; backend **atomically verifies** non-revoked status and **recomputes status across ALL deadlines** before permitting any AIS read. **Sync retry is forbidden.** |
| `reconfirmation_required` | `expired` | `consent_expires_at` elapses while paused. |
| `reconfirmation_required` | `bank_revoked` | Confirmed provider revocation signal/webhook. |
| `reconfirmation_required` | `user_revoked` | User clicks **Disconnect** in Erwin (invalidates any pending SCA attempts). |
| `expired` | `active` *(same-grant renewal only)* | Only when the provider explicitly renews/extends the **same `provider_consent_ref`** and all deadlines recompute clear. If the provider issues a **new upstream grant reference** on reconnect, this `expired` `consent_id` remains **immutable/terminal**, and a **new `consent_id`** is allocated on the same stable `connection_id`. **Sync retry is forbidden.** |
| `expired` | `user_revoked` | User clicks **Disconnect** in Erwin (invalidates any pending SCA attempts). |
| `bank_revoked` | `user_revoked` | User clicks **Disconnect** in Erwin to dismiss/clean up the revoked link. *(Reconnecting after confirmed `bank_revoked` **always allocates a new `consent_id`** on `connection_id` starting from `unlinked`, never mutating a revoked grant back to `active`.)* |
| `user_revoked` | *(none — terminal)* | Terminal state for this `consent_id`. All pending SCA attempts are invalidated; re-linking the same bank creates a brand-new consent record starting from `unlinked`. |

#### C. Sync Health State Machine (Orthogonal — Runs Only While Consent Is `active` or `expiring_soon`)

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

- **Hard invariant:** Sync execution is gated strictly on `consent_status IN ('active', 'expiring_soon')`. Whenever Consent Grant Validity transitions to `sca_required`, `reconfirmation_required`, `expired`, `bank_revoked`, or `user_revoked`, scheduled syncs stop immediately and any in-flight sync response is discarded.

### 5.2 90-Day Planning Baseline & Resilient Offline-First UX States

Even where EU banks honor the mandatory 180-day Article 10a SCA interval, Erwin uses **90 days strictly as a conservative UX planning baseline** (not as a universal consent expiry timer), reflecting UK 90-day TPP reconfirmation and common aggregator defaults while always driving actual reminders and paused states from each connection's deadlines (`sca_due_at`, `reconfirmation_due_at` — provider-reported or locally derived from the last qualifying consent/reconfirmation — and `consent_expires_at`). Bank connectivity is strictly an optional import feed — **Erwin's local ledger, budgets, savings, QR scanning, and CSV workflows must remain 100% functional regardless of bank connection or network state.**

| UX State | Underlying State(s) | Trigger | User-Facing Behavior in Erwin | Offline-First Impact |
| :--- | :--- | :--- | :--- | :--- |
| **Waiting for Bank Verification** | Consent `unlinked` + SCA attempt `pending` | Initial bank link started in OS browser; awaiting backend callback confirmation. | Non-blocking `"Waiting for bank verification"` indicator on the pending bank-link flow (distinct from `syncing`, because the connection is still `unlinked` with no active grant yet). | Zero blockage; user can add manual expenses, scan QRs, or browse budgets normally. |
| **Loading / Syncing** | Consent `active`/`expiring_soon` + Sync `syncing` | Active connection manual or scheduled sync in progress. | Non-blocking inline progress indicator on the Linked Accounts card with previous `last_synced_at`. | Zero blockage; user can add manual expenses, scan QRs, or browse budgets normally. |
| **Synced — New Transactions** | Consent `active`/`expiring_soon` + Sync `ok` | Sync succeeded and imported >= 1 new/updated transaction. | Subtle confirmation showing count of imported items and updated `last_synced_at`. | Full local ledger updated deterministically. |
| **Synced — Zero New Transactions (`empty_import`)** | Consent `active`/`expiring_soon` + Sync `empty_import` | Sync succeeded with valid consent, but bank returned zero new transactions since last cursor. | Calm neutral state: `"Up to date as of <last_synced_at> — no new transactions"` (distinct from unsupported country/bank and distinct from `sync_error`). | Full local ledger remains intact and editable. |
| **Offline / Stale Cached Data (`stale_offline`)** | Any consent state + Sync `stale_offline` | Device is offline or background sync has not completed within the expected freshness window. | Display locally cached ledger with a calm offline badge and prominent **`Last synced: <last_synced_at>`** timestamp (distinct from unsupported coverage and bank outages). | 100% of offline-first features remain usable. |
| **Unsupported Country / Bank** | Consent `unlinked` | User selects a non-EU Balkan country (`RS, BA, ME, MK, AL`) or an unsupported bank. | Honest, plain-language explanation that regulated Open Banking APIs are unavailable for that bank/country among supported providers, with direct CTAs to **Manual Entry**, **QR Receipt Scan**, and **CSV Import**. Never suggest workarounds or scraping tools. | Guides user seamlessly to Erwin's full offline-first toolset. |
| **Action Due Soon (`expiring_soon`)** | Consent `expiring_soon` | Within 14 days (and again at 3 days) of the earliest applicable deadline (`sca_due_at`, `reconfirmation_due_at`, or `consent_expires_at`). | Dismissible banner accurately stating whether **bank SCA verification**, **UK 90-day consent reconfirmation**, or **consent renewal** is due, showing the exact due date and a single CTA (in-app reconfirmation for eligible UK Art. 10A banks; OS-browser SCA otherwise). | Historical imported transactions remain intact locally. |
| **Paused — Verification / Reconfirmation Required (`sca_required`, `reconfirmation_required`)** | Consent `sca_required` or `reconfirmation_required` | `sca_due_at` elapsed / bank requested SCA, or UK 90-day `reconfirmation_due_at` elapsed while the underlying grant is not expired. | Accurate paused-state badge (`"Sync paused — bank verification required"` for `sca_required`, or `"Sync paused — reconfirm read-only access"` for `reconfirmation_required`, never falsely claiming the consent was revoked); one-tap **Verify with Bank** (starts bound SCA attempt) or **Reconfirm Access** (in-app UK Art. 10A reconfirmation without fresh bank SCA where supported) plus **Disconnect**. | Local data is never deleted automatically; sync resumes only after the required action succeeds. |
| **Expired / Bank-Revoked (`expired`, `bank_revoked`)** | Consent `expired` or `bank_revoked` | Actual underlying grant `consent_expires_at` elapsed or confirmed bank-side revocation. | Clear status badge distinguishing `"Sync paused — bank consent expired"` from `"Sync paused — access revoked at your bank"`, preserving all previously imported transactions; one-tap **Reconnect** (renews the same grant only if provider preserves the grant ref, or retains the old expired/revoked `consent_id` and allocates a new `consent_id` on the same stable `connection_id` when the provider issues a new grant) or **Disconnect** (`user_revoked`). | Local data is never deleted automatically on expiry or bank-side revocation. |
| **Rate-Limited (Art. 36(5)(b) vs. Endpoint `429`)** | Consent `active`/`expiring_soon` + Sync `ok`/`idle` | EU RTS Art. 36(5)(b) 4x/day unattended cap reached **or** provider/ASPSP API endpoint returns `HTTP 429`. | Display `"Up to date as of <last_synced_at> — next automatic check at <time>"` rather than a red error; backend suppresses redundant retries via backoff. | Zero impact on local features. |
| **Bank Outage / Sync Error (`sync_error`)** | Consent `active`/`expiring_soon` + Sync `sync_error` | ASPSP maintenance window or aggregator transient `5xx` / timeout. | Calm degraded-state notice attributing the delay to the bank's Open Banking API, showing `last_synced_at` and a rate-limited **Retry** option (never mutating a paused or invalid consent back to `active`). | Zero impact on local features. |

### 5.3 Cross-Platform OS-Browser SCA Handoff & Backend-Only Callback (WebViews Forbidden)

**Embedded WebViews (`WebView`, `WKWebView`, `InAppWebView`) are permanently forbidden for bank authentication and SCA.** Bank login pages, passkeys, and bank-app redirects require the operating system's trusted browser context so Erwin can never intercept bank credentials, cookies, or MFA inputs.

**Universal Backend-Only Callback Invariant (All 6 Platforms):**
- Every provider redirect/callback **must terminate exclusively at a backend-only HTTPS callback endpoint** (e.g., `https://api.<erwin-domain>/v1/open-banking/callback`).
- The backend validates the single-use `state`/nonce bound to the active `(attempt_id, connection_id, consent_id)` record, enforces **PKCE (`S256`)** for OAuth authorization-code flows or **pre-created server-side reference binding** for non-code requisition/consent flows (§6.3), and performs the **provider-specific exchange or server-side confirmation** (never trusting provider identifiers or status parameters from callback query strings).
- **Never** share the backend callback URL with mobile Android App Links / iOS Universal Links, and **never** pass provider authorization codes, tokens, or raw provider callback parameters to the Flutter client.
- After server-side validation completes, the backend signals completion to the client strictly via a **separate non-secret app/browser return link** (e.g., `https://app.<erwin-domain>/open-banking/return?status=complete`, carrying zero provider codes/tokens) and/or **authenticated client status polling**. Because a `consent_id` may not yet exist during an initial link or new-grant reconnect, **pre-grant / in-flight polling MUST be identified by `attempt_id` or stable `connection_id`** (`GET /v1/open-banking/attempts/{attempt_id}/status` or `GET /v1/open-banking/connections/{connection_id}/status`), with `GET /v1/open-banking/consents/{consent_id}/status` reserved for already-issued grants. UI state **must always be driven exclusively by the authenticated status endpoint**, never by the forgeable `status=` query parameter.

| Platform | Approved OS-Browser SCA Mechanism | Provider Callback (Backend-Only) | Client Completion Handoff (Zero Secrets/Codes) | Platform-Specific Notes |
| :--- | :--- | :--- | :--- | :--- |
| **Android** | **Chrome Custom Tabs** (system browser session). | `https://api.<erwin-domain>/v1/open-banking/callback` (never bound to Android App Links). | Backend redirects browser to a **separate** verified Android App Link (`https://app.<erwin-domain>/open-banking/return?status=...`) carrying no provider codes/tokens; app then fetches authoritative state via authenticated attempt/connection status polling (`GET /v1/open-banking/attempts/{attempt_id}/status` or `/connections/{connection_id}/status`, never trusting the `status=` query param). | Supports OS app-to-app handoff to native bank authenticator apps installed on the device. |
| **iOS** | **`ASWebAuthenticationSession`** (system Safari session). | `https://api.<erwin-domain>/v1/open-banking/callback` (never bound to Universal Links). | Backend redirects to a **separate** verified Universal Link (`https://app.<erwin-domain>/open-banking/return?status=...`) or ephemeral completion scheme carrying **only** a non-secret hint; app confirms authoritative state via authenticated attempt/connection status endpoint. | Supports native bank app Universal Link handoffs required by EU/UK banks. |
| **macOS** | **System default browser** (or `ASWebAuthenticationSession`). | `https://api.<erwin-domain>/v1/open-banking/callback`. | Backend renders a clean "Return to Erwin" completion page; desktop app polls authenticated `GET /v1/open-banking/attempts/{attempt_id}/status` (or `/connections/{connection_id}/status` — no secrets ever placed on loopback or custom URI schemes). | Works cleanly with sandboxed macOS builds and avoids custom URI hijacking. |
| **Windows** | **System default browser**. | `https://api.<erwin-domain>/v1/open-banking/callback`. | Backend completion page + authenticated status polling (`GET /v1/open-banking/attempts/{attempt_id}/status` or `/connections/{connection_id}/status`). | Per [`docs/cloud-setup.html`](../cloud-setup.html), if Firebase were chosen as the cloud provider, desktop Auth SDK support is uneven/beta; backend REST/proxy auth is mandatory. |
| **Linux** | **System default browser** (`xdg-open`). | `https://api.<erwin-domain>/v1/open-banking/callback`. | Backend completion page + authenticated status polling (`GET /v1/open-banking/attempts/{attempt_id}/status` or `/connections/{connection_id}/status`). | Per [`docs/cloud-setup.html`](../cloud-setup.html), official FlutterFire plugins are **not broadly supported on Linux**; Linux Open Banking must rely on Erwin's backend HTTPS API/proxy (or Supabase pure-Dart auth) rather than native mobile plugins. |
| **Web** | **Use top-level HTTPS navigation only** (never an `<iframe>`). If a popup is ever used, it must use `noopener,noreferrer` and complete via authenticated status polling, never `window.opener` messaging. | `https://api.<erwin-domain>/v1/open-banking/callback`. | Backend validates `state` and completes provider exchange/confirmation, then performs a top-level HTTPS redirect back to the allowlisted Erwin Web origin (`/open-banking/return`) where the authenticated Web client loads authoritative attempt/connection status from the backend API. | Enforce CSP `frame-ancestors 'none'` and strict origin validation to prevent clickjacking and CSRF. |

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
|  - Enforces atomic pre-call cost reservation     |
|    (Disconnect & revocation always exempt)       |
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

- **Callback `state`, PKCE (`S256`), Reference Binding & Webhook Hardening:**
  - Generate a cryptographically random, high-entropy `state` / nonce server-side bound to `(attempt_id, connection_id, consent_id, erwin_user_id, institution_id, provider, created_at)`.
  - Enforce a short TTL (e.g., 10 minutes), **single-use consumption** (replay immediately rejected), and a strict server-side redirect URI allowlist pointing exclusively to the backend callback endpoint.
  - **PKCE (`S256`) for OAuth authorization-code flows:** For any provider flow using an OAuth authorization code, the backend **must use PKCE with `S256`**, generating and storing `code_verifier` server-side bound to the same single-use `state` / `attempt_id` record and **never** exposing it to the client. Use OIDC `nonce` / ID-token validation where supported by the provider.
  - **Server-side reference binding for non-code flows:** For providers using requisition or consent-reference flows (no OAuth authorization code), the backend **must create the provider reference server-side before redirect**, store it bound to the `state` / `attempt_id` record, and confirm consent status at callback via a **server-side provider lookup of that stored reference** — never trusting provider identifiers or status parameters taken from callback query strings.
  - **Browser-leg initiator binding (evaluate at Gate 5):** To harden against consent-phishing links within the 10-minute TTL, evaluate launching SCA through a one-time backend launch ticket that sets an `HttpOnly; Secure; SameSite=Lax` cookie bound to `state` and verifies it at callback, with a documented fallback for app-to-app bank handoffs where browser cookie context may be lost.
  - **Webhook verification & replay protection:** Verify aggregator webhook cryptographic signatures (HMAC / asymmetric signature) **and** enforce timestamp tolerance plus persistent event-ID deduplication so replayed signed webhooks cannot re-trigger state transitions or notifications.
- **Currency-Safe Normalization & Deterministic Deduplication:**
  - Per [`docs/product-spec.md`](../product-spec.md) §4.1, convert all bank-supplied decimal amount strings into **exact integer minor units** paired with explicit **ISO-4217 currency codes** (never IEEE-754 floating-point math).
  - Deduplicate imported transactions deterministically using `(institution_id, account_external_id, transaction_external_id)` with a secondary booked-vs-pending reconciliation rule so a pending card hold that settles into a booked transaction does not create duplicate expenses in Erwin.

### 6.4 Stable Connection Record, 1:1 Consent Grants, SCA Attempts & Append-Only Lifecycle Event Log

Every user must be able to inspect their connections and consent history in Erwin's Settings / Linked Accounts screen. To keep bank connections stable across renewals while never overwriting historical grant records, the backend separates **(a) a stable bank connection record (`open_banking_connections`)**, **(b) 1:1 consent grant records (`open_banking_consents`)**, **(c) transient SCA attempt records (`open_banking_sca_attempts`)**, and **(d) an append-only consent lifecycle event log (`open_banking_consent_events`)** (subject to GDPR erasure rules in §6.5):

1. **Stable Bank Connection (`open_banking_connections`):**
   - Stores `(connection_id, erwin_user_id, provider, institution_id, institution_display_name, active_consent_id, sync_health, last_synced_at, created_at)` so local imported transaction provenance (`connection_id`) and UI account identity stay stable even when a provider issues a brand-new upstream grant (`consent_id`) on reconnect.

2. **1:1 Consent Grant Record (`open_banking_consents` — one row per upstream provider grant):**

| Field | Type / Constraint | Purpose |
| :--- | :--- | :--- |
| `consent_id` | UUID (internal, immutable 1:1 with one upstream grant) | Primary grant identifier; never reused for a different upstream grant. |
| `connection_id` | FK -> `open_banking_connections.connection_id` | Links historical and replacement grants to the same stable bank connection. |
| `provider_consent_ref` | Opaque provider reference (immutable once assigned) | Correlates this specific grant with the aggregator; **never overwritten** on new-grant issuance so historical events remain accurately attributed. |
| `provider` | Enum (licensed AISP identifier) | Transparently discloses which regulated AISP holds bank authorization. |
| `institution_id` | String + display name | Identifies the specific bank (`ASPSP`) granted access. |
| `scope` | Constant `AIS_READ_ONLY` | Proof that only read-only account information was requested. |
| `granted_at` | UTC ISO-8601 timestamp | When user completed SCA and granted this consent. |
| `sca_due_at` | UTC ISO-8601 timestamp (nullable) | Next EU Art. 10a / ASPSP bank SCA verification deadline (distinct from grant expiry). |
| `reconfirmation_due_at` | UTC ISO-8601 timestamp (nullable) | Next UK SCA-RTS Art. 36(6) 90-day TPP reconfirmation deadline (provider-reported or locally derived from last qualifying consent/reconfirmation; distinct from grant expiry). |
| `consent_expires_at` | UTC ISO-8601 timestamp (nullable) | Actual provider/bank consent grant expiry timestamp (drives `expired` state). |
| `renewal_mode` | Enum (`bank_sca` / `uk_tpp_reconfirm`) | Drives accurate renewal/reconfirmation UX copy and flow. |
| `consent_status` | Consent Grant Validity enum (§5.1A) | Authoritative grant state (`active`, `expiring_soon`, `sca_required`, `reconfirmation_required`, `expired`, `bank_revoked`, `user_revoked`). |
| `disconnected_at` | UTC ISO-8601 timestamp (nullable) | Timestamp of local disablement / user disconnect. |
| `upstream_revoked_at` | UTC ISO-8601 timestamp (nullable) | Timestamp when aggregator confirmed upstream revocation (distinct from `disconnected_at`). |
| `revocation_status` | Enum (`none` / `pending` / `confirmed` / `unconfirmed`) | Tracks whether upstream revocation succeeded or exhausted bounded retries (`unconfirmed`). |

3. **Transient SCA Attempts (`open_banking_sca_attempts` — separate from grant validity):**
   - Stores `(attempt_id, connection_id, consent_id, erwin_user_id, attempt_type, state_hash, pkce_verifier_enc_or_provider_ref, attempt_status, expires_at)` so pending SCA attempts never overwrite existing grant status, can resolve cleanly to either same-grant renewal or new-grant allocation on `connection_id`, and can be atomically invalidated on Disconnect or account deletion.

4. **Append-Only Consent Lifecycle Event Log (`open_banking_consent_events` — immutable rows):**
   - Appends an immutable timestamped row for every state transition (`created`, `sca_attempt_started`, `sca_completed`, `reconfirmed`, `sca_required`, `reconfirmation_required`, `sync_succeeded`, `disconnect_requested`, `upstream_revoked`, `revocation_unconfirmed`, `bank_revoked`, `expired`, `superseded_by_new_grant`), recording `(event_id, connection_id, consent_id, event_type, occurred_at, actor_type, provider_reason_code)` with zero IBANs or transaction PII. Because each upstream grant has its own `consent_id`, historical events for an expired grant are never conflated with a replacement grant.

### 6.5 End-to-End Disconnect, Upstream Revocation & Deletion Flow

1. **User-Initiated Disconnect in Erwin (`POST /v1/open-banking/consents/{consent_id}/disconnect`):**
   - **Immediate local disablement, attempt invalidation & in-flight discard:** Backend immediately transitions `consent_status = user_revoked` (recording `disconnected_at`, setting `revocation_status = pending`, and appending `disconnect_requested`), **immediately invalidates all pending SCA attempts** for that connection (so a late or racing callback can never reactivate it), stops scheduling new syncs, cancels active sync workers, and **discards any in-flight sync results** so a racing job cannot persist transactions after Disconnect.
   - **Purge read tokens & isolate upstream revoke retries:** Backend immediately destroys all stored read-access / refresh tokens used to fetch balances or transactions. To support reliable idempotent upstream revocation if the aggregator/bank is temporarily unreachable, the backend retains **only the minimal revoke reference** (`consent_id` / `requisition_id`) until upstream revocation is confirmed (recording `upstream_revoked_at`, setting `revocation_status = confirmed`, and appending `upstream_revoked`) or bounded retries exhaust. **Important isolation distinction:** because some providers authenticate with an account-wide server secret rather than a scoped revoke-only credential, **where the vendor does not issue a true scoped revoke-only credential, isolation MUST be enforced backend-side**: (a) the revoke retry worker runs under a separate service identity restricted solely to the vendor's delete/revoke endpoints, and (b) all read and sync paths hard-reject any `consent_id` where `consent_status = user_revoked` or `disconnected_at IS NOT NULL`. Gate 3 must record whether the chosen vendor offers true scoped revoke credentials or relies on backend-enforced isolation.
   - **Explicit `revocation_unconfirmed` outcome & user fallback:** If bounded upstream revoke retries exhaust without provider confirmation, the backend **must NOT silently purge the reference and imply completion**. Instead, it records **`revocation_status = unconfirmed`** (appending `revocation_unconfirmed`), purges the backend reference after the bounded retry window, and **surfaces an explicit user-facing notice** (`"Disconnected in Erwin — bank revocation could not be confirmed automatically"`) with clear guidance to revoke Erwin / the licensed AISP directly in their bank app or provider permission portal as a fallback.
   - **Local & server data cleanup:** Backend immediately deletes any **server-side synced copies or normalization caches** for that connection. On the client, Erwin prompts the user with an explicit choice for **already-imported local transactions**: **Keep imported transactions in local ledger** (default for personal finance continuity) or **Delete all local transactions imported from this connection** (connection-scoped deletion via `consent_id` / `connection_id` provenance tag).
2. **Bank-Side Revocation (Bank App / Permission Dashboard):**
   - **Never infer permanent `bank_revoked` from a bare HTTP `401`/`403` alone** (which can reflect transient aggregator token refresh failure, server credential rotation, or temporary ASPSP errors).
   - Transition to `bank_revoked` **only** after verifying a **signed provider revocation webhook** (with timestamp tolerance & event-ID deduplication) or a **documented provider-specific consent-revoked error code**.
   - Upon confirmed bank revocation, backend immediately stops scheduled syncs, invalidates any stale renewal attempts for that grant, discards in-flight results, purges stored read tokens, records `bank_revoked` in the consent record and event log, and surfaces a calm status notice in Erwin without deleting local ledger entries. Reconnecting after confirmed `bank_revoked` always creates a **fresh grant**.
3. **Full Erwin Account Deletion (aligned with `#40`):**
   - **Pre-erasure handoff of minimal encrypted revoke references:** Before erasing the user's `open_banking_connections`, `open_banking_consents`, and `open_banking_sca_attempts` rows, the backend immediately invalidates all pending SCA attempts and **hands off only the minimal encrypted revoke references for every potentially live upstream grant** (`active`, `expiring_soon`, `sca_required`, `reconfirmation_required`) **AND every outstanding SCA attempt** to the isolated, bounded revoke workflow (not tied to an active Erwin user account).
   - **Late provider completion without reactivation & bounded purge:** The isolated revoke workflow revokes all handed-off grants immediately and handles any late/concurrent provider completion of a handed-off attempt by revoking the newly minted upstream grant **without** ever reactivating a connection or storing financial data. Each handed-off encrypted reference is purged automatically as soon as upstream revocation is confirmed or the bounded retry window expires.
   - **User-facing fallback at deletion time:** Because logging an unconfirmed result is invisible once the user's account is gone, whenever upstream revocation is still pending or `revocation_unconfirmed` at the time the user confirms account deletion, Erwin **displays clear, immediate instructions during the deletion confirmation flow** telling the user how to verify or revoke Erwin / the licensed AISP directly in their bank app or provider permission portal.
   - **GDPR Article 17 erasure:** Once handoff is durable, the backend purges all encrypted read tokens and server-side synced copies/caches, and erases user-identifiable connection/consent metadata, SCA attempt records, and lifecycle event logs per GDPR Article 17 — retaining only strictly legally mandated or irreversibly anonymized security/audit records if required by Gate 2 legal sign-off.

### 6.6 GDPR Data Minimization & Telemetry Scrubbing

- **Minimal AIS Scopes:** Request only the minimum read-only scopes required (`accounts`, `balances`, `transactions`). Do **not** request identity/KYC documents, standing orders, direct debits, or beneficiary lists unless explicitly justified and separately consented.
- **Ephemeral Server Pass-Through:** Normalize raw bank payloads into Erwin's minimal transaction schema (date, minor-unit amount, currency, merchant/description, status, external ID) and avoid retaining raw unredacted bank JSON dumps on the server beyond short-lived sync processing.
- **PII, Secret & Token Log Scrubbing:** Backend structured logs, crash reports, and analytics must **never** record IBANs, full account numbers, counterparty names, transaction descriptions, `Authorization` headers, Erwin JWTs, aggregator access/refresh tokens, provider requisition/consent references, OAuth codes, `state` tokens, PKCE verifiers, or raw aggregator HTTP bodies. Mask account identifiers to last 4 characters only when displaying to the authenticated owner.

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
- **Gate 3 — Vendor Selection, Coverage Verification & Hard Spend Cap:** Owners select **one** licensed aggregator from Section 4, verify live per-connection pricing, monthly minimums, exact bank institution coverage in target countries (`HR, SI, BG, RO, GR`, UK, etc.), API endpoint quotas, exact contracting regulated AISP entity(ies) per jurisdiction, and **whether the vendor offers true scoped revoke-only credentials or relies on §6.5's backend-enforced isolation** directly with vendor sales, execute the AIS-only commercial contract, and enforce a **true hard spend cap**:
  - Where per-operation costs can be bounded in-application, enforce **atomic pre-call cost reservation** in the backend proxy before admitting each billable operation (reserving the operation's worst-case cost against the remaining monthly budget ledger while also accounting for fixed/recurring monthly platform or per-active-connection charges, preventing concurrent requests or a large charge from overshooting the ceiling);
  - Where per-call or recurring costs cannot be bounded in-application, require a **binding vendor/contractual hard spend cap** (explicitly distinct from passive cloud billing alerts, which [`docs/cloud-setup.html`](../cloud-setup.html) warns are **not** a hard spend cap);
  - **Revocation safety reconciled with the hard spend ceiling:** **Disconnect and upstream revocation calls must remain callable even when ordinary spend is capped.** To prevent potentially billable revocation calls from either overshooting the stated hard cap or being blocked by a vendor cap, Gate 3 must enforce one of two strict designs: **(a)** contractually/technically require **non-billable revocation** from the vendor, **or (b)** **pre-reserve each connection's bounded worst-case revocation cost inside a dedicated revocation reserve within the hard total ceiling before admitting the connection** — ensuring revocation always succeeds after ordinary sync/link spend hits its cap while total spend never exceeds the hard ceiling.
- **Gate 4 — Cloud & Backend Proxy Prerequisites + Readiness Handoff:** Merge prerequisite issues [`#14`](https://github.com/K0V4C/Erwin/issues/14), [`#40`](https://github.com/K0V4C/Erwin/issues/40) (Cloud Auth), and [`#22`](https://github.com/K0V4C/Erwin/issues/22) (Expenses), complete the **Non-Secret Readiness Handoff** in [`docs/cloud-setup.html#readiness-handoff`](../cloud-setup.html#readiness-handoff), and **post the completed non-secret readiness handoff directly as a comment on [`#45`](https://github.com/K0V4C/Erwin/issues/45)** confirming:
  - Backend proxy runtime (server-side Edge Functions / Cloud Functions / API service) and secret vault;
  - Encrypted server-side token store with KMS key rotation;
  - Deny-by-default RLS / Firestore Security Rules verified via two-user isolation tests;
  - Backend-only HTTPS callback URL and separate non-secret per-platform return URLs across supported targets (noting desktop/Linux SDK caveats).
- **Gate 5 — Security Sign-Off & Issue Unblocking:** Owners confirm AIS-only scope lock (PISP contractually and technically disabled), verify **PKCE (`S256`) / server-side reference binding** (§6.3), evaluate browser-leg initiator binding (one-time launch ticket + `HttpOnly; Secure; SameSite=Lax` cookie with app-to-app fallback), approve the separated consent/attempt/sync state machines, lifecycle event log, and end-to-end disconnect/revocation/deletion contract (§5.1, §6.4–§6.5), assign an operational key-rotation owner, confirm the non-secret readiness handoff is posted on [`#45`](https://github.com/K0V4C/Erwin/issues/45), and only then remove `factory:needs-info`, `blocked:cloud`, `blocked:dependency`, and `blocked:research` from [`#45`](https://github.com/K0V4C/Erwin/issues/45).

### Honest Feasibility Recommendation

**Defer [`#45`](https://github.com/K0V4C/Erwin/issues/45) until after Phase 5 (offline-first core) and [`#40`](https://github.com/K0V4C/Erwin/issues/40) (Cloud Auth) are complete.** For Erwin's initial Balkan and offline-first audience, manual entry ([`#22`](https://github.com/K0V4C/Erwin/issues/22)), Serbian & Balkan QR receipt/payment scanning ([`#28`](https://github.com/K0V4C/Erwin/issues/28), [`#29`](https://github.com/K0V4C/Erwin/issues/29)), and bank CSV import ([`#37`](https://github.com/K0V4C/Erwin/issues/37)) deliver universal coverage across **both** EU and non-EU Balkan countries at zero recurring aggregator cost and with **no new Open Banking licensing burden** (ordinary privacy/GDPR obligations still apply). When EU/UK user adoption justifies recurring vendor and legal/agency costs, benchmark **GoCardless Bank Account Data** (architecturally AIS-only; EEA PSD2 scope documented; confirm product-specific contracting AISP entities at Gates 2–3) alongside **Salt Edge** (strictly locked to regulated PSD2/UK-OB AIS connectors), **Tink**, **Yapily**, and **Plaid** against live bank lists, PFM agency requirements, and commercial quotes at Gates 2–3.

### Primary Sources (Verified `2026-12-12`)

- **Regulatory & Legislative Sources:**
  - EU PSD2 — Directive (EU) 2015/2366 (Articles 7, 28 & 33 on capital, EEA passporting & AISP registration; EUR-Lex): <https://eur-lex.europa.eu/eli/dir/2015/2366/oj/eng>
  - EBA RTS on SCA & CSC — Commission Delegated Regulation (EU) 2018/389 (Articles 31 & 33 on access-interface options and contingency fallback; Article 36(5)(b) unattended access cap; EUR-Lex): <https://eur-lex.europa.eu/eli/reg_del/2018/389/oj/eng>
  - EU RTS Mandatory 180-Day AISP SCA Exemption Amendment — Commission Delegated Regulation (EU) 2022/2360 (Article 10a; EUR-Lex): <https://eur-lex.europa.eu/eli/reg_del/2022/2360/oj/eng>
  - EU PSD3 / PSR Legislative Status (provisional agreement Nov 2025, Council first-reading position Oct 2026, EP plenary vote Dec 2026):
    - European Parliament Legislative Train Schedule (`2026-11-20`): <https://www.europarl.europa.eu/legislative-train/spotlight-JD%2023-24/file-payment-services-and-electronic-money-services-(directive)>
    - European Parliament Research Service (EPRS, `2026-12-07`, `EPRS_ATA(2026)799344`): <https://research.europarl.europa.eu/EPRS_ATA(2026)799344>
  - UK Payment Services Regulations 2017 (`SI 2017/752`, Part 2 **Regulations 17–19** — Reg. 17 registration application & Reg. 18 registration conditions including PII with no initial capital minimum): <https://www.legislation.gov.uk/uksi/2017/752/regulation/17> and <https://www.legislation.gov.uk/uksi/2017/752/regulation/18>
  - UK FCA Strong Customer Authentication & PS21/19 (UK SCA-RTS Articles 10A & 36(6) 90-day reconfirmation): <https://www.fca.org.uk/firms/strong-customer-authentication>
  - World Bank — Western Balkans SEPA Accession Overview (`2026-03-25`, illustrating SEPA transfer scope vs. EU PSD2): <https://www.worldbank.org/en/news/feature/2026/03/25/cheaper-and-faster-payments-sepa-opens-new-horizons-for-the-western-balkans>
- **Licensed Aggregator Official Documentation & Legal Disclosures:**
  - GoCardless Bank Account Data Overview & Endpoints (canonical developer docs): <https://docs.gocardless.com/docs/bank-account-data> and <https://docs.gocardless.com/docs/bank-account-data/endpoints>
  - Tink (Visa) Legal FAQ (SFSA/BaFin/FCA entity registrations) & Consent Management Docs: <https://tink.com/legal/faq/> and <https://docs.tink.com/resources/transactions/managing-consents>
  - Salt Edge UK Delegated AIS Terms (FCA `FRN: 822499` & UK agency model) & Partner Terms: <https://www.saltedge.com/legal/delegated_ais_uk_terms> and <https://www.saltedge.com/legal/partner_terms_of_use>
  - Yapily Connect Overview & AIS UX Guidelines (Yapily Connect Ltd UK FCA agency rule & Yapily Connect UAB EEA rules): <https://docs.yapily.com/tools-and-services/yapily-connect/overview> and <https://docs.yapily.com/tools-and-services/yapily-connect/yapilyconnect-ux-ais-guidelines>
  - Plaid Europe Legal Disclosures (`Plaid Financial Limited` FCA `FRN: 804718`; `Plaid B.V.` DNB `R179714`), Sandbox Docs & European Coverage Docs: <https://plaid.com/en-gb/>, <https://plaid.com/docs/sandbox/>, and <https://plaid.com/docs/institutions/europe/>
- **Erwin Internal Specifications:**
  - Product Specification: [`docs/product-spec.md`](../product-spec.md)
  - Phased Roadmap Index: [`docs/roadmap.md`](../roadmap.md)
  - Provider-Neutral Cloud Setup Guide & Readiness Handoff: [`docs/cloud-setup.html`](../cloud-setup.html) ([`#readiness-handoff`](../cloud-setup.html#readiness-handoff))
