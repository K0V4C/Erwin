# Erwin Security Baseline & Ongoing Audit Policy

- **Status:** Canonical Security Policy (Active Repo/Factory Controls + Target Runtime Policy)
- **Ongoing Tracker:** `Related: #74` (kept open permanently for periodic audits and findings)
- **Cross-References:** [`docs/product-spec.md`](product-spec.md) · [`docs/roadmap.md`](roadmap.md) · [`docs/cloud-setup.html`](cloud-setup.html) · [`docs/ci.md`](ci.md) · [`docs/research/post-quantum-cloud-security.md`](research/post-quantum-cloud-security.md) · [`docs/research/qr-receipt-payment-standards.md`](research/qr-receipt-payment-standards.md) · [`docs/research/open-banking-feasibility.md`](research/open-banking-feasibility.md) · [`.agents/conventions.md`](../.agents/conventions.md) · [`.github/agents/reviewer-security.md`](../.github/agents/reviewer-security.md)

> **Current Application & Cloud Status:** The Flutter app under `app/` (`app/lib/app.dart`, `app/lib/core/theme/app_theme.dart`, `app/lib/features/catalog/component_catalog_screen.dart`) is currently a **theme and component-catalog scaffold only**. Cloud provider selection, provisioning, and cloud SDKs remain **blocked** pending explicit owner confirmation via [`docs/cloud-setup.html`](cloud-setup.html). All database, authentication, cryptography, and cloud controls in Sections 1–3 are **Target Policy — Not Yet Implemented** unless explicitly marked `Active Now` in Section 5.

---

## 1. Attack Resilience Baseline (Common & Uncommon Attacks)

All future local storage, parser, network, authentication, and cloud-contract implementations across Erwin's 5 native targets (`android`, `ios`, `macos`, `linux`, `windows`) and `web` **MUST** enforce the following controls.

### 1.1 SQL Injection (SQLi)
- Use strict parameterized queries / prepared statements for all database access (`#19`, `#41`, `#72`); **zero** string concatenation or interpolation into SQL statements.
- Validate any dynamic SQL identifier (`ORDER BY`, column/table names, sort direction) strictly against a static allowlist.

### 1.2 Injection, Parsing & File-Boundary Attacks
- **CSV formula injection (`#37`, `#38`):** Neutralize exported/imported spreadsheet cells starting with `=`, `+`, `-`, `@`, `\t`, or `\r` (including after leading whitespace) and enforce RFC 4180 field/row bounds.
- **XSS / HTML / script injection:** Treat all user, receipt, CSV, and remote strings as plain text; never interpolate untrusted text into HTML, JavaScript, or WebView contexts.
- **Malformed JSON, QR & deep-link hardening (`#28`, `#29`):** Enforce pre-parser size caps (such as the 4096-byte QR limit in [`docs/research/qr-receipt-payment-standards.md`](research/qr-receipt-payment-standards.md)), strict URI scheme/host allowlists, ReDoS-safe parsing, and mandatory review-before-save with **zero** automatic payment execution.
- **Path traversal, symlinks & file clobbering (`#19`, `#21`, `#37`, `#38`):** Canonicalize paths and verify containment within the permitted root; reject `..`, symlinks/reparse points, and reserved Windows device names; use atomic temp-file + rename writes; respect OS storage sandboxes (Android SAF, iOS security-scoped bookmarks, macOS/Linux/Windows desktop sandboxes).
- **Untrusted input bounds:** Enforce explicit limits on payload size, nesting depth, batch count, request rate, and parser/network timeouts.

### 1.3 Auth, Access Control & Protocol Attacks
- **Broken access control / IDOR (`#40`–`#45`, `#72`):** Enforce deny-by-default server-side per-user and per-tenant authorization on every query and mutation.
- **CSRF, OAuth & SSRF (`#40`, `#44`, `#45`, `#72`):** Enforce CSRF defenses, OAuth PKCE with cryptographic `state` validation, and backend SSRF blocking of private, loopback, link-local, and cloud-metadata IP ranges.
- **Replay & tampering (`#40`–`#42`):** Bind record and version context in AEAD Additional Authenticated Data (AAD), enforce single-use tokens/nonces, and reject protocol or key-epoch downgrades.
- **Brute-force, credential stuffing & timing attacks:** Apply rate limiting, backoff/lockout, anti-enumeration responses, and constant-time comparison for all secrets, password hashes, and tokens.
- **Session hijacking & fixation:** Generate tokens with a CSPRNG, rotate sessions on authentication/privilege changes, store tokens in native OS keystores (never plaintext preferences), and support immediate server-side revocation.

