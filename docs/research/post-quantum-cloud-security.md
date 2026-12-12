# Post-Quantum Cloud Security Threat Model & Standardized Algorithm Feasibility

- **Status:** Research Only (Advisory — zero runtime or `pubspec.yaml` changes)
- **Cloud Status:** Blocked pending explicit owner provider confirmation ([`docs/cloud-setup.html`](../cloud-setup.html))
- **Snapshot Date:** `2026-12-12` (separates immutable cryptographic properties from provider/OS/library status as of this date)
- **Related Docs:** [`docs/product-spec.md`](../product-spec.md) (§§1, 3, 4.11, 4.14–4.15, 6) · [`docs/roadmap.md`](../roadmap.md) (`#15`, `#35`, `#40`–`#45`) · [`docs/ci.md`](../ci.md)

## 1. Executive Summary

Erwin is an **offline-first personal-finance app** across **6 platforms** (`Android`, `iOS`, `macOS`, `Linux`, `Windows`, `Web`). Optional cloud features (`#40`–`#45`) remain blocked until the owner selects a provider (Supabase or Firebase). Before any cloud SDK or encryption code is written, this document establishes an honest post-quantum (PQ) threat model and engineering feasibility baseline:

1. **No custom cryptography, no false PQ claims:** Erwin must never invent cryptographic primitives, hybrid combiners, or custom group E2EE protocols, and must never claim standard provider TLS or classical E2EE is post-quantum.
2. **Symmetric 256-bit E2EE is the highest-leverage PQ defense for single-user vaults:** A client-side 256-bit AEAD vault (`XChaCha20-Poly1305` or `AES-256-GCM`) derived from a client-held key (`Argon2id` + `HKDF`) is already quantum-resilient against Harvest-Now-Decrypt-Later (HNDL) and cloud-provider compromise — **without** introducing PQ KEM FFI/WASM complexity.
3. **Asymmetric PQ KEMs (`FIPS 203` `ML-KEM-768`) matter specifically where public-key key exchange or key wrapping occurs:** Client-to-edge TLS 1.3 (`X25519MLKEM768`) protects in-transit HNDL against passive network observers (not against a compromised cloud provider), while application-layer hybrid KEMs are needed only if Erwin later implements zero-knowledge multi-user shared-budget E2EE (`#42`) or asymmetrically wrapped multi-device keys.
4. **Verdict — No-Go for speculative PQC now; Phased / Conditional-Go for Phase 7:** Defer PQ KEM libraries until after cloud provider confirmation, prioritize transport verification + deny-by-default RLS/Security Rules + crypto-agile envelopes first (Phase A), optionally add symmetric 256-bit single-user E2EE second (Phase B), and gate hybrid PQ asymmetric/group E2EE on explicit architectural criteria (Phase C).

---

## 2. Hard Security Guardrails & Anti-Snake-Oil Policy

These rules are non-negotiable for all future cloud and security issues (`#40`–`#45`):

| Rule | Explicitly Prohibited | Required Standard Practice |
| :--- | :--- | :--- |
| **Zero Custom Cryptography** | Designing custom ciphers, AEAD modes, hybrid KEM combiners, KDF constructions, or ad-hoc multi-user group key protocols. | Use strictly finalized NIST/IETF standards and vetted, audited library implementations. |
| **No False TLS PQ Claims** | Claiming standard classical provider TLS (ECDHE/RSA) is post-quantum. | Verify negotiated TLS 1.3 hybrid groups (`X25519MLKEM768`) empirically at runtime on Erwin's pinned Dart/Flutter SDK and target browsers. |
| **No Transport/At-Rest Conflation** | Claiming hybrid PQ TLS protects cloud-stored financial data against a compromised provider, DB/backup leak, rogue insider, or legal compulsion. | State clearly that TLS terminates at the provider edge/origin; at-rest confidentiality against the provider requires client-side E2EE. |
| **No Classical-as-PQ E2EE Claims** | Claiming classical client-side E2EE (e.g., `X25519`-wrapped Data Encryption Keys stored on the server) is post-quantum. | Classify classical public-key wrapping as **HNDL-vulnerable**; only pure symmetric 256-bit E2EE (no server-stored asymmetric wrapping) or standardized hybrid PQ KEM wrapping provides PQ confidentiality. |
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
| **Compromised cloud provider / DB or backup leak / rogue insider / legal compulsion** | At rest (provider storage) | **Immediate if server stores plaintext or classically wrapped keys** | Client-side E2EE with 256-bit symmetric vault key (single-user) or hybrid PQ KEM wrapping (multi-user) | Provider-managed disk/volume encryption (AES-256 at storage layer) and hybrid PQ TLS (terminates before DB) |
| **Misconfigured RLS / Firestore Security Rules / broken authz** | At rest & API | **Immediate (classical, highest near-term probability)** | Deny-by-default RLS / Security Rules, automated authz tests, defense-in-depth client E2EE | Transport TLS alone |
| **Malicious or revoked shared-budget member (`#42`)** | Application / Group | **Immediate (classical) + HNDL if old wrapped group keys leak** | Epoch key rotation on member removal (forward secrecy for *future* writes) + out-of-band key verification | Cryptography cannot un-decrypt records a member already legitimately viewed while authorized |
| **Compromised endpoint (malware, stolen unlocked device, weak passphrase)** | Client device | **Immediate (classical, highest real-world risk)** | OS keystore/biometric protection, strong KDF (`Argon2id`), minimal local secret exposure | Any PQ TLS or PQ E2EE (plaintext exists in client memory during use) |

