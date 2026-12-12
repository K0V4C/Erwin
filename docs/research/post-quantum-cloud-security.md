# Post-Quantum Cloud Security Threat Model & Standardized Algorithm Feasibility

- **Status:** Research Only (Advisory — zero runtime or `pubspec.yaml` changes)
- **Cloud Status:** Blocked pending explicit owner provider confirmation ([`docs/cloud-setup.html`](../cloud-setup.html))
- **Snapshot Date:** `2026-12-12` (separates immutable cryptographic properties from provider/OS/library status as of this date)
- **Related Docs:** [`docs/product-spec.md`](../product-spec.md) (§§1, 3, 4.11, 4.14–4.15, 6) · [`docs/roadmap.md`](../roadmap.md) (`#15`, `#35`, `#40`–`#45`) · [`docs/ci.md`](../ci.md)

## 1. Executive Summary

Erwin is an **offline-first personal-finance app** across **6 platforms** (`Android`, `iOS`, `macOS`, `Linux`, `Windows`, `Web`). Optional cloud features (`#40`–`#45`) remain blocked until the owner selects a provider (Supabase or Firebase). Before any cloud SDK or encryption code is written, this document establishes an honest post-quantum (PQ) threat model and engineering feasibility baseline:

1. **No custom cryptography, no false PQ claims:** Erwin must never invent cryptographic primitives, hybrid combiners, or custom group E2EE protocols, and must never claim standard provider TLS or classical E2EE is post-quantum.
2. **Symmetric 256-bit E2EE with a randomly generated vault key is the highest-leverage PQ defense for single-user vaults:** A client-side 256-bit AEAD vault (`XChaCha20-Poly1305` preferred, or `AES-256-GCM` with strict nonce uniqueness) keyed by a **randomly generated 256-bit vault key** (with domain-separated subkeys via `HKDF`, ideally via a vetted high-level AEAD/envelope API) is already quantum-resilient against Harvest-Now-Decrypt-Later (HNDL) and **cloud storage/API compromise (assuming trusted client delivery)** — **without** introducing PQ KEM FFI/WASM complexity — **provided the vault key reaches each device over a non-asymmetric channel** (such as manual recovery-key entry or a local optical QR carrying the key or a high-entropy symmetric transfer secret directly; any server-relayed classical ECDH pairing is HNDL-vulnerable and moves the design into Phase C). A user-chosen passphrase stretched with `Argon2id` slows brute-force guessing but does **not** confer 256 bits of entropy against offline guessing on a copied vault, and on **Web** a provider that also controls the served JS/WASM bundle can modify client code handling vault secrets.
3. **Asymmetric PQ KEMs (`FIPS 203` `ML-KEM-768`) matter specifically where public-key key exchange or key wrapping occurs:** Client-to-edge TLS 1.3 (`X25519MLKEM768`, `RFC 10024`) protects in-transit HNDL against passive network observers (not against a compromised cloud provider), while application-layer hybrid KEMs are needed only if Erwin later implements zero-knowledge multi-user shared-budget E2EE (`#42`) or asymmetrically wrapped multi-device keys using a finalized, independently audited protocol.
4. **Verdict — No-Go for speculative PQC now; Phased / Conditional-Go for Phase 7:** Defer PQ KEM libraries until after cloud provider confirmation, prioritize transport verification + deny-by-default RLS/Security Rules + crypto-agile envelopes first (Phase A), optionally add symmetric 256-bit single-user E2EE second (Phase B), and gate hybrid PQ asymmetric/group E2EE on explicit architectural criteria (Phase C).

---

## 2. Hard Security Guardrails & Anti-Snake-Oil Policy

These rules are non-negotiable for all future cloud and security issues (`#40`–`#45`):

| Rule | Explicitly Prohibited | Required Standard Practice |
| :--- | :--- | :--- |
| **Zero Custom Cryptography** | Designing custom ciphers, AEAD modes, hybrid KEM combiners, KDF constructions, ad-hoc `X25519` + `ML-KEM` pairings, or custom multi-user group key protocols. | Separate **(a) deployed, vetted transport interoperability & allowed symmetric/KDF primitives** (`RFC 10024` hybrid TLS 1.3; finalized `AES-256-GCM`, `HKDF`, `Argon2id`; widely deployed `XChaCha20-Poly1305`) from **(b) new application-layer asymmetric/group E2EE protocols (Phase C)**, which require finalized, independently audited wrapping/group specifications and libraries. |
| **No False TLS PQ Claims** | Claiming standard classical provider TLS (ECDHE/RSA) is post-quantum, or assuming hybrid PQ TLS is active without endpoint-specific runtime captures. | Verify negotiated TLS 1.3 hybrid groups (`X25519MLKEM768`, `0x11ec`) empirically at runtime on Erwin's pinned Dart/Flutter SDK, native adapters, and target browsers against each actual cloud endpoint. |
| **No Transport/At-Rest Conflation** | Claiming hybrid PQ TLS protects cloud-stored financial data against a compromised provider, DB/backup leak, rogue insider, or legal compulsion. | State clearly that TLS terminates at the provider edge/origin; at-rest confidentiality against storage/API compromise requires client-side E2EE (assuming trusted client delivery — on Web, a malicious app host can tamper with served JS/WASM). |
| **No Classical-as-PQ E2EE Claims** | Claiming classical client-side E2EE (e.g., `X25519`-wrapped Data Encryption Keys stored on the server or classical ECDH multi-device pairing) or low-entropy passphrase-only vaults are 256-bit post-quantum. | Classify classical public-key wrapping and classical ECDH key transport as **HNDL-vulnerable**; only pure symmetric 256-bit E2EE keyed by a **randomly generated 256-bit key** transferred over a **non-asymmetric channel** (no server-stored or network-relayed classical asymmetric wrapping) or a finalized, audited hybrid PQ protocol provides PQ confidentiality. |
| **Provider Neutrality** | Selecting Supabase or Firebase or adding cloud/crypto packages to `app/pubspec.yaml` before owner sign-off. | Keep provider choice neutral per [`docs/cloud-setup.html`](../cloud-setup.html) until explicit owner confirmation. |

### Quantum Threat Distinction (Grover vs. Shor)