### 1.4 Dependency, Supply-Chain & Logging Hygiene
- **Vetted dependencies & zero custom crypto:** Add only actively maintained, vetted packages; never implement custom cryptographic primitives or protocols.
- **CI & repo supply chain:** Keep CI actions pinned to 40-char commit SHAs with least-privilege permissions ([`docs/ci.md`](ci.md)), enforce `@K0V4C`/`@TeodorDjelic` owner-only auto-merge, validate prompts with `./factory/bin/prompt-guard`, and keep user design references strictly local-only in gitignored `/.local/design-references/`.
- **Redaction hygiene:** Strictly redact secrets, passwords, tokens, recovery keys, PII, and financial data from logs, crash reports, and error messages; **zero** `print()` statements in application code ([`.agents/conventions.md`](../.agents/conventions.md)).

---

## 2. Zero-Knowledge & Operator-Unreadable Storage *(Target Policy — Not Yet Implemented)*

Cloud account and sync architectures (`#40`, `#41`, `#42`, `#72`) must ensure that **neither `@K0V4C`, `@TeodorDjelic`, nor any cloud operator or DBA can ever read user financial data or obtain any user's password**.

### 2.1 Salted Unretrievable Password Hashing
- Never store plaintext or reversibly encrypted passwords.
- Hash passwords with memory-hard salted **Argon2id** (`RFC 9106`) using a unique per-user CSPRNG salt (>= 16 bytes), versioned cost parameters, and constant-time verification. Use vetted `scrypt` only where Argon2id is unavailable.

### 2.2 Client-Side AEAD Financial Data Encryption
- Encrypt sensitive synced financial payloads client-side with 256-bit AEAD: **`XChaCha20-Poly1305` preferred** for offline-first multi-device writes; **`AES-256-GCM`** only where strict `(key, nonce)` uniqueness is guaranteed across devices, edits, retries, and restores.
- Derive domain-separated subkeys with **`HKDF` (`RFC 5869`)**, enforce unique nonces/salts, and wrap ciphertexts in crypto-agile versioned envelopes with AAD binding (record ID, format version, algorithm ID, `key_id`).
- **Explicit trust-boundary caveats (aligned with [`docs/research/post-quantum-cloud-security.md`](research/post-quantum-cloud-security.md), `#15`):**
  - *Metadata:* Routing and RLS metadata (`budget_id`, member UIDs, timestamps, payload sizes) remains visible to the server for access control and delta sync.
  - *Passphrase entropy:* `Argon2id` slows offline brute-force guessing on a leaked vault but does not turn a weak passphrase into 256 bits of entropy; randomly generated 256-bit vault/recovery keys are required for full-entropy protection.
  - *Web delivery boundary:* On `web`, a compromised host serving the JS/WASM bundle can tamper with client code handling keys; client-side E2EE assumes trusted client delivery.
  - *No false PQ claims:* Never claim classical TLS or classically wrapped keys are post-quantum; follow `#15` phased criteria.

### 2.3 Database & Transport Security Best Practices
- Enforce parameterized queries, strong per-record salting/nonces, key separation and rotation (`key_id`/epoch), least-privilege DB roles, and deny-by-default RLS or Security Rules.
- Require **TLS 1.3+** on all network transport (with empirical `X25519MLKEM768` verification per `#15` once cloud endpoints exist).
- Keep app-side cloud service interfaces provider-neutral and Azure-ready (`#72`) without provisioning cloud infrastructure or adding cloud SDKs before owner sign-off ([`docs/cloud-setup.html`](cloud-setup.html)).

---

## 3. Secure Password Reset & Email Change Flows *(Target Policy — Not Yet Implemented)*