### 3.3 At-Rest Storage Distinction (Three Distinct Tiers)

1. **Provider-managed encryption at rest (Baseline):** Supabase (Postgres/AWS EBS) and Firebase (Cloud Firestore/Google-managed KMS) encrypt disks and backups with AES-256. This protects against physical media theft, **not** against database dumps via compromised credentials, provider insiders, misconfigured RLS/Security Rules, or compelled disclosure.
2. **Single-user symmetric client-side vault encryption:** Each record payload is encrypted locally with a 256-bit AEAD (`XChaCha20-Poly1305` or `AES-256-GCM`) under a key derived on-device (`Argon2id` + `HKDF`) from a user-held recovery secret or passphrase. Because **no asymmetric key-wrapping ciphertext is stored on the server**, this tier is **already quantum-resilient against HNDL and provider compromise** using mature, universally available symmetric primitives.
3. **Asymmetrically wrapped keys stored on the server (Multi-device / Multi-user E2EE):** If the server stores Data Encryption Keys (DEKs) or shared-budget keys wrapped to device/user public keys (e.g., `X25519`), a database leak exposes those wrapped keys to **at-rest HNDL** — an attacker with a future CRQC can break the classical wrapping and recover the symmetric DEK. Closing that gap requires **hybrid PQ KEM wrapping** (`X25519 + ML-KEM-768`).

### 3.4 Multi-User Shared Budgets (`#42`) Threat Nuances

- **Unavoidable plaintext metadata:** For server-side authorization (Postgres RLS or Firestore Security Rules) and delta sync to function, the server must see routing and access-control metadata: `budget_id`, `member_uid` list, member roles, `updated_at` / sync cursors, and record sizes. E2EE protects transaction amounts, notes, categories, and budget names, not the existence of the shared budget or its membership graph.
- **Key verification (MITM / key-substitution risk):** If the cloud provider acts as an untrusted public-key directory, a compromised server can substitute a member's public key during invite/join and silently read shared-budget writes. True zero-trust group E2EE requires out-of-band key verification (e.g., safety numbers / QR fingerprint scan) or key-transparency infrastructure — adding meaningful UX friction.
- **Revocation semantics:** Removing a member from a shared budget must revoke server RLS access immediately and rotate the group key to a new epoch so the removed member cannot decrypt **future** writes. Revocation **never** erases historical data the member already decrypted while authorized.

### 3.5 Key-Recovery & Device-Loss Tradeoffs

Personal finance users often lose phones or forget passphrases. In practice, **accidental permanent data loss** and **classical account/endpoint compromise** are far higher-probability near-term risks than a CRQC:

| Recovery Model | Protects Against Provider Compromise? | Permanent Loss Risk on Device Loss? | Operational & Security Tradeoff |
| :--- | :--- | :--- | :--- |
| **Server-managed keys (No client E2EE)** | No | Low (standard OAuth/email recovery) | Simplest UX; relies on provider RLS, auth security, and PQ TLS in transit. |
| **User-held Recovery Key / Passphrase (Pure Zero-Knowledge)** | Yes | **High** (lost secret = irrecoverable cloud backup; local device still works offline) | Strongest confidentiality; requires clear printable/copyable recovery kit UX and explicit warnings. |
| **OS Keychain / Cloud Keychain Sync (iCloud Keychain / Google Password Manager)** | Partial (shifts trust from Erwin's cloud DB to Apple/Google keychain) | Low–Medium (within same ecosystem; awkward cross-OS e.g., Linux ↔ iOS) | Pragmatic for mobile/macOS, but uneven across Linux/Windows/Web. |
| **Hardware-backed HSM / Passkey PRF Escrow** | Conditional (depends on HSM/passkey provider model) | Medium | Complex cross-platform support across 6 Flutter targets; WebAuthn PRF support still uneven on desktop native apps. |

---

## 4. Standardized Algorithms & Hybrid Constructions

Erwin permits **only** finalized NIST PQC standards and vetted symmetric/KDF primitives. Pre-FIPS draft variants (e.g., `CRYSTALS-Kyber` round-3, `X25519Kyber768Draft00`, `CRYSTALS-Dilithium` draft) are **strictly prohibited** due to wire-format and domain-separation incompatibilities.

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
| **`X25519MLKEM768`** (TLS 1.3 hybrid group, IANA `0x11ec` / 4588) | IETF `draft-ietf-tls-ecdhe-mlkem` *(Draft / RFC track; IANA-assigned & production-deployed)* | Client share 1,216 B; Server share 1,120 B | Default hybrid PQ TLS 1.3 key exchange; remains secure if either `X25519` or `ML-KEM-768` holds. |
| **`SecP256r1MLKEM768`** (`0x11eb`) / **`SecP384r1MLKEM1024`** (`0x11ed`) | IETF `draft-ietf-tls-ecdhe-mlkem` *(Draft / RFC track; IANA-assigned)* | NIST curve + ML-KEM hybrid | Alternative for FIPS-140 / enterprise TLS policies requiring NIST curves over X25519. |
| **Hybrid HPKE (`X-Wing` / `MLKEM768-X25519`)** | IETF `draft-ietf-hpke-pq` *(Draft — not yet finalized RFC)* | Combines `X25519` + `ML-KEM-768` into RFC 9180 HPKE | Candidate standard for future Phase C asymmetric key wrapping — **wait for finalized RFC / audited library support**. |
| **AES-256-GCM** | **Finalized** (NIST SP 800-38D) | 256-bit key, 96-bit nonce, 128-bit tag | Hardware-accelerated (AES-NI/ARMv8); **strict nonce uniqueness required** (derive per-record subkeys via HKDF or use counter nonces, never reuse random 96-bit nonces at scale). |
| **XChaCha20-Poly1305** | `draft-irtf-cfrg-xchacha` *(Extended-nonce variant of finalized RFC 8439; widely deployed in libsodium/NaCl)* | 256-bit key, 192-bit nonce, 128-bit tag | **Preferred for offline-first multi-device random nonces** (192-bit nonce eliminates practical birthday collision risk without device coordination); fast in software across all targets. |
| **HKDF-SHA-256 / HKDF-SHA-384** | **Finalized** (RFC 5869) | 256-bit / 384-bit digest | Domain-separated key derivation (`info` string bound to schema version, user/budget ID, and purpose); SHA-384 adds extra quantum collision margin. |
| **Argon2id** | **Finalized** (RFC 9106) | Configurable memory/time/parallelism | Password/passphrase-to-vault-key derivation (must tune memory parameter conservatively for mobile + Web WASM constraints). |

### 4.3 Non-Finalized / Pending PQC Specifications (Do Not Adopt Yet)

- **NIST FN-DSA (FALCON, planned FIPS 206):** Not yet finalized; floating-point constant-time implementation hazards make it unsuitable for cross-platform app adoption today.
- **NIST HQC:** Selected by NIST as a non-lattice KEM backup, still in draft standardization.
- **IETF PQ-MLS (`draft-ietf-mls-extensions` / PQ ciphersuites for RFC 9420):** Active standardization for post-quantum group messaging; monitor for Phase C (`#42`) rather than inventing custom group ratchets.
- **Obsolete pre-FIPS drafts (`X25519Kyber768Draft00` `0x6399`, Kyber-768 Round-3):** Deprecated; must not be targeted or hardcoded.

---

## 5. Transport vs. Application Layer Reality Audit

Hybrid PQ TLS 1.3 (`X25519MLKEM768`) protects **only** the network hop between the client and the TLS-terminating edge. It does **not** protect data after TLS termination inside a cloud provider's load balancer, API gateway, database, or backups.

### 5.1 Cloud Provider & Edge TLS 1.3 Hybrid PQ Status (`2026-12-12`)

*Provider rollouts vary by region, plan tier, and endpoint type; treat this table as a dated snapshot that must be verified empirically before Phase 7 launch.*

| Provider / Edge | Client-to-Edge `X25519MLKEM768` | Edge-to-Origin / Direct DB TLS | Critical Architectural Caveats |
| :--- | :--- | :--- | :--- |
| **Cloudflare** (Edge / Reverse Proxy / Workers) | **Widely enabled by default** on proxied HTTPS edges (migrated from `X25519Kyber768Draft00` to `X25519MLKEM768`). | Supports PQ origin connections where origin TLS stack supports it; otherwise falls back to classical TLS behind Cloudflare. | TLS terminates at Cloudflare edge; plaintext is visible to Cloudflare Workers/WAF unless application-layer E2EE is used. |
| **Google Cloud / Firebase** (Google Front End — Auth, Firestore, Cloud Functions, Hosting) | **Widely enabled** on Google Front End (GFE) / Google Cloud Load Balancing via BoringSSL (`X25519MLKEM768`). | Internal Google RPC encryption (ALTS) is provider-managed and opaque to clients. | TLS terminates at GFE; Firebase services process plaintext documents/rules unless client-side E2EE is used. Also note: official FlutterFire plugins lack broad Linux desktop support ([`docs/cloud-setup.html`](../cloud-setup.html)). |
| **Supabase** (REST / Auth / Realtime API + Postgres / Supavisor) | **HTTPS API (`*.supabase.co`)** is fronted by Cloudflare (inherits Cloudflare edge `X25519MLKEM768` when client offers it). | **Direct Postgres / Supavisor (`5432`/`6543`)** bypasses Cloudflare HTTP proxy and depends on Postgres/OpenSSL server build (commonly classical TLS 1.3 unless explicitly upgraded to OpenSSL 3.5+). | Erwin clients should use HTTPS REST/Edge endpoints rather than direct Postgres connections; TLS still terminates before Postgres executes RLS queries. |

### 5.2 6-Platform Flutter Client TLS Stack Audit (`2026-12-12`)

A critical Flutter-specific pitfall: **standard Dart HTTP clients (`dart:io` `HttpClient`, `package:http` default `IOClient`, `dio` default adapter) do NOT use the host OS TLS stack on Android, iOS, macOS, Linux, or Windows.** They use the **BoringSSL** statically bundled inside the Dart/Flutter runtime (Erwin currently pins Flutter `3.50.3` / Dart `3.14.3` per [`docs/ci.md`](../ci.md)).

| Erwin Target | Default Flutter/Dart HTTP Stack (`dart:io`) | Platform-Native HTTP/TLS Alternative | Hybrid PQ TLS 1.3 (`X25519MLKEM768`) Reality (`2026-12-12`) |
| :--- | :--- | :--- | :--- |
| **Android** | Dart bundled **BoringSSL** | `cronet_http` (Cronet/BoringSSL) or Android `Conscrypt` | Both modern Dart BoringSSL and Cronet track Google's BoringSSL `X25519MLKEM768`; older Android OS `Conscrypt` versions lag without Google Play Services updates. |
| **iOS** | Dart bundled **BoringSSL** | `cupertino_http` (`URLSession` / `Network.framework`) | Apple `Network.framework` added `X25519MLKEM768` support on modern iOS (iOS 26 / late iOS 18+ opt-in/rollout); Dart's bundled BoringSSL behavior is independent of iOS version and **must be verified directly**. |
| **macOS** | Dart bundled **BoringSSL** | `cupertino_http` (`URLSession` / `Network.framework`) | Same split as iOS: Dart `dart:io` uses bundled BoringSSL, whereas `cupertino_http` tracks macOS `Network.framework` (and inherits system proxies/enterprise roots). |
| **Linux** | Dart bundled **BoringSSL** | System `libssl` (OpenSSL 3.0–3.5+) / GnuTLS (only if using FFI/native client) | **Major distro skew:** Ubuntu 22.04/24.04 & Debian 12 ship OpenSSL 3.0.x (no native ML-KEM); OpenSSL 3.5+ LTS is only on newer distros. Dart's bundled BoringSSL avoids distro OpenSSL skew, but its enabled TLS groups must be tested empirically. |
| **Windows** | Dart bundled **BoringSSL** | Windows `SChannel` / `SymCrypt` (via WinHTTP/WinINet) | Microsoft SymCrypt/SChannel added ML-KEM support on recent Windows 11 / Server builds; Dart `dart:io` bypasses SChannel and uses bundled BoringSSL. |
| **Web** | **Browser-controlled TLS** (`fetch` / `XMLHttpRequest`) | N/A (app cannot choose or inspect TLS groups from JS/WASM) | Chrome/Edge (BoringSSL), Firefox (NSS), and Safari (recent Apple TLS) negotiate `X25519MLKEM768` automatically against supporting edges. Erwin has zero control over outdated user browsers. |

> **Important Dart `dart:io` caveat:** Even when Dart's bundled BoringSSL library *contains* `X25519MLKEM768` code, `dart:io` `SecurityContext` may or may not advertise `X25519MLKEM768` in the TLS ClientHello `supported_groups` / `key_share` extensions depending on the exact Dart SDK build flags and `SSL_CTX_set1_groups_list` defaults. **Never assume** PQ TLS is active without capturing a real handshake from Erwin's pinned Flutter SDK.

### 5.3 Concrete Runtime Handshake Verification Procedure

Before making any transport-layer PQ claim in Phase 7, execute and record these checks against the actual chosen cloud endpoint using Erwin's pinned Flutter SDK (`3.50.3` / Dart `3.14.3` or later):

1. **Endpoint baseline check (CLI):** Confirm the cloud endpoint actually accepts `X25519MLKEM768` (using OpenSSL 3.5+ or BoringSSL `bssl client`):
   ```bash
   openssl s_client -connect <your-cloud-host>:443 -tls1_3 -groups X25519MLKEM768 </dev/null 2>&1 | grep -E "Protocol|Cipher|Peer Temp Key|Server Temp Key|Negotiated TLS1.3 group"
   ```
   Confirm output reports `TLSv1.3` and negotiated group `X25519MLKEM768` (not fallback `X25519` or `P-256`).
2. **Dart `dart:io` runtime handshake capture (Native targets):** Run a minimal Dart `HttpClient` GET request from Erwin's pinned Flutter/Dart toolchain to `<your-cloud-host>:443` (and a known PQ diagnostic endpoint such as `https://pq.cloudflareresearch.com/cdn-cgi/trace`, checking `kex=X25519MLKEM768`) while capturing the TLS handshake with `tshark`:
   ```bash
   tshark -i any -f "tcp port 443" -Y "tls.handshake.type == 1 || tls.handshake.type == 2" \
     -T fields -e tls.handshake.type -e tls.handshake.extensions_supported_group -e tls.handshake.extensions_key_share_group
   ```
   Verify ClientHello (`type == 1`) offers `0x11ec` (`X25519MLKEM768`) and ServerHello (`type == 2`) selects `0x11ec`. If Dart `dart:io` does **not** negotiate `0x11ec`, document the gap honestly (or evaluate `cronet_http`/`cupertino_http` on mobile/macOS) rather than claiming PQ TLS.
3. **Web browser verification:** Load the endpoint in Chrome, Firefox, and Safari and inspect **DevTools → Security → Connection** (or `cdn-cgi/trace` on Cloudflare-fronted origins) to verify `X25519MLKEM768`.

---

## 6. Audited Library & 6-Platform Flutter Feasibility Matrix

If Erwin ever adopts application-layer hybrid PQ cryptography (Phase C), the library must work cleanly across **all 6 targets** in Erwin's GitHub Actions build matrix ([`docs/ci.md`](../ci.md): `ubuntu-latest` for Android/Linux/Web, `macos-latest` for iOS/macOS, `windows-latest` for Windows).

### 6.1 Library Evaluation Summary (`2026-12-12`)

- **Rust via `dart:ffi` / `flutter_rust_bridge` (Native) + `wasm-bindgen` (Web):**
  - **`libcrux` (Cryspen):** Formally verified (hax/F*) `ML-KEM-768` implementation in Rust with constant-time proofs and `no_std`/WASM compatibility. Highest mathematical assurance among Rust PQC options, though smaller ecosystem footprint than OpenSSL/BoringSSL.
  - **RustCrypto `ml-kem` (+ `x25519-dalek`, `chacha20poly1305`, `aes-gcm`, `argon2`):** Pure Rust, ergonomic `no_std` + WASM support, FIPS 203 compliant. **Honest audit caveat:** while core classical RustCrypto crates (`aes-gcm`, `chacha20poly1305`) have mature third-party audits, the newer `ml-kem` crate has less extensive independent side-channel audit history than `libcrux` or `aws-lc-rs`.
  - **`aws-lc-rs`:** Backed by AWS-LC (BoringSSL fork) with FIPS 140-3 focus and strong constant-time assembly, **but** requires C/C++/CMake/NASM cross-compilation on all 5 native targets and does **not** compile cleanly to `wasm32-unknown-unknown` for Flutter Web.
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

| Option | Android | iOS | macOS | Linux | Windows | Web (WASM / JS) | Audit & Side-Channel Maturity | Approx. Size Impact (per target) | CI / Build Complexity (`docs/ci.md`) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :--- | :--- | :--- |
| **Rust (`libcrux` / `ml-kem`) via FFI + WASM** | Yes | Yes | Yes | Yes | Yes | **Yes** (`wasm32`) | High (`libcrux` formal verification) / Maturing (`ml-kem`) | ~200 KB–1.2 MB (stripped) | **Medium–High** (adds Rust toolchain, Android NDK, iOS/macOS targets, `wasm-pack` to 6-target CI) |
| **Rust (`aws-lc-rs`) via FFI** | Yes | Yes | Yes | Yes | Yes | **No** (needs separate WASM impl) | **High** (AWS-LC FIPS/asm) | ~1.5–4 MB | **High** (Rust + C/CMake/NASM + separate Web crypto stack) |
| **`liboqs` (C via `dart:ffi` + Emscripten)** | Yes | Yes | Yes | Yes | Yes | Partial (Emscripten WASM) | **Low–Medium** (explicit upstream prototyping/side-channel caveat) | ~300 KB (single-alg stripped) to 5+ MB (full) | **High** (C/CMake cross-compile across 5 native targets + Emscripten) |
| **BoringSSL (Direct FFI)** | Risky | Risky | Risky | Risky | Risky | **No** | **High** (Google prod) | ~1–3 MB | **Very High / Fragile** (no stable ABI + symbol collision with Dart's BoringSSL) |
| **OpenSSL 3.5+ (LTS via FFI)** | Complex | Complex | Complex | Skewed | Complex | **No** | **High** (widely audited LTS) | ~3–6+ MB | **Very High** (C cross-build on 5 targets + Linux distro skew + no Web) |
| **Pure Dart (`cryptography` / `pointycastle`)** | Classical only | Classical only | Classical only | Classical only | Classical only | Classical only | **Unsuitable for PQC** (no audited constant-time ML-KEM) | Minimal (<100 KB) | **Low** (no native toolchain) |
| **WebCrypto + Native Platform Crypto (Symmetric Phase B)** | Yes (`AES-GCM` / `XChaCha20`) | Yes | Yes | Yes | Yes | **Yes** (WebCrypto + small WASM for Argon2id/XChaCha20 if needed) | **High** (mature symmetric primitives) | Minimal–Low | **Low–Medium** (avoids PQ KEM complexity entirely) |

**Engineering takeaway:** If Erwin needs application-layer **hybrid PQ KEM** in the future (Phase C), **Rust (`libcrux` or an independently audited RustCrypto `ml-kem`) compiled to native FFI + `wasm32`** is the only single-codebase path that cleanly covers all 6 Erwin platforms without symbol collisions, distro OpenSSL skew, or `liboqs` prototyping caveats. However, adding a Rust + NDK + WASM toolchain to Erwin's 6-platform GitHub Actions matrix (`docs/ci.md`) is a major CI and maintenance commitment that should **not** be taken on before Phase 7 cloud requirements justify it.

---

## 7. Impact on Erwin Cloud Features

Client-side E2EE (whether symmetric 256-bit or hybrid PQ) directly affects how cloud features (`#40`–`#45`) work:

| Erwin Feature | Issue | Impact of Client-Side E2EE (Symmetric or Hybrid PQ) | Recommended Design Posture |
| :--- | :---: | :--- | :--- |
| **Global Search** | `#35`, `#41` | Server cannot run SQL `ILIKE`/full-text search over encrypted transaction notes, merchants, or categories. | **Minimal impact — Erwin's offline-first advantage.** Because Erwin already syncs and indexes records locally for offline Unicode/diacritic search (`#35`), search runs 100% locally on decrypted data. Server only needs plaintext sync metadata (`id`, `updated_at`, `deleted_at`, `cursor`) for delta sync. |
| **Shared Budgets** | `#42` | Server cannot sum contributions or validate category names; requires group key distribution, key verification (safety numbers/QR to stop server MITM), and epoch key rotation on member revocation. Plaintext membership metadata (`budget_id`, `member_uid`, `role`) remains visible to the server for RLS/Security Rules. | **High complexity.** Launch `#42` with strict deny-by-default RLS/Security Rules and verified PQ TLS first; treat zero-knowledge E2EE shared budgets as a distinct, opt-in Phase C milestone using standardized hybrid KEM / PQ-MLS rather than ad-hoc group crypto. |
| **Push Notifications** | `#43` | Server cannot inspect encrypted spending totals or budget limits to trigger threshold alerts server-side. | Align with [`docs/product-spec.md`](../product-spec.md) §4.11: keep threshold evaluation **local on-device** (in-app warnings + OS local notifications). For shared-budget cloud pushes, send **opaque wake notifications** ("New activity in a shared budget") that trigger local fetch + decrypt + local alert evaluation (noting iOS/Android background-wake delivery limits). |
| **Auth, Multi-Device Sync & Key Recovery** | `#40`, `#41` | Standard OAuth/email login authenticates the user to the cloud DB, **not** to a zero-knowledge vault key. Adding a second device requires entering a recovery key/passphrase, scanning a device-to-device pairing QR, or syncing via OS keychain. | Clearly separate **Account Authentication** (Google/Apple/Email) from optional **Vault Encryption** (opt-in with explicit recovery-kit confirmation so users understand Erwin cannot reset a lost vault key). |
| **Live Investment Prices & Open Banking** | `#44`, `#45` | Market-data proxies (`#44`) must see queried tickers; licensed PSD2/Open Banking proxies (`#45`) necessarily see consented bank feeds during ingestion. | Be honest in UX: E2EE protects Erwin's synced vault *after* local ingestion, not external third-party market-data or bank API calls. |

---

## 8. Recommendation (Go / No-Go / Phased) & Architectural Gate Criteria

### 8.1 Verdict

| Decision Track | Verdict | Rationale |
| :--- | :---: | :--- |
| **Immediate PQC or custom crypto implementation (Pre-Phase 7)** | **NO-GO** | Cloud provider is unselected (`blocked:cloud`); adding Rust/C PQC toolchains to 6-target CI now violates YAGNI and risks premature lock-in before cloud schemas exist. |
| **Phase A — Transport Verification, RLS & Crypto-Agile Envelopes** *(Launch baseline for `#40`–`#42`)* | **GO (with Phase 7)** | Empirically verify `X25519MLKEM768` on client-to-edge TLS, enforce deny-by-default RLS/Security Rules, and include versioned envelope metadata (`enc_version`, `alg_id`, `key_id`, `nonce`) in synced record schemas from day one so future E2EE needs no destructive migration. |
| **Phase B — Optional Single-User 256-bit Symmetric Vault E2EE** *(Follow-up after `#41`)* | **CONDITIONAL GO** | Highest security-per-complexity ratio: `XChaCha20-Poly1305` (or `AES-256-GCM`) + `Argon2id` + `HKDF-SHA-256/384` achieves **quantum-resilient at-rest confidentiality** against HNDL and provider compromise **without** any PQ KEM library or group key-management complexity. Requires explicit user opt-in and recovery-kit UX. |
| **Phase C — Hybrid PQ Asymmetric / Multi-User Shared-Budget E2EE** *(Future hardening after `#42`)* | **CONDITIONAL / DEFERRED** | Adopt `X25519 + ML-KEM-768` (and `ML-DSA-65` if long-lived identity signing is needed) via an audited Rust (`libcrux` / audited `ml-kem`) FFI + WASM module **only** when all gate criteria below are met and user demand justifies the UX (key verification, recovery) and 6-target CI cost. |

### 8.2 Actionable Architectural Gate Criteria for Future Cloud Hardening

Before opening or unblocking any future cloud encryption / PQ hardening implementation issue, every criterion below must be explicitly answered and signed off:

1. **Cloud provider confirmed:** Owner has completed [`docs/cloud-setup.html`](../cloud-setup.html) and confirmed Supabase or Firebase, target regions, and platform coverage (including Linux/Windows/Web).
2. **Threat-model scope locked:** Issue explicitly declares which tier it implements — **Phase A** (transport + RLS), **Phase B** (single-user symmetric 256-bit E2EE), or **Phase C** (multi-user hybrid PQ E2EE) — and documents exact plaintext metadata still required by the server.
3. **Empirical TLS 1.3 handshake verification recorded:** Actual `tshark` / `openssl s_client` / browser captures from Erwin's pinned Flutter/Dart SDK against the real cloud endpoint confirm whether `X25519MLKEM768` is negotiated (and document any platform fallback honestly).
4. **Standards-only algorithm selection:** Uses only finalized NIST FIPS 203/204/205 and vetted symmetric/KDF primitives (`XChaCha20-Poly1305` / `AES-256-GCM`, `HKDF-SHA-256/384`, `Argon2id`) — zero custom primitives, zero custom combiners, zero pre-FIPS Kyber/Dilithium drafts.
5. **Library audit & 6-platform CI proof:** Selected cryptographic library has a documented independent security audit / formal verification status, constant-time guarantee, acceptable binary/WASM size budget, and a verified build plan for all 6 GitHub Actions targets in [`docs/ci.md`](../ci.md).
6. **Crypto-agile envelope schema defined:** Ciphertext envelopes include explicit version, algorithm identifier, key/epoch ID, nonce, and Associated Authenticated Data (AAD) binding record ID, user/budget ID, and schema version to prevent cross-record ciphertext substitution.
7. **Key recovery & revocation UX specified:** Concrete, user-tested flows exist for recovery-kit backup, permanent-loss warnings, multi-device onboarding, and (for Phase C) out-of-band key verification and epoch key rotation on member removal.
8. **Product-copy honesty review:** All UI copy, settings labels, and docs pass security review confirming zero claims that classical TLS, PQ TLS alone (for at-rest protection), or classical asymmetric E2EE is post-quantum.

---

## 9. Authoritative References (`2026-12-12`)

### NIST Post-Quantum Cryptography Standards
- **NIST FIPS 203** — *Module-Lattice-Based Key-Encapsulation Mechanism Standard (`ML-KEM`)* (August 13, 2024): https://csrc.nist.gov/pubs/fips/203/final
- **NIST FIPS 204** — *Module-Lattice-Based Digital Signature Standard (`ML-DSA`)* (August 13, 2024): https://csrc.nist.gov/pubs/fips/204/final
- **NIST FIPS 205** — *Stateless Hash-Based Digital Signature Standard (`SLH-DSA`)* (August 13, 2024): https://csrc.nist.gov/pubs/fips/205/final
- **NIST SP 800-38D** — *Recommendation for Block Cipher Modes of Operation: Galois/Counter Mode (GCM)*: https://csrc.nist.gov/pubs/sp/800/38/d/final

### IETF RFCs & Active Drafts
- **RFC 8446** — *The Transport Layer Security (TLS) Protocol Version 1.3*: https://datatracker.ietf.org/doc/html/rfc8446
- **RFC 5869** — *HMAC-based Extract-and-Expand Key Derivation Function (HKDF)*: https://datatracker.ietf.org/doc/html/rfc5869
- **RFC 8439** — *ChaCha20 and Poly1305 for IETF Protocols*: https://datatracker.ietf.org/doc/html/rfc8439
- **RFC 9106** — *Argon2 Memory-Hard Function for Password Hashing and Proof-of-Work Applications*: https://datatracker.ietf.org/doc/html/rfc9106
- **RFC 9180** — *Hybrid Public Key Encryption (HPKE)*: https://datatracker.ietf.org/doc/html/rfc9180
- **RFC 9420** — *The Messaging Layer Security (MLS) Protocol*: https://datatracker.ietf.org/doc/html/rfc9420
- **IETF Draft (Non-Final):** `draft-ietf-tls-ecdhe-mlkem` (*Hybrid key exchange in TLS 1.3 using ML-KEM*, IANA `X25519MLKEM768` `0x11ec`): https://datatracker.ietf.org/doc/draft-ietf-tls-ecdhe-mlkem/
- **IETF Draft (Non-Final):** `draft-ietf-hpke-pq` (*Post-Quantum and Post-Quantum/Traditional Hybrid Algorithms for HPKE*): https://datatracker.ietf.org/doc/draft-ietf-hpke-pq/
- **IRTF Draft (Non-Final, widely deployed):** `draft-irtf-cfrg-xchacha` (*XChaCha: eXtended-nonce ChaCha and AEAD_XChaCha20_Poly1305*): https://datatracker.ietf.org/doc/draft-irtf-cfrg-xchacha/

### Cloud Provider & Platform TLS Documentation
- **Cloudflare Post-Quantum Cryptography:** https://developers.cloudflare.com/ssl/post-quantum-cryptography/
- **Google Cloud / BoringSSL Post-Quantum TLS:** https://cloud.google.com/blog/products/identity-security/post-quantum-cryptography-in-cloud-kms-and-tls
- **Supabase Security & Network Architecture:** https://supabase.com/docs/guides/platform/security
- **Dart `dart:io` `SecurityContext` / Bundled BoringSSL:** https://api.dart.dev/dart-io/SecurityContext-class.html

### Cryptographic Libraries Evaluated
- **Cryspen `libcrux` (Formally Verified ML-KEM in Rust/C/WASM):** https://github.com/cryspen/libcrux
- **RustCrypto `ml-kem` (FIPS 203):** https://github.com/RustCrypto/KEMs
- **AWS `aws-lc-rs`:** https://github.com/aws/aws-lc-rs
- **Open Quantum Safe `liboqs` (including prototyping/side-channel caveat):** https://github.com/open-quantum-safe/liboqs
- **OpenSSL 3.5 LTS Release Notes (FIPS 203/204/205):** https://github.com/openssl/openssl/releases/tag/openssl-3.5.0
- **BoringSSL:** https://boringssl.googlesource.com/boringssl/