- **Asymmetric cryptography (Broken by Shor's algorithm on a CRQC):** Classical key exchange and signatures (`X25519`, `ECDH/ECDHE`, `RSA`, `ECDSA`, `Ed25519`) are broken in polynomial time by a Cryptographically Relevant Quantum Computer (CRQC). Any ciphertext whose session key or wrapped DEK relies on classical asymmetric math and is recorded today is vulnerable to **Harvest-Now-Decrypt-Later (HNDL)**.
- **Symmetric cryptography & hashes (Weakened only quadratically by Grover's algorithm):** A 256-bit symmetric key (`AES-256-GCM`, `XChaCha20-Poly1305`) retains ~128-bit theoretical quantum security against exhaustive search (and higher in practice due to serial quantum circuit depth). 128-bit symmetric keys (`AES-128`) drop to ~64-bit theoretical quantum security and should **not** be chosen for long-lived encrypted financial archives.

---

## 3. Explicit Threat Model for Erwin Cloud Assets

### 3.1 Scoped Erwin Cloud Assets

| Asset Class | Roadmap Issue | Sensitivity & Retention Horizon |
| :--- | :--- | :--- |
| Synced transactions, merchants, notes, categories | `#41` | High — multi-year financial history; high HNDL value if harvested. |
| Budgets, savings goals, manual investment holdings | `#41` | High — reveals net worth, income patterns, and financial behavior. |
| Shared-budget records & membership metadata | `#42` | High (records) + Medium (social graph: who shares budgets with whom, roles, timestamps). |
| Auth tokens, OAuth links, session state, push tokens | `#40`, `#43` | Critical (short-lived access) — primary target for near-term account takeover, not long-term HNDL. |
| Market-data queries & Open Banking proxy data | `#44`, `#45` | Medium–High — server/provider necessarily sees external API queries or consented bank feeds. |

### 3.2 Adversary & Attack-Surface Matrix

| Adversary / Threat Scenario | Target Layer | Quantum Urgency (CRQC) | Primary Defense | What Does *Not* Defend Against It |
| :--- | :--- | :--- | :--- | :--- |
| **Passive network observer (HNDL)** recording TLS traffic today to decrypt years later | In transit | **Immediate** (KEM urgency) | Hybrid PQ TLS 1.3 (`X25519MLKEM768`) on client-to-edge **and** client-side E2EE for sensitive payloads | Classical TLS 1.3 (`X25519` / `P-256`) alone |
| **Active network MITM / real-time impersonation** forging TLS certs or auth tokens | In transit | **Deferred until CRQC exists** (Signature urgency — cannot be retroactively forged) | Classical TLS 1.3 certificate validation + HSTS/DNS hygiene now; transition to `ML-DSA` certs when WebPKI/providers adopt them | Hybrid KEM alone once a CRQC can forge classical certs in real time |
| **Compromised cloud provider (storage/API) / DB or backup leak / rogue insider / legal compulsion** | At rest (provider storage) | **Immediate if server stores plaintext or classically wrapped keys** | Client-side E2EE with a **randomly generated 256-bit symmetric vault key** (single-user) or a finalized, audited hybrid PQ KEM wrapping protocol (multi-user), **assuming trusted client delivery** | Provider-managed disk/volume encryption (AES-256 at storage layer), hybrid PQ TLS (terminates before DB), low-entropy passphrase-only keys against offline guessing, and on **Web**, a compromised/malicious host serving tampered JS/WASM client code |
| **Misconfigured RLS / Firestore Security Rules / broken authz** | At rest & API | **Immediate (classical, highest near-term probability)** | Deny-by-default RLS / Security Rules, automated authz tests, defense-in-depth client E2EE | Transport TLS alone |
| **Malicious or revoked shared-budget member (`#42`)** | Application / Group | **Immediate (classical) + HNDL if old wrapped group keys leak** | Epoch key rotation on member removal (**future-epoch confidentiality against a removed member who cannot obtain the new epoch key** — not a general post-compromise-security guarantee), server/peer rejection of stale-epoch uploads, group-protocol epoch-rollback rejection that holds queued offline writes until the current epoch is established, and out-of-band key verification | Rotation is **not** forward secrecy for past epochs: a revoked member retaining old epoch keys can decrypt *any* old-epoch ciphertext they obtain (not just records they previously viewed) |
| **Compromised endpoint (malware, stolen unlocked device, weak passphrase, or tampered Web bundle)** | Client device / Web delivery | **Immediate (classical, highest real-world risk)** | OS keystore/biometric protection, randomly generated 256-bit vault keys (with `Argon2id` only if passphrase-wrapping a recovery blob), Phase B lost-device revocation (revoke session, rotate vault key/KEK, re-encrypt/re-wrap), signed native app distribution, minimal local secret exposure | Any PQ TLS or PQ E2EE (plaintext exists in client memory during use, data already synced to a stolen device remains exposed after rotation, and tampered Web JS/WASM can exfiltrate keys) |

### 3.3 At-Rest Storage Distinction (Three Distinct Tiers)

1. **Provider-managed encryption at rest (Baseline):** Supabase (Postgres/AWS EBS) and Firebase (Cloud Firestore/Google-managed KMS) encrypt disks and backups with AES-256. This protects against physical media theft, **not** against database dumps via compromised credentials, provider insiders, misconfigured RLS/Security Rules, or compelled disclosure.
2. **Single-user symmetric client-side vault encryption:** Each record payload is encrypted locally with a 256-bit AEAD (`XChaCha20-Poly1305` preferred for multi-device offline writes, or `AES-256-GCM` only where strict `(key, nonce)` uniqueness is guaranteed across devices, edits, retries, and restores) under domain-separated subkeys derived (`HKDF`) from a **randomly generated 256-bit vault key**. Prefer a vetted high-level envelope/AEAD API (e.g., libsodium `secretbox`/`secretstream`, Tink AEAD) over hand-rolled primitive composition to minimize misuse. This tier is **already quantum-resilient against HNDL and cloud storage/API compromise — assuming trusted client delivery** — **only when** no asymmetric key-wrapping ciphertext is stored on the server **and** the vault key reaches every device over a **non-asymmetric channel** (e.g., manual entry of the recovery key or a local optical QR carrying the key or a high-entropy symmetric transfer secret directly).
   - **Multi-device key-transfer constraint:** Any server-relayed or network pairing that uses classical ECDH (`X25519`/`P-256`) or classical key wrapping is classical asymmetric key transport — it is **HNDL-vulnerable** if the relay transcript is recorded, invalidating the Phase B PQ claim and moving the design into **Phase C** (requiring a finalized, independently audited hybrid PQ key-wrapping protocol). Similarly, **OS cloud-keychain sync** (iCloud Keychain / Google Password Manager) inherits the platform vendor's transport and escrow cryptography, whose PQ status is vendor-specific and **must not be assumed**.
   - **Integrity vs. freshness/completeness caveat:** Per-record AEAD (even with record ID, `enc_version`, `alg_id`, and `key_id` bound in AAD) prevents cross-record substitution and tampering, but does **not** by itself guarantee freshness or completeness against a malicious server that replays an older validly encrypted version of the same record or silently omits records/tombstones (see §8.2 #6).
   - **Passphrase entropy caveat:** Deriving a 256-bit AEAD key from a user-chosen passphrase via `Argon2id` does **not** confer 256 bits of entropy on the passphrase. If an attacker copies the encrypted vault (e.g., via DB/backup leak), `Argon2id` slows brute-force guessing but cannot prevent offline dictionary/guessing attacks against weak or human-memorable passphrases.
   - **Web client-delivery trust boundary:** On native platforms (Android, iOS, macOS, Linux, Windows), signed app binaries provide a client-delivery boundary separate from the cloud database. On **Web**, if the cloud provider (or a compromised CDN/hosting layer) also controls the served JS/WASM bundle, it can modify the client code handling vault secrets and exfiltrate keys or plaintext. Client-side E2EE on Web therefore protects against storage/API compromise only when client delivery is trusted.
3. **Asymmetrically wrapped keys stored on the server (Multi-device / Multi-user E2EE):** If the server stores Data Encryption Keys (DEKs) or shared-budget keys wrapped to device/user public keys (e.g., `X25519`), or relays classically wrapped keys during multi-device pairing, a database leak or recorded relay transcript exposes those wrapped keys to **at-rest / in-transit HNDL** — an attacker with a future CRQC can break the classical wrapping and recover the symmetric DEK. Closing that gap requires a **finalized, independently audited hybrid PQ key-wrapping protocol** (for individually addressed wrapping, e.g., finalized PQ-HPKE) or a **finalized, independently reviewed group E2EE protocol and implementation** (for `#42` shared budgets, e.g., finalized PQ-MLS), never an ad-hoc `X25519` + `ML-KEM` pairing.

### 3.4 Multi-User Shared Budgets (`#42`) Threat Nuances

- **Unavoidable plaintext metadata:** For server-side authorization (Postgres RLS or Firestore Security Rules) and delta sync to function, the server must see routing and access-control metadata: `budget_id`, `member_uid` list, member roles, `updated_at` / sync cursors, and record sizes. E2EE protects transaction amounts, notes, categories, and budget names, not the existence of the shared budget or its membership graph.
- **Key verification (MITM / key-substitution risk):** If the cloud provider acts as an untrusted public-key directory, a compromised server can substitute a member's public key during invite/join and silently read shared-budget writes. True zero-trust group E2EE requires out-of-band key verification (e.g., safety numbers / QR fingerprint scan) or key-transparency infrastructure — adding meaningful UX friction.
- **Revocation semantics, offline queued writes & stale-epoch replay:** Removing a member from a shared budget must revoke server RLS access immediately and rotate the group key to a new epoch. Key rotation on member removal provides **future-epoch confidentiality against a removed member who cannot obtain the new epoch key** (preventing them from decrypting *new* future-epoch writes); it is **not** forward secrecy for past epochs, and it is **not** a general post-compromise-security guarantee. A revoked member who retains old epoch keys can decrypt **any** old-epoch ciphertext they obtain (for example, via a later backup leak, database dump, or sync replay) — not merely records they already viewed while authorized. Furthermore, because Erwin is **offline-first**, a surviving offline client can create or queue writes encrypted under an old epoch key before learning of the member's removal, and **authentication alone does not establish epoch freshness** against a malicious or untrusted server replaying an older, validly authenticated epoch state. Therefore, **servers and peers must reject stale-epoch uploads**, and the chosen group protocol and sync design must **reject epoch rollback** and **hold queued offline uploads until the client can establish the current epoch** before re-encrypting and uploading them.

### 3.5 Key-Recovery & Device-Loss Tradeoffs

Personal finance users often lose phones or forget passphrases. In practice, **accidental permanent data loss** and **classical account/endpoint compromise** are far higher-probability near-term risks than a CRQC:

| Recovery Model | Protects Against Storage/API Compromise? *(Trusted Client Delivery)* | Permanent Loss Risk on Device Loss? | Operational & Security Tradeoff |
| :--- | :--- | :--- | :--- |
| **Server-managed keys (No client E2EE)** | No | Low (standard OAuth/email recovery) | Simplest UX; relies on provider RLS, auth security, and PQ TLS in transit. |
| **Randomly Generated 256-bit Recovery Key (Pure Zero-Knowledge)** | **Yes** (full 256-bit entropy; resistant to offline guessing & Grover's algorithm when transferred via non-asymmetric channel; does **not** protect against tampered Web JS/WASM delivery) | **High** (lost key = irrecoverable cloud backup; local device still works offline) | Strongest confidentiality; requires clear printable/copyable recovery kit UX (e.g., 256-bit random key / 24-word representation), explicit loss warnings, and a lost-device rotation flow. |
| **User-Chosen Passphrase + `Argon2id` (Password-Derived Zero-Knowledge)** | **Partial — bounded by passphrase entropy** (`Argon2id` slows but cannot prevent offline guessing on a copied vault; same Web delivery caveat) | **High** (forgotten passphrase = irrecoverable cloud backup) | Easier to memorize than a 256-bit random key, but vulnerable to offline dictionary/guessing attacks if the ciphertext vault leaks. Do **not** market a passphrase-derived vault as having 256-bit quantum-resilient entropy. |
| **OS Keychain / Cloud Keychain Sync (iCloud Keychain / Google Password Manager)** | Partial (shifts trust from Erwin's cloud DB to Apple/Google keychain; **inherits platform vendor's transport and escrow cryptography, whose PQ status must not be assumed**) | Low–Medium (within same ecosystem; awkward cross-OS e.g., Linux ↔ iOS) | Pragmatic for mobile/macOS when storing a randomly generated 256-bit vault key, but uneven across Linux/Windows/Web and does not carry Erwin's own PQ transport/escrow guarantee. |
| **Hardware-backed HSM / Passkey PRF Escrow** | Conditional (depends on HSM/passkey provider model) | Medium | Complex cross-platform support across 6 Flutter targets; WebAuthn PRF support still uneven on desktop native apps. |

---

## 4. Standardized Algorithms & Hybrid Constructions

Erwin separates **(a) already-deployed, vetted transport interoperability & allowed symmetric/KDF primitives** from **(b) the stricter gate for new application-layer asymmetric/group E2EE protocols (Phase C)**. For PQC primitives, Erwin permits **only** finalized NIST PQC standards (`FIPS 203`, `FIPS 204`, `FIPS 205`) and prohibits pre-FIPS draft variants (e.g., `CRYSTALS-Kyber` round-3, `X25519Kyber768Draft00`, `CRYSTALS-Dilithium` draft) due to wire-format and domain-separation incompatibilities. For any new application-layer hybrid wrapping or group E2EE protocol (Phase C), Erwin requires a **finalized, independently audited protocol specification and library** — never an ad-hoc pairing of `X25519` with `ML-KEM`.

### 4.1 Finalized NIST PQC Standards (Published August 13, 2024)

| Standard | Algorithm & Parameter Sets | NIST Cat. | Public Key | Private Key | Ciphertext / Signature | Shared Secret | Intended Role in Erwin |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| **FIPS 203** | **ML-KEM-512** | 1 | 800 B | 1,632 B (64 B seed) | 768 B (ct) | 32 B | Constrained devices only (not default) |
| **FIPS 203** | **ML-KEM-768** *(Recommended default)* | 3 | 1,184 B | 2,400 B (64 B seed) | 1,088 B (ct) | 32 B | **Primary KEM** for hybrid TLS (`X25519MLKEM768`) & future hybrid E2EE key wrapping |
| **FIPS 203** | **ML-KEM-1024** | 5 | 1,568 B | 3,168 B (64 B seed) | 1,568 B (ct) | 32 B | High-margin / CNSA 2.0-aligned environments |
| **FIPS 204** | **ML-DSA-44** | 2 | 1,312 B | 2,560 B (32 B seed) | 2,420 B (sig) | — | Compact lattice signatures |
| **FIPS 204** | **ML-DSA-65** *(Recommended default)* | 3 | 1,952 B | 4,032 B (32 B seed) | 3,309 B (sig) | — | **Primary signature** for future identity/key-directory signing & long-lived trust anchors |
| **FIPS 204** | **ML-DSA-87** | 5 | 2,592 B | 4,896 B (32 B seed) | 4,627 B (sig) | — | High-margin signatures |
| **FIPS 205** | **SLH-DSA-128s / 128f** (SHA2 / SHAKE) | 1 | 32 B | 64 B | 7,856 B (`s`) / 17,088 B (`f`) | — | Conservative hash-based fallback (non-lattice) |
| **FIPS 205** | **SLH-DSA-192s / 192f** (SHA2 / SHAKE) | 3 | 48 B | 96 B | 16,224 B (`s`) / 35,664 B (`f`) | — | Long-lived offline root / recovery-bundle verification only |
| **FIPS 205** | **SLH-DSA-256s / 256f** (SHA2 / SHAKE) | 5 | 64 B | 128 B | 29,792 B (`s`) / 49,856 B (`f`) | — | Rare root-of-trust signing (too large/slow for per-record use) |

> **KEM vs. Signature Urgency:** `ML-KEM` addresses **HNDL today** (passive capture of encrypted traffic or wrapped keys). `ML-DSA` and `SLH-DSA` address **active forgery/impersonation** once a CRQC exists, or long-lived signed artifacts/trust anchors that must remain verifiable for decades.

### 4.2 Vetted Hybrid Constructions & Quantum-Resilient Symmetric Primitives

| Primitive / Construction | Specification Status (`2026-12-12`) | Key / Nonce / Tag | Role & Practical Notes |
| :--- | :--- | :--- | :--- |
| **`X25519MLKEM768`** (TLS 1.3 hybrid group, IANA `0x11ec` / 4588) | **Finalized** (**RFC 10024**, August 2026; formerly `draft-ietf-tls-ecdhe-mlkem`, building on RFC 9954; production-deployed) | Client share 1,216 B; Server share 1,120 B | Default hybrid PQ TLS 1.3 key exchange for transport interoperability; remains secure if either `X25519` or `ML-KEM-768` holds. |
| **`SecP256r1MLKEM768`** (`0x11eb`) / **`SecP384r1MLKEM1024`** (`0x11ed`) | **Finalized** (**RFC 10024**, August 2026; IANA-assigned) | NIST curve + ML-KEM hybrid | Alternative for FIPS-140 / enterprise TLS policies requiring NIST curves over X25519. |
| **Hybrid HPKE (`MLKEM768-X25519` / `X-Wing`)** | **IETF Draft (Non-Final):** `draft-ietf-hpke-pq` *(active draft — not yet finalized RFC)* | Combines `X25519` + `ML-KEM-768` into RFC 9180 HPKE | Candidate standard for future Phase C asymmetric key wrapping — **wait for finalized RFC and independently audited library support**. |
| **AES-256-GCM** | **Finalized** (NIST SP 800-38D) | 256-bit key, 96-bit nonce, 128-bit tag | Hardware-accelerated (AES-NI/ARMv8); **strict `(key, nonce)` uniqueness is required per key even when per-record subkeys are used** (a record can be re-encrypted across edits, retries, restores, or concurrent offline writes from multiple devices, and isolated per-device counters can collide under a shared key). Never reuse a `(key, nonce)` pair; with random 96-bit nonces, cap usage at $\le 2^{32}$ messages per key (SP 800-38D). Prefer `XChaCha20-Poly1305` (or defer AES-256-GCM) for multi-device offline write paths unless strict nonce uniqueness is enforced as a Phase B gate. |
| **XChaCha20-Poly1305** | **IRTF Draft (Non-Final, widely deployed):** `draft-irtf-cfrg-xchacha` *(extended-nonce construction over finalized RFC 8439, widely vetted in libsodium/NaCl)* | 256-bit key, 192-bit nonce, 128-bit tag | **Preferred allowed symmetric primitive for offline-first multi-device random nonces** (192-bit nonce eliminates practical birthday collision risk without device coordination); fast in software across all targets. |
| **HKDF-SHA-256 / HKDF-SHA-384** | **Finalized** (RFC 5869) | 256-bit / 384-bit digest | Domain-separated key derivation (`info` string bound to schema version, user/budget ID, and purpose); SHA-384 adds extra quantum collision margin. |
| **Argon2id** | **Finalized** (RFC 9106) | Configurable memory/time/parallelism | Password/passphrase stretching if offering optional passphrase-wrapped recovery blobs (must tune memory conservatively for mobile + Web WASM; slows offline guessing but does **not** replace a randomly generated 256-bit vault key). |

### 4.3 Non-Finalized / Pending PQC Specifications (Do Not Adopt Yet)

- **NIST FN-DSA (FALCON, planned FIPS 206):** Not yet finalized; floating-point constant-time implementation hazards make it unsuitable for cross-platform app adoption today.
- **NIST HQC:** Selected by NIST as a non-lattice KEM backup, still in draft standardization.
- **IETF PQ-HPKE (`draft-ietf-hpke-pq`):** Active IETF draft defining `ML-KEM` and hybrid (`MLKEM768-X25519`, `MLKEM768-P256`, `MLKEM1024-P384`) KEMs for RFC 9180 HPKE. Applies only to **individually addressed key wrapping** (it does **not** define group membership, authenticated epoch transitions, or revocation). Do not adopt in Erwin until finalized as an RFC with independently audited library support.
- **IETF PQ-MLS Ciphersuites (`draft-ietf-mls-pq-ciphersuites`):** Active IETF draft registering `ML-KEM` and PQ/T hybrid ciphersuites (with classical or `ML-DSA` signatures) for RFC 9420 MLS (distinct from the generic MLS Extensions draft, `draft-ietf-mls-extensions`). Monitor for Phase C shared budgets (`#42`) and adopt **only** once finalized and backed by an independently audited MLS group-protocol implementation (audited KEM primitives alone do **not** establish assurance for a group protocol implementation) — never invent custom group ratchets or ad-hoc `X25519` + `ML-KEM` pairings.
- **Obsolete pre-FIPS drafts (`X25519Kyber768Draft00` `0x6399`, Kyber-768 Round-3):** Deprecated; must not be targeted or hardcoded.

---

## 5. Transport vs. Application Layer Reality Audit

Hybrid PQ TLS 1.3 (`X25519MLKEM768`, `RFC 10024`) protects **only** the network hop between the client and the TLS-terminating edge. It does **not** protect data after TLS termination inside a cloud provider's load balancer, API gateway, database, or backups.

Because cloud selection is blocked (`docs/cloud-setup.html`), **no Erwin runtime handshakes have been captured yet.** Every path below is explicitly classified using three evidence levels:
- **Documented:** Stated in official vendor, OS, or browser documentation for a specific endpoint family or version.
- **Observed:** Empirically captured on the wire from Erwin's pinned client runtime against Erwin's actual cloud endpoint (**none yet**).
- **Unverified:** Not individually guaranteed by vendor documentation for that hop/listener, or not yet empirically verified from Erwin's actual SDK/adapter path; **requires runtime verification before making any PQ transport claim**.

### 5.1 Cloud Provider & Edge TLS 1.3 Hybrid PQ Status (`2026-12-12`)

*A Cloudflare front door does not establish backend-hop TLS settings, and a Postgres/OpenSSL build does not establish Supavisor's listener capabilities. Each hop is listed separately below.*

| Provider / Specific Transport Hop | Evidence Status (`2026-12-12`) | `X25519MLKEM768` Status & Source Basis | Critical Architectural Caveats |
| :--- | :---: | :--- | :--- |
| **Cloudflare** — Client-to-Edge HTTPS (proxied zones) | **Documented** *(project endpoint: **Unverified**)* | Official Cloudflare SSL/TLS docs state `X25519MLKEM768` is supported on proxied HTTPS edges (migrated from deprecated `X25519Kyber768Draft00`). | TLS terminates at Cloudflare edge; plaintext is visible to Cloudflare Workers/WAF unless application-layer E2EE is used. |
| **Cloudflare** — Edge-to-Origin HTTPS | **Documented** (capability) / **Unverified** (per origin) | Official Cloudflare `pqc-to-origin` docs document automatic/configurable `X25519MLKEM768` to origins that support it; falls back to classical TLS if origin does not. | Must be verified per origin; third-party SaaS origins behind Cloudflare do not inherit edge settings automatically. |
| **Google Cloud** — Cloud Load Balancing Frontend TLS (client-to-LB) | **Documented** *(Firebase endpoints: **Unverified**)* | Official Google Cloud Load Balancing docs state `X25519MLKEM768` is enabled by default since October 2026 for **frontend TLS connections only** (client-to-load-balancer, unless an SSL policy sets `DEFERRED`). | Frontend LB documentation does not automatically certify every Firebase endpoint family or backend hop; TLS terminates at GFE/LB. |
| **Firebase** — Specific Service Endpoints (Auth, Firestore REST/gRPC, Cloud Functions, Hosting) & Internal Hops | **Unverified** | Provider-internal RPC encryption (ALTS) is opaque to clients; per-endpoint `X25519MLKEM768` negotiation must be captured empirically on each Firebase SDK transport (HTTP/gRPC/WebSocket). | Firebase services process plaintext documents/rules unless client-side E2EE is used. Official FlutterFire plugins also lack broad Linux desktop support ([`docs/cloud-setup.html`](../cloud-setup.html)). |
| **Supabase** — Client-to-Cloudflare Edge (`*.supabase.co` HTTPS) | **Unverified** *(Cloudflare edge capability is **Documented**)* | Supabase HTTPS APIs sit behind Cloudflare, but a specific Supabase project/region endpoint must be tested directly rather than assumed to inherit Cloudflare defaults. | TLS terminates at the edge/gateway before Postgres executes RLS queries. |
| **Supabase** — Cloudflare Edge-to-Origin (API Gateway / PostgREST / GoTrue / Realtime origin) | **Unverified** | Not publicly documented per region/project; Cloudflare front-door support does **not** establish backend-hop TLS configuration. | Treat edge-to-origin transport as unverified unless Supabase publishes explicit per-hop guarantees. |
| **Supabase** — Direct Postgres (`5432`) | **Unverified** | Bypasses Cloudflare HTTP proxy; depends on the specific Postgres/OpenSSL server build and TLS config for the provisioned instance. | Erwin clients should use HTTPS REST/Edge endpoints rather than direct Postgres connections. |
| **Supabase** — Supavisor Connection Pooler (`6543` / pooled listener) | **Unverified** | Independent Erlang/OTP TLS listener; Postgres/OpenSSL server version does **not** establish Supavisor's supported TLS groups. | Verify separately if any backend worker or tool ever connects through Supavisor. |

### 5.2 6-Platform Flutter Client TLS Stack Audit (`2026-12-12`)

A critical Flutter-specific pitfall: **standard Dart HTTP clients (`dart:io` `HttpClient`, `package:http` default `IOClient`, `dio` default adapter) do NOT use the host OS TLS stack on Android, iOS, macOS, Linux, or Windows.** They use the **BoringSSL** statically bundled inside the Dart/Flutter runtime (Erwin currently pins Flutter `3.50.3` / Dart `3.14.3` per [`docs/ci.md`](../ci.md)).

> **Library presence ≠ active negotiation:** Availability of `ML-KEM` / `X25519MLKEM768` inside a cryptographic library (BoringSSL, OpenSSL, SymCrypt, Conscrypt) does **not** prove that a specific TLS caller (`dart:io` `SecurityContext`, a gRPC channel, or an OS HTTP client) actually advertises `0x11ec` in ClientHello `supported_groups` / `key_share`. Every Erwin client target and SDK adapter path is therefore **Unverified** until empirically captured.

| Erwin Target | Default Flutter/Dart Stack (`dart:io`) | Platform-Native / Browser TLS Stack | Evidence Status (`2026-12-12`) | Hybrid PQ TLS 1.3 (`X25519MLKEM768`) Reality |
| :--- | :--- | :--- | :---: | :--- |
| **Android** | Dart bundled **BoringSSL** | `cronet_http` (Cronet/BoringSSL) or Android `Conscrypt` | Dart `dart:io` & adapters: **Unverified** | BoringSSL/Cronet include `X25519MLKEM768` support upstream, while older Android `Conscrypt` versions depend on OS/Play Services updates; actual ClientHello advertisement from Erwin's pinned Dart `3.14.3` and Android adapters requires runtime capture. |
| **iOS** | Dart bundled **BoringSSL** | `cupertino_http` (`URLSession` / `Network.framework`) | Apple OS (iOS 26+): **Documented** · Dart `dart:io` & older iOS: **Unverified** | Official Apple Support docs (`122756`) state iOS 26 / iPadOS 26 `Network.framework` sends `X25519MLKEM768` in ClientHello. Dart `dart:io` uses bundled BoringSSL independently of iOS version and must be verified directly. |
| **macOS** | Dart bundled **BoringSSL** | `cupertino_http` (`URLSession` / `Network.framework`) | Apple OS (macOS Tahoe 26+): **Documented** · Dart `dart:io` & older macOS: **Unverified** | Same split as iOS: macOS Tahoe 26 `Network.framework` is documented to advertise `X25519MLKEM768`, whereas Dart `dart:io` uses bundled BoringSSL (and bypasses system proxies/enterprise roots). |
| **Linux** | Dart bundled **BoringSSL** | System `libssl` (OpenSSL 3.0–3.5+) / GnuTLS (only if using FFI/native client) | OpenSSL 3.5+ upstream: **Documented** · Dart `dart:io` & distro builds: **Unverified** | **Major distro skew:** Ubuntu 22.04/24.04 & Debian 12 ship OpenSSL 3.0.x (no native ML-KEM); OpenSSL 3.5+ LTS adds `X25519MLKEM768`. Dart's bundled BoringSSL avoids distro skew, but its advertised groups must be captured empirically. |
| **Windows** | Dart bundled **BoringSSL** | Windows `SChannel` / `SymCrypt` (via WinHTTP/WinINet) | Windows 11 24H2/25H2/26H1 & Server 2025: **Documented (build/opt-in gated)** · Dart `dart:io`: **Unverified** | Official Microsoft docs state `X25519_MLKEM768` / `SecP256r1_MLKEM768` arrived in Windows 11 24H2/25H2 (KB5089573), 26H1 (KB5095091), and Server 2025 builds, and may be disabled by default depending on build/policy. Dart `dart:io` bypasses SChannel and uses bundled BoringSSL. |
| **Web** | **Browser-controlled TLS** (`fetch` / `XMLHttpRequest` / WebSocket) | Chrome/Edge (BoringSSL), Firefox (NSS), Safari (`Network.framework`) | Browser shipping defaults per browser/version/transport (TCP/HTTP/2 & QUIC/HTTP/3) & Erwin endpoints: **Unverified** *(Apple OS `Network.framework` TLS 1.3 on iOS 26 / macOS Tahoe 26: **Documented**, OS stack only)* | Underlying crypto libraries (BoringSSL, NSS, Apple `Network.framework`) support `X25519MLKEM768`, **but library capability does not establish what each browser version negotiates by default across TCP/HTTP/2 vs. QUIC/HTTP/3** (and Apple Support `122756` documents `Network.framework` at the OS level, not every Safari transport path). Mark Chrome/Edge, Firefox, and Safari per-transport paths **Unverified** until captured live against Erwin's actual endpoints. Erwin cannot inspect or enforce TLS groups from JS/WASM on outdated user browsers. |

### 5.3 Concrete Runtime Handshake Verification Procedure

Before making any transport-layer PQ claim in Phase 7, execute and record **fresh (non-resumed), endpoint- and stream-correlated handshakes** against **every** chosen cloud endpoint and **every** SDK/adapter path used by Erwin (Auth, Sync/DB REST or gRPC, Realtime/WebSocket, Storage, Edge Functions) using Erwin's pinned Flutter SDK (`3.50.3` / Dart `3.14.3` or later):

1. **Endpoint baseline check (CLI, TCP-only):** Confirm each target cloud host actually selects `X25519MLKEM768` (using OpenSSL 3.5+ or BoringSSL `bssl client`). Use a quoted variable and explicit `-servername` (SNI):
   ```bash
   HOST="api.example.com"
   openssl s_client -connect "${HOST}:443" -servername "$HOST" -tls1_3 -groups X25519MLKEM768 </dev/null 2>&1 \
     | grep -E "Protocol|Cipher|Peer Temp Key|Server Temp Key|Negotiated TLS1.3 group"
   ```
   Confirm the handshake **succeeds** with `TLSv1.3` and negotiated group `X25519MLKEM768` (because only `X25519MLKEM768` is offered here, an unsupported server will fail the handshake or send a `HelloRetryRequest` rather than silently falling back to `X25519`; to also test default server preference against fallback, re-run with `-groups X25519MLKEM768:X25519` and confirm `X25519MLKEM768` is chosen over `X25519`). Passing this check against a third-party diagnostic host (e.g., `pq.cloudflareresearch.com`) does **not** verify Erwin's cloud endpoint.
2. **Erwin client / SDK adapter handshake capture (Native targets — TCP-only and QUIC/HTTP/3):** Trigger a **fresh** connection (cold start / no TLS session resumption) through the **actual Erwin SDK adapter** for each feature (note: a standalone Dart `HttpClient` GET only tests Dart's `dart:io` TCP baseline, not `cronet_http`, `cupertino_http`, or gRPC adapters). **Do not rely on IP filtering alone** — on shared CDNs, multiple hosts and unrelated SDKs share the same IP. Always correlate the exact Erwin request to its TCP stream (`tcp.stream`) or QUIC connection (`udp.stream` / `quic.dcid`) using visible SNI (`tls.handshake.extensions_server_name == "$HOST"`), or — when Encrypted Client Hello (ECH) hides SNI — using client-side connection/keylog evidence (`SSLKEYLOGFILE`, `chrome://net-export`, or app-level connection/socket telemetry).
   - **Capture interface / point by target OS:** `-i any` in the examples below is **Linux-specific**. On **macOS**, capture on the active interface (e.g., `-i en0` or `-i pktap` for process-correlated captures); on **Windows**, list Npcap interfaces via `tshark -D` and pass `-i <index>`; on **Android / iOS**, capture at a controlled Wi-Fi router, macOS Internet Sharing bridge, iOS remote virtual interface (`rvictl`), or Android `tcpdump`/emulator host bridge — without MITM TLS interception.
   - **TCP-only capture (Linux `-i any` example; TLS over TCP — does NOT cover HTTP/3 / QUIC):**
     ```bash
     HOST="api.example.com"
     TARGET_IP="203.0.113.10"
     tshark -i any -f "tcp and host ${TARGET_IP} and port 443" \
       -Y "tls.handshake.type == 1 || tls.handshake.type == 2" \
       -T fields -e tcp.stream -e ip.src -e ip.dst -e tls.handshake.type \
       -e tls.handshake.extensions_server_name \
       -e tls.handshake.extensions_supported_group -e tls.handshake.extensions_key_share_group
     ```
   - **QUIC / HTTP/3 capture (Linux `-i any` example; UDP 443 — for Cronet, `cupertino_http`, or browser HTTP/3):**
     ```bash
     HOST="api.example.com"
     TARGET_IP="203.0.113.10"
     tshark -i any -f "udp and host ${TARGET_IP} and port 443" \
       -Y "quic and (tls.handshake.type == 1 || tls.handshake.type == 2)" \
       -T fields -e udp.stream -e quic.dcid -e ip.src -e ip.dst -e tls.handshake.type \
       -e tls.handshake.extensions_server_name \
       -e tls.handshake.extensions_supported_group -e tls.handshake.extensions_key_share_group
     ```
   **Pass criterion:** On the **exact correlated stream/connection** matching `$HOST` (via visible SNI or client-side ECH/keylog evidence), verify that: (a) `ClientHello` (`type == 1`) offers `0x11ec` (`X25519MLKEM768`), (b) the **final non-HRR `ServerHello`** (not merely any `type == 2` record, since a TLS 1.3 `HelloRetryRequest` also carries `type == 2`) **selects `0x11ec` in `tls.handshake.extensions_key_share_group`**, and (c) the fresh handshake and Erwin request **complete successfully** (no TLS alert/fallback retry). Merely seeing `0x11ec` offered by the client (or selected on an uncorrelated IP/host) is **not** sufficient. If Dart `dart:io` or any SDK adapter does not negotiate `0x11ec`, document the gap honestly (or evaluate `cronet_http`/`cupertino_http` on mobile/macOS) rather than claiming PQ TLS.
3. **Web browser verification (Browser-specific methods):** Test the actual Erwin cloud origin(s) in each supported browser using a fresh connection (disable cache / new incognito window) and record whether the server selected `X25519MLKEM768` on a completed handshake for that exact origin (explicitly labeling whether the connection used **TCP/HTTP/2** or **QUIC/HTTP/3**):
   - **Chrome / Edge:** Open **DevTools → Security → Connection** (or `chrome://net-export` for full origin-correlated TLS/QUIC handshake logs, including when ECH is active) and verify key exchange reports `X25519MLKEM768`.
   - **Firefox:** Open **DevTools → Network**, select the request to the target cloud host, and inspect the **Security** sub-tab (or **Page Info → Security → Technical Details**) to verify `X25519MLKEM768`; for QUIC/HTTP/3 packet verification, use the origin/stream-correlated `tshark` UDP 443 capture above (with `SSLKEYLOGFILE` when ECH hides SNI).
   - **Safari (macOS Tahoe 26 / iOS 26+):** Safari Web Inspector does not expose the TLS named group directly in the same panel as Chrome; verify actual Safari connections using the stream/SNI-correlated `tshark` captures above (on macOS `-i en0`/`pktap` or iOS `rvictl`/router capture, covering both TCP and UDP/QUIC). Note that Apple's `nscurl` CLI check (`Support 122756`) is a **native Apple `URLSession` stack baseline only**, **not** Safari browser evidence.

---

## 6. Audited Library & 6-Platform Flutter Feasibility Matrix

If Erwin ever adopts application-layer hybrid PQ cryptography (Phase C), the library must work cleanly across **all 6 targets** in Erwin's GitHub Actions build matrix ([`docs/ci.md`](../ci.md): `ubuntu-latest` for Android/Linux/Web, `macos-latest` for iOS/macOS, `windows-latest` for Windows).

### 6.1 Library Evaluation Summary (`2026-12-12`)

- **Rust via `dart:ffi` / `flutter_rust_bridge` (Native) + `wasm-bindgen` (Web):**
  - **`libcrux` (Cryspen):** Formally verified (hax/F*) `ML-KEM-768` implementation in Rust with constant-time proofs and `no_std`/WASM compatibility. Highest mathematical assurance among Rust PQC options, though smaller ecosystem footprint than OpenSSL/BoringSSL.
  - **RustCrypto `ml-kem` (+ `x25519-dalek`, `chacha20poly1305`, `aes-gcm`, `argon2`):** Pure Rust, ergonomic `no_std` + WASM support, FIPS 203 compliant. **Honest audit caveat:** while core classical RustCrypto crates (`aes-gcm`, `chacha20poly1305`) have mature third-party audits, the newer `ml-kem` crate has less extensive independent side-channel audit history than `libcrux` or `aws-lc-rs`.
  - **`aws-lc-rs`:** Backed by AWS-LC (BoringSSL fork) with strong constant-time assembly and upstream FIPS 140-3 focus, **but** requires C/C++/CMake/NASM cross-compilation on all 5 native targets and does **not** compile cleanly to `wasm32-unknown-unknown` for Flutter Web.
  - **FIPS algorithm vs. FIPS 140-3 module validation caveat:** Implementing a FIPS-standardized algorithm (e.g., `FIPS 203` `ML-KEM`) is **not** the same as shipping a **FIPS 140-3 validated cryptographic module**. FIPS 140-3 validation applies only to a specific validated module boundary, build configuration, and operating environment — statically compiling an upstream library into Erwin's Flutter binaries does not automatically make Erwin's shipped build FIPS 140-3 validated.
- **`liboqs` (Open Quantum Safe / PQCA):**
  - Actively maintained under the Linux Foundation's Post-Quantum Cryptography Alliance (PQCA) with full FIPS 203/204/205 coverage.
  - **Explicit upstream caveat:** Open Quantum Safe explicitly warns that `liboqs` is designed for **prototyping and evaluation**, and does not guarantee full production side-channel resistance across all architectures/compilers. Default builds are large (several MB) unless stripped at build time to a single algorithm (e.g., `-DOQS_ENABLE_ONLY_MINIMAL=ON -DOQS_ENABLE_KEM_ml_kem_768=ON`). Web requires Emscripten WASM glue.
- **BoringSSL (Direct FFI):**
  - Battle-tested in Chrome/Google production (`ML-KEM-768`, `X25519MLKEM768`).
  - **Critical Flutter blocker:** BoringSSL provides **no stable public API/ABI** (live-at-head), and linking a second copy of BoringSSL into a Flutter native binary risks **C/C++ symbol collisions** with Dart/Flutter's own statically linked BoringSSL unless aggressively symbol-prefixed. No native Web target.
- **OpenSSL 3.5+ (LTS):**
  - Native FIPS 203 (`ML-KEM`), FIPS 204 (`ML-DSA`), and FIPS 205 (`SLH-DSA`) support in a long-term support release (released April 2025, supported through 2030).
  - **Practical Flutter cost:** Heavy static binary footprint (~3–6 MB+ per ABI even when trimmed), non-trivial cross-compilation across Android NDK (arm64/armv7/x86_64), iOS/macOS XCFrameworks, and Windows MSVC, severe Linux system-library version skew (Ubuntu 22.04/24.04 ship OpenSSL 3.0.x), and no native Web/WASM target.
- **Pure-Dart Crypto Packages (`cryptography`, `pointycastle`, etc.) & WebCrypto API:**
  - **Pure Dart:** Good for high-level wrappers or calling platform/WebCrypto for classical primitives, **but no independently audited, constant-time pure-Dart FIPS 203 (`ML-KEM`) implementation exists.** Furthermore, Dart's JIT/AOT compiler and boxed/tagged integer semantics make defending against timing side channels in pure-Dart lattice math fragile — pure-Dart PQC is **not recommended**.
  - **WebCrypto API:** Supports classical `AES-GCM`, `HKDF`, `X25519` (modern browsers), and `PBKDF2`, **but lacks universal standardized cross-browser `ML-KEM` support** as of `2026-12-12` (still under W3C WebCrypto modern-algorithms/PQC incubation). Therefore, Web application-layer PQC requires a **WASM module** (e.g., Rust `libcrux`/`ml-kem` compiled to `wasm32`).

### 6.2 6-Platform Feasibility Matrix

*All size ranges below are **unmeasured estimates for Erwin** based on upstream library characteristics (no crypto FFI/WASM binaries have been compiled into Erwin yet).*

| Option | Android | iOS | macOS | Linux | Windows | Web (WASM / JS) | Audit & Side-Channel Maturity | Unmeasured Size Estimate (per target) | CI / Build Complexity (`docs/ci.md`) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :--- | :--- | :--- |
| **Rust (`libcrux` / `ml-kem`) via FFI + WASM** | Yes | Yes | Yes | Yes | Yes | **Yes** (`wasm32`) | High (`libcrux` formal verification) / Maturing (`ml-kem`) | ~200 KB–1.2 MB (stripped, est.) | **Medium–High** (adds Rust toolchain, Android NDK, iOS/macOS targets, `wasm-pack` to 6-target CI) |
| **Rust (`aws-lc-rs`) via FFI** | Yes | Yes | Yes | Yes | Yes | **No** (needs separate WASM impl) | **High** (AWS-LC asm; FIPS 140-3 validation requires validated module/build, not merely algorithm support) | ~1.5–4 MB (est.) | **High** (Rust + C/CMake/NASM + separate Web crypto stack) |
| **`liboqs` (C via `dart:ffi` + Emscripten)** | Yes | Yes | Yes | Yes | Yes | Partial (Emscripten WASM) | **Low–Medium** (explicit upstream prototyping/side-channel caveat) | ~300 KB (single-alg stripped) to 5+ MB (full, est.) | **High** (C/CMake cross-compile across 5 native targets + Emscripten) |
| **BoringSSL (Direct FFI)** | Risky | Risky | Risky | Risky | Risky | **No** | **High** (Google prod) | ~1–3 MB (est.) | **Very High / Fragile** (no stable ABI + symbol collision with Dart's BoringSSL) |
| **OpenSSL 3.5+ (LTS via FFI)** | Complex | Complex | Complex | Skewed | Complex | **No** | **High** (widely audited LTS; FIPS 140-3 requires validated FIPS provider module) | ~3–6+ MB (est.) | **Very High** (C cross-build on 5 targets + Linux distro skew + no Web) |
| **Pure Dart (`cryptography` / `pointycastle`)** | Classical only | Classical only | Classical only | Classical only | Classical only | Classical only | **Unsuitable for PQC** (no audited constant-time ML-KEM) | Minimal (<100 KB, est.) | **Low** (no native toolchain) |
| **WebCrypto + Native Platform Crypto (Symmetric Phase B)** | Yes (`AES-GCM` / `XChaCha20`) | Yes | Yes | Yes | Yes | **Yes** (WebCrypto + small WASM for Argon2id/XChaCha20 if needed) | **High** (mature symmetric primitives) | Minimal–Low (est.) | **Low–Medium** (avoids PQ KEM complexity entirely) |

**Engineering takeaway:** If Erwin needs application-layer **hybrid PQ KEM** in the future (Phase C), **Rust (`libcrux` or an independently audited RustCrypto `ml-kem`) compiled to native FFI + `wasm32`** is the only single-codebase path that cleanly covers all 6 Erwin platforms without symbol collisions, distro OpenSSL skew, or `liboqs` prototyping caveats. However, adding a Rust + NDK + WASM toolchain to Erwin's 6-platform GitHub Actions matrix (`docs/ci.md`) is a major CI and maintenance commitment that should **not** be taken on before Phase 7 cloud requirements justify it.

---

## 7. Impact on Erwin Cloud Features

Client-side E2EE (whether symmetric 256-bit or hybrid PQ) directly affects how cloud features (`#40`–`#45`) work:

| Erwin Feature | Issue | Impact of Client-Side E2EE (Symmetric or Hybrid PQ) | Recommended Design Posture |
| :--- | :---: | :--- | :--- |
| **Global Search** | `#35`, `#41` | Server cannot run SQL `ILIKE`/full-text search over encrypted transaction notes, merchants, or categories. | **Minimal impact — aligns with Erwin's offline-first design.** Under the planned `#35` local search design (offline Unicode/diacritic indexing on device), search runs 100% locally on decrypted records once synced. The server only needs plaintext sync metadata (`id`, `updated_at`, `deleted_at`, `cursor`) for delta sync. |
| **Shared Budgets** | `#42` | Server cannot sum contributions or validate category names; requires group key distribution, key verification (safety numbers/QR to stop server MITM), epoch key rotation on member revocation (**future-epoch confidentiality against a removed member who cannot obtain the new epoch key**), stale-epoch upload rejection, and epoch-rollback rejection that holds queued offline writes until the current epoch is established. Plaintext membership metadata (`budget_id`, `member_uid`, `role`) remains visible to the server for RLS/Security Rules. | **High complexity.** Launch `#42` with strict deny-by-default RLS/Security Rules and verified PQ TLS first; treat zero-knowledge E2EE shared budgets as a distinct, opt-in Phase C milestone strictly gated on a **finalized, independently reviewed group E2EE protocol and implementation** covering membership, authenticated epoch transitions, and revocation (e.g., finalized PQ-MLS once `draft-ietf-mls-pq-ciphersuites` reaches RFC) — **never** treating individually addressed key wrapping (such as PQ-HPKE) or audited KEM primitives alone as sufficient for a group protocol. |
| **Push Notifications** | `#43` | Server cannot inspect encrypted spending totals or budget limits to trigger threshold alerts server-side. | Align with [`docs/product-spec.md`](../product-spec.md) §4.11: keep threshold evaluation **local on-device** (in-app warnings + OS local notifications). For shared-budget cloud pushes, send **opaque wake notifications** ("New activity in a shared budget") that trigger local fetch + decrypt + local alert evaluation (noting iOS/Android background-wake delivery limits). |
| **Auth, Multi-Device Sync & Key Recovery** | `#40`, `#41` | Standard OAuth/email login authenticates the user to the cloud DB, **not** to a zero-knowledge vault key. Adding a second device in Phase B preserves the PQ claim **only** via a non-asymmetric transfer channel (manual recovery-key entry or a local optical QR carrying the vault key / high-entropy symmetric transfer secret directly); server-relayed classical ECDH pairing is HNDL-vulnerable (Phase C), and OS cloud-keychain sync inherits vendor transport/escrow crypto whose PQ status must not be assumed. | Clearly separate **Account Authentication** (Google/Apple/Email) from optional **Vault Encryption** (opt-in with explicit recovery-kit confirmation, non-asymmetric device onboarding rules, and a lost-device revocation/key-rotation flow). |
| **Live Investment Prices & Open Banking** | `#44`, `#45` | Market-data proxies (`#44`) must see queried tickers; licensed PSD2/Open Banking proxies (`#45`) necessarily see consented bank feeds during ingestion. | Be honest in UX: E2EE protects Erwin's synced vault *after* local ingestion, not external third-party market-data or bank API calls. |

---

## 8. Recommendation (Go / No-Go / Phased) & Architectural Gate Criteria

### 8.1 Verdict

| Decision Track | Verdict | Rationale |
| :--- | :---: | :--- |
| **Immediate PQC or custom crypto implementation (Pre-Phase 7)** | **NO-GO** | Cloud provider is unselected (`blocked:cloud`); adding Rust/C PQC toolchains to 6-target CI now violates YAGNI and risks premature lock-in before cloud schemas exist. |
| **Phase A — Transport Verification, RLS & Crypto-Agile Envelopes** *(Launch baseline for `#40`–`#42`)* | **GO (with Phase 7)** | Empirically verify `X25519MLKEM768` on client-to-edge TLS, enforce deny-by-default RLS/Security Rules, and include versioned envelope metadata (`enc_version`, `alg_id`, `key_id`, `nonce`) in synced record schemas from day one (paired with strict client-side anti-downgrade once E2EE is enabled) so future E2EE needs no destructive migration. |
| **Phase B — Optional Single-User 256-bit Symmetric Vault E2EE** *(Follow-up after `#41`)* | **CONDITIONAL GO** | Highest security-per-complexity ratio: `XChaCha20-Poly1305` preferred (or `AES-256-GCM` only if strict `(key, nonce)` uniqueness is gated across devices, edits, retries, and restores) + `HKDF-SHA-256/384` — ideally via a vetted high-level AEAD/envelope API (e.g., libsodium `secretbox`/`secretstream`, Tink AEAD) — keyed by a **randomly generated 256-bit vault key** achieves **quantum-resilient at-rest confidentiality** against HNDL and **cloud storage/API compromise (assuming trusted client delivery; not a malicious Web host)** **without** any PQ KEM library or group key-management complexity. **Constraint:** This PQ claim holds **only** when the vault key reaches each device over a **non-asymmetric channel** (manual recovery-key entry or a local optical QR carrying the key / high-entropy symmetric transfer secret directly; server-relayed classical ECDH pairing moves the design into Phase C, and OS cloud-keychain sync PQ status must not be assumed). Requires explicit user opt-in, recovery-kit UX, anti-downgrade enforcement, and a lost-device revocation/key-rotation flow. |
| **Phase C — Hybrid PQ Asymmetric Key Wrapping & Multi-User Shared-Budget E2EE** *(Future hardening after `#42`)* | **CONDITIONAL / DEFERRED** | Separated into two distinct gates: **(1) Individually addressed key wrapping** (e.g., network/server-relayed multi-device key transport) requires a finalized, independently audited hybrid PQ wrapping protocol and library (e.g., finalized PQ-HPKE once `draft-ietf-hpke-pq` reaches RFC); **(2) Shared-budget E2EE (`#42`)** strictly requires a **finalized, independently reviewed group E2EE protocol and implementation** covering membership, authenticated epoch transitions with rollback rejection, and revocation (e.g., finalized PQ-MLS once `draft-ietf-mls-pq-ciphersuites` reaches RFC — never PQ-HPKE alone, never an ad-hoc `X25519` + `ML-KEM` pairing, and never assuming audited KEM primitives establish group-protocol assurance). Adopt **only** when all gate criteria below are met and user demand justifies the UX and 6-target CI cost. |

### 8.2 Actionable Architectural Gate Criteria for Future Cloud Hardening

Before opening or unblocking any future cloud encryption / PQ hardening implementation issue, every criterion below must be explicitly answered and signed off:

1. **Cloud provider confirmed:** Owner has completed [`docs/cloud-setup.html`](../cloud-setup.html) and confirmed Supabase or Firebase, target regions, and platform coverage (including Linux/Windows/Web).
2. **Threat-model scope locked:** Issue explicitly declares which tier it implements — **Phase A** (transport + RLS), **Phase B** (single-user symmetric 256-bit E2EE with randomly generated vault key transferred over a non-asymmetric channel), or **Phase C** (hybrid PQ asymmetric key wrapping and/or multi-user group E2EE) — documents exact plaintext metadata still required by the server, and explicitly states the Web client-delivery trust boundary.
3. **Empirical TLS 1.3 handshake verification recorded:** Fresh, endpoint- and stream/connection-correlated `openssl s_client`, `tshark` (TCP-only and QUIC/HTTP/3 where used, using visible SNI or client-side connection/keylog evidence when ECH encrypts SNI, captured on the appropriate OS interface/device capture point), and browser-specific captures (treating `nscurl` as a native Apple `URLSession` baseline, not Safari evidence) from Erwin's pinned Flutter/Dart SDK and every actual SDK/adapter path against each real cloud endpoint confirm that the **final non-HRR `ServerHello`** on a **successfully completed fresh handshake** selected `0x11ec` (`X25519MLKEM768`) — and document any platform, browser, or hop fallback honestly.
4. **Standards-tiered algorithm, nonce & protocol gate:**
   - *Transport & allowed symmetric/KDF primitives:* Use deployed, vetted `RFC 10024` hybrid TLS 1.3 (`X25519MLKEM768`) and allowed symmetric/KDF primitives (`XChaCha20-Poly1305` preferred for multi-device offline writes, `AES-256-GCM`, `HKDF-SHA-256/384`, `Argon2id`, ideally via vetted high-level envelope/AEAD APIs such as libsodium `secretbox`/`secretstream` or Tink AEAD). **Phase B `AES-256-GCM` nonce gate:** If `AES-256-GCM` is chosen, prove strict `(key, nonce)` uniqueness per key **even with per-record subkeys** across devices, edits, retries, and restores (and cap random 96-bit nonces at $\le 2^{32}$ messages per key per SP 800-38D); otherwise use `XChaCha20-Poly1305` or defer `AES-256-GCM` for that path.
   - *Phase C — Individually addressed key wrapping:* Requires finalized NIST FIPS 203/204/205 primitives inside a **finalized, independently audited hybrid PQ key-wrapping protocol and library** (e.g., finalized PQ-HPKE RFC) — zero custom primitives, zero custom combiners, zero ad-hoc `X25519` + `ML-KEM` pairings, and zero pre-FIPS Kyber/Dilithium drafts.
   - *Phase C — Multi-user shared budgets (`#42`):* Strictly requires a **finalized, independently reviewed group E2EE protocol and implementation** covering group membership, authenticated epoch transitions (with rollback rejection), and member revocation (e.g., finalized PQ-MLS RFC and an independently audited MLS library). Individually addressed key wrapping (PQ-HPKE) alone is **not** a substitute for a group protocol, and audited KEM primitives alone do **not** establish assurance for a group protocol implementation.
5. **Library audit & 6-platform CI proof:** Selected cryptographic library has a documented independent security audit / formal verification status, constant-time guarantee, measured binary/WASM size impact against Erwin's budget, and a verified build plan for all 6 GitHub Actions targets in [`docs/ci.md`](../ci.md) (never conflating FIPS algorithm implementation with FIPS 140-3 module validation of the shipped build).
6. **Crypto-agile envelope schema, anti-downgrade & freshness/completeness policy defined:**
   - Ciphertext envelopes include explicit `enc_version`, `alg_id`, `key_id`/epoch, and `nonce`, and **all of `enc_version`, `alg_id`, `key_id`/epoch, record ID, user/budget ID, and schema version are authenticated in the AEAD AAD** (preventing algorithm/key swapping and cross-record ciphertext substitution).
   - **Strict client-side anti-downgrade policy:** Once vault E2EE is enabled, the client refuses plaintext or lower-version envelopes and never uploads below the active version; the minimum accepted `enc_version` is persisted **locally** (never trusted from the server).
   - **Freshness & completeness boundary:** Explicitly state that per-record AEAD alone does **not** guarantee freshness or completeness against a malicious server; record rollback and silent omission of records/tombstones must either be explicitly documented as an accepted residual risk or mitigated with per-record monotonic version counters in AAD and/or signed/MACed sync manifests.
7. **Key transfer, recovery, device revocation & offline-epoch semantics specified:**
   - *Phase B multi-device key transfer:* The Phase B PQ claim holds **only** if the randomly generated 256-bit vault key reaches each device over a **non-asymmetric channel** (manual recovery-key entry or a local optical QR carrying the key or high-entropy symmetric transfer secret directly). Any server-relayed/network pairing using classical ECDH (`X25519`/`P-256`) or classical key wrapping is HNDL-vulnerable and moves the design into Phase C. OS cloud-keychain sync (iCloud Keychain / Google Password Manager) inherits the platform vendor's transport and escrow cryptography whose PQ status must not be assumed.
   - *Phase B recovery & lost/stolen device revocation:* Concrete, user-tested flows exist for high-entropy 256-bit recovery-kit backup (clearly distinguished from passphrase-based recovery and its offline-guessing risk), permanent-loss warnings, and **lost/stolen device revocation** (revoke device session server-side, rotate the vault key or KEK, re-encrypt records or re-wrap DEKs, and explicitly warn the user that data already synced to the revoked device remains exposed).
   - *Phase C shared-budget (`#42`) revocation & offline replay protection:* Specify out-of-band key verification, **epoch key rotation on member removal** (accurately scoped as **future-epoch confidentiality against a removed member who cannot obtain the new epoch key**, not a general post-compromise-security guarantee), **server/peer rejection of stale-epoch uploads**, and group-protocol/sync rules that **reject epoch rollback** (recognizing that authentication alone does not establish epoch freshness against a malicious server replaying an older authenticated epoch) and **hold queued offline uploads until the client can establish the current epoch**.
8. **Product-copy honesty review:** All UI copy, settings labels, and docs pass security review confirming zero claims that classical TLS, PQ TLS alone (for at-rest protection), classical asymmetric E2EE (including classical ECDH device pairing), OS cloud-keychain sync, passphrase-only vaults, or Web E2EE against a malicious app host provide full 256-bit post-quantum protection.

---

## 9. Authoritative References (`2026-12-12`)

### NIST Post-Quantum Cryptography Standards
- **NIST FIPS 203** — *Module-Lattice-Based Key-Encapsulation Mechanism Standard (`ML-KEM`)* (August 13, 2024): https://csrc.nist.gov/pubs/fips/203/final
- **NIST FIPS 204** — *Module-Lattice-Based Digital Signature Standard (`ML-DSA`)* (August 13, 2024): https://csrc.nist.gov/pubs/fips/204/final
- **NIST FIPS 205** — *Stateless Hash-Based Digital Signature Standard (`SLH-DSA`)* (August 13, 2024): https://csrc.nist.gov/pubs/fips/205/final
- **NIST SP 800-38D** — *Recommendation for Block Cipher Modes of Operation: Galois/Counter Mode (GCM)*: https://csrc.nist.gov/pubs/sp/800/38/d/final

### IETF RFCs & Active Drafts
- **RFC 8446** — *The Transport Layer Security (TLS) Protocol Version 1.3*: https://datatracker.ietf.org/doc/html/rfc8446
- **RFC 9954** — *Hybrid Key Exchange in TLS 1.3*: https://datatracker.ietf.org/doc/html/rfc9954
- **RFC 10024** — *Post-Quantum Traditional (PQ/T) Hybrid Key Agreement Mechanisms for TLS 1.3* (`X25519MLKEM768` `0x11ec`, published August 2026; formerly `draft-ietf-tls-ecdhe-mlkem`): https://datatracker.ietf.org/doc/html/rfc10024
- **RFC 5869** — *HMAC-based Extract-and-Expand Key Derivation Function (HKDF)*: https://datatracker.ietf.org/doc/html/rfc5869
- **RFC 8439** — *ChaCha20 and Poly1305 for IETF Protocols*: https://datatracker.ietf.org/doc/html/rfc8439
- **RFC 9106** — *Argon2 Memory-Hard Function for Password Hashing and Proof-of-Work Applications*: https://datatracker.ietf.org/doc/html/rfc9106
- **RFC 9180** — *Hybrid Public Key Encryption (HPKE)*: https://datatracker.ietf.org/doc/html/rfc9180
- **RFC 9420** — *The Messaging Layer Security (MLS) Protocol*: https://datatracker.ietf.org/doc/html/rfc9420
- **IETF Draft (Non-Final):** `draft-ietf-hpke-pq` (*Post-Quantum and Post-Quantum/Traditional Hybrid Algorithms for HPKE*): https://datatracker.ietf.org/doc/draft-ietf-hpke-pq/
- **IETF Draft (Non-Final):** `draft-ietf-mls-pq-ciphersuites` (*ML-KEM and Hybrid Cipher Suites for Messaging Layer Security*): https://datatracker.ietf.org/doc/draft-ietf-mls-pq-ciphersuites/
- **IRTF Draft (Non-Final, widely deployed):** `draft-irtf-cfrg-xchacha` (*XChaCha: eXtended-nonce ChaCha and AEAD_XChaCha20_Poly1305*): https://datatracker.ietf.org/doc/draft-irtf-cfrg-xchacha/

### Cloud Provider & Platform TLS Documentation
- **Cloudflare Post-Quantum Cryptography (Client-to-Edge):** https://developers.cloudflare.com/ssl/post-quantum-cryptography/
- **Cloudflare Post-Quantum Cryptography (Edge-to-Origin):** https://developers.cloudflare.com/ssl/post-quantum-cryptography/pqc-to-origin/
- **Google Cloud Load Balancing — Post-Quantum TLS (Frontend LB):** https://docs.cloud.google.com/load-balancing/docs/post-quantum-tls
- **Supabase Security & Network Architecture:** https://supabase.com/docs/guides/platform/security
- **Apple Support (122756) — Prepare your network for quantum-secure encryption in TLS (iOS 26 / macOS Tahoe 26):** https://support.apple.com/en-us/122756
- **Microsoft Learn — TLS Supported Groups in Windows 11 24H2 and later / Windows Server 2025:** https://learn.microsoft.com/en-us/windows/win32/secauthn/tls-supported-groups-in-windows-11-24h2-and-later
- **Dart `dart:io` `SecurityContext` / Bundled BoringSSL:** https://api.dart.dev/dart-io/SecurityContext-class.html

### Cryptographic Libraries Evaluated
- **Cryspen `libcrux` (Formally Verified ML-KEM in Rust/C/WASM):** https://github.com/cryspen/libcrux
- **RustCrypto `ml-kem` (FIPS 203):** https://github.com/RustCrypto/KEMs
- **AWS `aws-lc-rs`:** https://github.com/aws/aws-lc-rs
- **Open Quantum Safe `liboqs` (including prototyping/side-channel caveat):** https://github.com/open-quantum-safe/liboqs
- **OpenSSL 3.5 LTS Release Notes (FIPS 203/204/205):** https://github.com/openssl/openssl/releases/tag/openssl-3.5.0
- **BoringSSL:** https://boringssl.googlesource.com/boringssl/