### 3.1 Secure Password Reset & Zero-Knowledge Key Recovery (`#40`, `#72`)
- Issue high-entropy CSPRNG, single-use, short-lived reset tokens stored **only as cryptographic hashes** and verified in constant time.
- Rate-limit requests with anti-enumeration responses; consume tokens atomically, invalidate prior reset tokens, and **revoke all active sessions** upon reset.
- Pair password reset with user-held zero-knowledge key recovery (e.g., a high-entropy **Recovery Key** that re-wraps the user's Data Encryption Key on reset). Provide clear UX warnings if the recovery key is lost plus an explicit cloud-vault re-provisioning option — **never** escrow plaintext keys to operators.

### 3.2 Secure Email Change (`#40`, `#72`)
- Require fresh re-authentication before initiating an email change.
- Verify ownership of the **new** email via a CSPRNG, single-use, short-lived **hashed** token (rate-limited, constant-time verify).
- Send an immediate security notification and revocation alert to the **old** email address.
- Apply the email update atomically after verification, cleanly refresh/revoke active sessions without exposing plaintext financial data, and decouple KDF salts and `key_id` identifiers from mutable email addresses.

---

## 4. Periodic Security Audits, Reviewer Alignment & Regression Testing

### 4.1 Audit Cadence
1. **Per-PR (`surface:security`):** Every PR touching security boundaries runs `reviewer-security` alongside the mandatory 3-model parallel review panel.
2. **Phase-boundary & pre-release:** Conduct a targeted security audit at the end of Phases 2, 4, 5, and 7, plus a mandatory pre-release audit before shipping.
3. **Monthly / dependency-change hygiene:** Run `./factory/checks.sh`, dependency advisory/outdated checks, and `./factory/bin/prompt-guard --full`.

### 4.2 Audit Logging & Release Gate
- Post each audit summary and finding (severity, module, exploit scenario, remediation link) as a comment on Issue `#74`.
- Open dedicated child issues for remediation so `#74` remains open as the ongoing security tracker.
- **Release gate:** Unresolved `Critical` or `High` findings block release.

### 4.3 Alignment with `reviewer-security`

| `.github/agents/reviewer-security.md` Checklist Item | Mapped `#74` Policy Controls |
| :--- | :--- |
| No hardcoded secrets, API keys, tokens, or credentials | §1.4 (redaction, supply chain), §2.1, §2.3 |
| Input validation and safe parsing at all external boundaries (user input, deep links, JSON, network responses, local storage) | §1.1 (SQLi), §1.2 (CSV, XSS, JSON/QR/deep-links, bounds) |
| Safe handling of authentication, authorization, session tokens, and sensitive data (no leaking secrets in logs/errors) | §1.3 (IDOR, CSRF/SSRF, replay, rate-limit, sessions), §1.4 (redaction), §2, §3 |
| Safe URL launching, WebView/platform-channel usage, and file path handling (no path traversal or injection) | §1.2 (XSS/WebView, POSIX/Windows path/symlink/clobber safety), §1.3 (SSRF/URI allowlists) |
| Dependencies added (if any) are justified and from trusted sources | §1.4 (vetted deps, zero custom crypto, SHA-pinned CI), §4.1 (dependency hygiene) |

### 4.4 Separate-File Security Regression Tests (`app/test/`)
- Every code PR touching SQL, file paths, CSV, QR, deep links, auth, cryptography, or network boundaries **MUST** add behavioral security regression tests in **separate test files** under `app/test/` (e.g., `app/test/security/<module>_security_test.dart` or `app/test/features/<feature>/<module>_security_test.dart`).
- Tests must exercise real exploit payloads (SQLi, formula injection, path traversal, malformed QR/JSON, token reuse/expiry, IDOR) and pass `./factory/bin/verify-test-diff` (fail on `main`, pass on branch) — never source-grepping tests.

---

## 5. Implementation Status Matrix

| Control Area | Status | Tracked Issues |
| :--- | :--- | :--- |
| Repo CI SHA-pinning, least-privilege workflows, `./factory/checks.sh`, `./factory/bin/prompt-guard`, owner-only auto-merge, `/.local/design-references/` exclusion | **Active Now** *(Repo / Factory Controls)* | `#8`, `#71`, `#74` |
| Threat models & research baselines (Post-Quantum, QR standards, Open Banking) | **Active Now** *(Research Docs)* | `#11`, `#14`, `#15` |
| Local DB SQLi parameterization, atomic writes, POSIX/Windows path & symlink containment | **Target Policy — Not Yet Implemented** | `#19`, `#21` |
| QR/deep-link bounds (4096-byte cap, scheme allowlist, review-before-save, zero auto-pay) | **Target Policy — Not Yet Implemented** | `#28`, `#29` |
| CSV formula-injection neutralization, RFC 4180 bounds & atomic export/import | **Target Policy — Not Yet Implemented** | `#37`, `#38` |
| Cloud auth: Argon2id hashing, rate limiting, sessions, secure password reset & email change | **Target Policy — Not Yet Implemented** *(Cloud-Blocked)* | `#40`, `#72` |
| Zero-knowledge client-side AEAD sync, HKDF/AAD envelopes, TLS 1.3+, deny-by-default RLS & shared-budget authz | **Target Policy — Not Yet Implemented** *(Cloud-Blocked)* | `#41`, `#42`, `#72` |
| Cloud push, market-data proxy & consented read-only Open Banking SSRF/authz controls | **Target Policy — Not Yet Implemented** *(Cloud-Blocked)* | `#43`, `#44`, `#45`, `#72` |
| Periodic security audits & `#74` findings log | **Active Now** *(Ongoing Process)* | `#74` |
