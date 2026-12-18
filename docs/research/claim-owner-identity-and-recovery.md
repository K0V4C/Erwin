# Factory Claim Owner Identity and Interrupted Job Recovery

> **Issue:** #69 — Research: Make factory claim owners identifiable and interrupted jobs recoverable  
> **Status:** Research Only — No Design Selected (awaiting `@K0V4C` and `@TeodorDjelic` review)  
> **Surfaces:** `security`  
> **Guardrails:** Strictly docs-only. Zero production claim, script (`factory/bin/`), config, `app/`, or `docs/decisions.md` changes; zero premature implementation tickets; zero credential collection, host-detail exposure, or age-based claim stealing.

---

## 1. Case Study: The `#68` Handoff Failure Mode (Sanitized)

**Observed Repository Facts:** Issue `#68` (*Research: Choose a messaging board for the Erwin team and factory agents*) entered `spec-approval`, posted its spec via `factory/bin/github request-spec-signoff`, applied `factory:spec-review`, and retained its remote lease at `refs/heads/factory-claims/issue-68`.

Under the current v1 schema (`factory/bin/issue_claim.py:new_record` and `git`), the remote claim commit stores only an empty tree, hardcoded commit author/committer `Erwin Factory <factory@localhost>`, and a JSON message (where `head` is always `cfg.branch_prefix + job` = `factory/<job-id>`, and `dispatch` generates `<job-id>` as `issue-<N>-<32-hex>`):

```json
{
  "repo": "K0V4C/Erwin", "issue": 68, "job": "issue-68-<32-hex>",
  "run": "<32-hex>", "owner": "<32-hex-worker-id>",
  "created_at": "<utc-iso8601>", "head": "factory/issue-68-<32-hex>", "base": "main"
}
```

Rich operational state (`factory/jobs/<job-id>/job.json`, `factory/jobs/.claims/<sha256(job)>.json`, `factory/jobs/.claims/worker-id`, and `checkpoint.md`) exists **only inside the owning checkout** (gitignored under `factory/jobs/`). No machine paths, hostnames, OS usernames, IPs, or raw local files are published.

| Question During `#68` Handoff | What v1 Remote Claim Proved | What Operators Could Not Determine |
| --- | --- | --- |
| **Checkout lease exclusivity** | Exact checkout UUID (`owner`), run UUID (`run`), and claim commit `sha` holding `refs/heads/factory-claims/issue-68`. | — (This part worked as designed.) |
| **Responsible human / App** | Nothing; commit author is always `Erwin Factory <factory@localhost>` and `owner` is an opaque 32-hex UUID (`issue_claim.py:worker_id`). | Which maintainer (`@K0V4C`, `@TeodorDjelic`) or GitHub App/bot installation owned the checkout holding the lease. |
| **Worker / coordinator liveness** | Nothing; only `created_at` (which must never imply abandonment). | Whether the coordinator was actively waiting, cleanly paused, crashed, or permanently gone. |
| **Approval monitoring** | Nothing; `request-spec-signoff` pings owners to add `factory:spec-approved` or reply `approve spec`, with no watcher metadata. | Who (if anyone) was watching `#68` to detect approval and transition `spec-approval -> build`. |

---

## 2. Current Factory Claim & Recovery Trace (Observed Repository Facts)

### 2.1 Admission Path

1. **Queue scan (`factory/bin/dispatch:dispatch` -> `factory/bin/github:cmd_queue`):** Serialized under `factory/jobs/.dispatch/scan.lock`. Reconciles existing `.dispatch/<N>.json` markers, checks local slots under `factory_lib.py:capacity_lock` (`capacity_snapshot`), and when slots exist calls `github queue` (`pages` with strict `Link` cursor validation, `eligible`, minus `busy_issues` from `git ls-remote --refs <remote> refs/heads/factory-claims/issue-*`).
2. **Idempotent init (`dispatch:attempt` -> `job:cmd_init` / `initialize`):** Writes `.dispatch/<N>.json` before calling `job init`, refuses replacement if an unresolved `.claims/*.json` WAL exists for the issue, and acquires `admission_lock` + `capacity_lock` (`require_capacity` -> exit `22` on `no-slot:`).
3. **CAS lease acquisition (`issue_claim.py:acquire_issue`):** `new_record` creates an empty-tree commit pinned at `refs/worktree/erwin/pending/<sha256(job)>` and writes `.claims/<sha256(job)>.json` (`phase="pending"`). `send` pushes with `--no-verify --force-with-lease=<ref>:` (empty expected OID = create-only) up to `LIMIT = 3` retryable attempts; non-retryable auth/403 errors or exhausted retries set `phase="blocked-acquire"`. Foreign SHA raises `AdmissionOutcome(20)` (`busy`). After push succeeds (`phase="acquired"`), `bridge("eligible")` re-checks issue eligibility; `False` triggers `cleanup` and `AdmissionOutcome(21)` (`stale`). `initialize` records `job_write_intent=True` before atomic `job.json` write.
4. **One-shot intake handoff (`dispatch:attempt` -> `job:cmd_resume`):** `cmd_resume` verifies capacity + `verify_job_claim(..., retry_unknown=True)`, rejects paused/terminal stages, and for `intake` checks `dispatch_intent`: if already set, exits **`23`** (`AdmissionOutcome(23)`) to block duplicate intake; otherwise re-checks `eligible`, writes `dispatch_intent`, and `dispatch` flushes one JSONL `{"event": "intake", ...}` line before unlinking `.dispatch/<N>.json`.

### 2.2 Ownership Checks & Mutation Fencing

| Component / Command | Enforces `verify_job_claim`? | Fencing / Guard Mechanism |
| --- | --- | --- |
| `issue_claim.py:verify_job_claim` | Core verifier | Matches `job.json["claim"]` to `.claims/<hash>.json`, checks `phase=="acquired"`, verifies remote via `endpoint` (single `origin` push URL matching `cfg["repo"]`, refusing second `insteadOf`/`pushInsteadOf` rewrites). Lookup failure -> `phase="verify-unknown"`; SHA mismatch -> `quarantine` (`phase="quarantined"`). |
| `github:Effects` (`comment`, `label`, `close`, `create-pr`, `merge-pr`, `request-spec-signoff`, `escalate`, `unpark`) | **Yes** (`__init__` + `Effects.begin`) | Serialized under `github.lock` (`create-pr`/`merge-pr` also hold `admission_lock`). Writes intent to `github-effects.json` WAL before calling `self.owner()` (`verify_job_claim`) and issuing HTTP writes. `linked_pr`/`matching_pr`/`bound_body` verify repo, head/base, `Closes #<N>`, and exact `<!-- erwin-claim:<sha> -->`. |
| `job` (`init` re-entry, `resume`, `transition`, `restore <job>`, `claim-verify`, `cleanup`) | **Yes** | `transition` holds `admission_lock` + `capacity_lock`; `cleanup` verifies claim and remote disposition before deleting ref. |
| `worktree` (`cmd_create`, `cmd_remove`) | Local WAL + lock (`check_worktree_owner`) | Rejects inactive claim phases (`INACTIVE_CLAIM_PHASES`) and `INACTIVE_STAGES | {"intake"}` on `create`; does not hit remote Git. |
| `route` & local `job` helpers (`set-routing`, `checkpoint`, `record-review`, `record-span`, `sync`) | **No** (local-only / pure) | `route` is pure/read-only. `set-routing`/`checkpoint`/`record-review`/`record-span` hold `admission_lock` and mutate only local `job.json`; `sync` runs `git fetch origin <base>` + local `git merge --no-edit <base>` without `admission_lock` or `verify_job_claim`. |

**Preflight Fencing & TOCTOU Late-Write Window:** `Effects.begin()` is a **preflight check**, not atomic with the subsequent GitHub REST/GraphQL mutation, because GitHub's Issues/PRs API cannot accept a Git ref SHA as an atomic precondition. If a claim is manually released and re-acquired during that network window while an old worker is still alive, an already-submitted HTTP call can still land after ownership changed. This is why `SKILL.md` and `manual_release` mandate stopping the worker and all child processes and letting already-submitted operations settle before any takeover.

### 2.3 Paused Jobs & Local-Only Checkpoints

- **Slot accounting (`factory_lib.py`):** `INACTIVE_STAGES = {"merged", "rejected", "needs-human", "needs-info", "spec-approval"}`. Entering a paused stage frees a compute slot (`concurrency: 6`), while an existing worktree directory still counts toward `occupied_worktrees` (`parallel_worktrees.max_concurrent: 6`).
- **`spec-approval` (`config.json -> spec_gate`):** Triggered for `medium`/`high` risk or `ui`/`security` surfaces. `github request-spec-signoff` adds `factory:spec-review` and pings `escalation.owners` (`@K0V4C`, `@TeodorDjelic`). Claim is retained; `job resume` explicitly rejects `spec-approval`; there is **no built-in background watcher** polling for `factory:spec-approved` or `approve spec`.
- **`needs-human` (`config.json -> escalation`):** `github escalate` adds `factory:needs-human` and pings owners. Claim is retained until explicit `job transition` or manual release.
- **`needs-info` (parked):** `job transition <id> needs-info` sets `parking_intent=True`, applies `cfg.labels.get("parked", "factory:parked")` (note: `parked` is not explicitly listed under `factory/config.json -> labels`, falling back to `"factory:parked"`), and requires `cleanup --worker-stopped` to release the claim and remove the worktree. Resuming requires a fresh job ID via `job requeue <old> <new>` -> `github unpark`.
- **Checkpoints & Dashboard:** `job checkpoint` writes `factory/jobs/LATEST_CHECKPOINT.md` and `factory/jobs/<job-id>/checkpoint.md` (`config.json -> checkpoint.interval_minutes: 30`); `job restore` and `factory/bin/dashboard` read only local `factory/jobs/` state. Remote operators cannot inspect checkpoints.

### 2.4 Recovery, Cleanup & Pre-PR Foreign-Checkout Gap

- **Inspection:** `job claim-status <N> [--local]` (`issue_claim.py:inspect_claim`) fetches remote claim metadata (unless `--local`), computes `age_seconds` by comparing the reader's local wall clock to the writer's `created_at` (clamping negative cross-checkout clock skew to `0` via `max(0, ...)` — informational only, cannot prove liveness, with `action: "Never steal by age..."`), and merges local WAL/job state. `job claim-verify <id>` checks remote ownership without dispatching.
- **Normal cleanup (`job cleanup` -> `finish_cleanup` -> `release_job_claim`):** Allowed only for `merged`, `rejected`, or `needs-info` (plus stale pre-dispatch `intake`). Confirms remote `disposition` (`closed` or `factory:parked`) up to `LIMIT = 3` (`blocked-disposition`), deletes remote ref with `--force-with-lease=<ref>:<sha>` (`blocked-cleanup` on exhaustion), deletes local pending pin, and removes the worktree.
- **Manual release (`job claim-release <N> --expected-sha <sha> --worker-stopped --operations-reconciled` -> `manual_release`):**
  - *Same checkout* (`never_admitted` or `local_evidence` matching `job.json["claim"]`): checks `merge-status` (blocking if `merge_intent`/`merging` is unmerged) and `disposition` (must be deterministic bool), then conditionally deletes the ref.
  - *Foreign / lost checkout* (no matching local WAL/`job.json`): calls `github recovery-status <N> --claim-sha <sha> --head <head> --base <base>` (`cmd_recovery_status`), which returns `true` **only if** `disposed(issue)` is true **and** exactly one closed PR matches `head`/`base` with `bound_body` (`Closes #<N>` + `<!-- erwin-claim:<sha> -->`).
- **Observed Code Gap (Pre-PR Dead-End):** If a worker crashes after admission or a coordinator vanishes during `spec-approval` on a **lost checkout** (before any PR is opened), `cmd_recovery_status` always returns `false` because no closed claim-bound PR exists. `job claim-release` blocks takeover even if the issue is closed or parked, leaving the operator with no supported CLI recovery path.
- **Existing Regression Invariants (`factory/tests/`):** Covered by `test_claim_lifecycle.py` (retry budgets, quarantine, one-shot dispatch, park/requeue, lost-checkout PR requirement), `test_github_claims.py` (FIFO pagination, WAL reconciliation for PR/merge/close/comment, foreign recovery), `test_dispatch.py` (concurrent scan serialization, marker preservation), `test_capacity.py` (slot accounting across pauses), `test_factory.py` (clone contention, unknown eligibility), and `test_worktree_lock.py` (process-death lock release).

---

## 3. Identity Primitives & Attribution vs. Authority (`SURFACES: security`)

### 3.1 Individual Primitives vs. Layered Combinations

| Option | Identity Primitive(s) | Proves Exclusive Lease? | Identifies Responsible Human / App? | Distinguishes 2 Workers on 1 Account? | Attribution Provenance / Spoof-Resistance |
| --- | --- | --- | --- | --- | --- |
| **P1: Verified GitHub Account / App** | Authenticated GitHub user (`login`+numeric `id`) or App/bot installation (`slug`/`app_id`) probed via API/token metadata — *not* unverified `config.local.example.json -> contributor` or `git config user.name`. | **No** (account-wide, not per-worker) | **Yes** | **No** (two clones share the same login/App) | **Writer-reported in unsigned Git commit** (`commit.gpgSign=false`); prevents accidental local drift, **not** spoof-resistant against push-capable peers. **High** only on GitHub server-attested objects (issue/PR/comment `.user`; see §4, item 2). |
| **P2: Stable Checkout ID** | Pseudonymous 32-hex UUID persisted in `factory/jobs/.claims/worker-id`. | **Partial** (same checkout running two runs collides without `run`/`sha`) | **No** | **Yes** | N/A (opaque pseudonym) |
| **P3: Per-Session / Per-Run ID** | Ephemeral `run` UUID, `job` ID, claim commit `sha`, optional coordinator session ID. | **Yes** (commit `sha` CAS token) | **No** | **Yes** | N/A (ephemeral) |
| **C1: Checkout + Run (Current v1)** | `owner` UUID + `run` + `job` + `sha`. | **Yes** | **No** | **Yes** | N/A |
| **C2: Writer-Reported GitHub Actor + Checkout** | Writer-reported API actor metadata + `owner` UUID (no per-run `sha` binding). | **Weak** (cannot fence superseded runs from same checkout) | **Yes** | **Yes** | **Writer-reported / advisory** (unsigned commit JSON) |
| **C3: Writer-Reported GitHub Actor + Run** | Writer-reported API actor metadata + `run`/`sha` (no stable checkout UUID). | **Yes** | **Yes** | **Yes** (cannot correlate multiple claims to one lost checkout) | **Writer-reported / advisory** (unsigned commit JSON) |
| **C4: 3-Layer (Actor + Checkout + Run/SHA)** | Writer-reported API actor + stable `owner` checkout UUID + `run`/`job`/commit `sha`. | **Yes** | **Yes** | **Yes** | **Writer-reported / advisory** (unsigned commit JSON; never used for authorization) |
| **C5: C4 + Non-Authoritative Operational Status** | C4 plus non-authoritative stage/handoff metadata (`watcher_mode`, `claim_sha` prefix) on GitHub-authenticated issue comments. | **Yes** (still strictly gated by `sha`) | **Yes** | **Yes** | **Advisory** on claim commit; **GitHub server-attested `.user`** on issue/PR comments (never authority) |

### 3.2 Attribution vs. Exclusive Authority (Why Both Are Mandatory)

- **Human-Readable Attribution** answers *"Who is responsible for this checkout, who do we ping if it stalls, and who monitors `spec-approval`?"* Because `issue_claim.py:new_record` creates unsigned commits (`-c commit.gpgSign=false`), `actor` and `verified_via` stored in `refs/heads/factory-claims/issue-<N>` are **writer-reported / self-attested** (guarding against accidental local config drift, not malicious spoofing by another push-capable collaborator). Remote readers seeking independently verifiable provenance must rely on GitHub server-attested `.user` metadata on issue/PR comments. Attribution is strictly **advisory operator metadata** and MUST NEVER authorize claim release, takeover, or PR-author verification.
- **Exclusive Lease Authority** answers *"Which single worker run is authorized to mutate GitHub and push commits for issue `#N`?"* It MUST remain the cryptographic compare-and-swap fencing tuple `(ref, commit_sha)` bound to `(owner_checkout_uuid, run_uuid, job_id)`.
- **Two Simultaneous Workers on One GitHub Account:** If `@K0V4C` runs two factory checkouts (or two clones/CI runners using the same GitHub App installation), both resolve to the **exact same verified GitHub actor**. Using GitHub account identity for lease authority would let Worker B pass ownership checks for Worker A's claim and corrupt PRs/merges. Separating attribution (GitHub actor) from authority (`owner` + `run` + `sha`) guarantees that two same-account workers still race atomically on `--force-with-lease=<ref>:` and fence every mutation by unique `sha`.
- **Unverified Self-Asserted Strings Are Insufficient:** `factory/config.local.example.json -> contributor` and `git config user.name` can be arbitrarily forged, stale, or misconfigured and must never be presented as verified identity (at most clearly labeled `declared_*` if ever used as fallback, or omitted in favor of `unverified`).

---

## 4. Security, Operational Evaluation & Decision Criteria

1. **Privacy & Host-Detail Hygiene:** `K0V4C/Erwin` is a public repository; `refs/heads/factory-claims/issue-*` and issue/PR comments are world-readable and persist in Git history/reflogs. Claim payloads MUST NEVER store tokens, credential helpers, hostnames, local filesystem paths, OS usernames, IP addresses, or personal emails. Recording a public GitHub `login` (already public on every issue/PR/commit) or GitHub App slug (`app[bot]`) adds minimal privacy exposure; numeric `actor_id` avoids handle-rename drift while staying non-sensitive.
2. **Offline, Missing Identity & Token Divergence:**
   - If GitHub REST is unreachable, `gh` is absent, or `GET /user` returns `403`, v1 records `actor.type: "unknown"`, `verified_via: "none"`, and no actor login. Do not infer App identity from configuration or token headers. App attribution is deferred to the §6.4 owner decision; the fallback does not affect CAS acquisition or fencing.
   - **Push-vs-API Divergence & Unsigned Commit Provenance:** `git push` may authenticate via SSH key (Account A) while `gh`/`GITHUB_TOKEN` authenticates as Account B or an App. Moreover, because `issue_claim.py:new_record` writes an unsigned Git commit (`commit.gpgSign=false`), remote readers cannot independently cryptographically verify the commit JSON — another push-capable writer can supply arbitrary `actor`/`verified_via` values. Commit-message `actor` must therefore be documented and displayed as *writer-reported API attribution* (never authority), while GitHub server-attested comment/PR `.user` provides independently verifiable provenance once a comment or PR is posted.
3. **Migration of Existing v1 Claims:** Active v1 claims contain `{repo, issue, job, run, owner, created_at, head, base}` with no `schema_version` or `actor` fields. Any v2 format MUST be **additive and optional-field compatible**: readers (`inspect_claim`, `verify_job_claim`, `manual_release`) treat missing `schema_version` as `v1` (`actor: unknown`), and writers never break v1-only readers during rolling upgrades.
4. **Cost & Overhead:** Adding 1 cached `GET /user` (or `gh api user`) call per checkout session costs ~1 request/session (negligible against 5,000 req/hr authenticated limit) and `$0` external cost. GitHub App authentication adds App creation, private-key storage, and rotation overhead—valuable for dedicated bot attribution, optional for small 2-maintainer teams. Updating the claim ref itself for heartbeats would create Git object churn and break `sha`-pinned fencing (`job.json["claim"]["sha"]`, `<!-- erwin-claim:<sha> -->`), so **claim commits must remain immutable once acquired**.
5. **Stale Workers & Late Writes (No Age-Based Stealing):** Claim `age_seconds` MUST NEVER imply abandonment or trigger automatic lease theft—long `spec-approval` pauses (hours/days) and slow builds are normal. Instead, operators need explicit attribution (who to ask) and non-authoritative stage/handoff visibility (e.g., whether a job is paused in `spec-approval` and whether a watcher is attached). Any takeover still requires: (a) stopping the old worker and all children, (b) disabling auto-resume, (c) reconciling remote PR/branch/issue state, and (d) conditional `--force-with-lease=<ref>:<expected_sha>` deletion. Because the post-`Effects.begin()` TOCTOU window cannot be eliminated in GitHub's REST API, stopping the old process before takeover remains mandatory.
6. **Cross-Platform Operational Parity:** All `factory/bin/` scripts run on Linux, macOS, and Windows hosts (matching `factory_lib.py`'s `msvcrt`/`fcntl` file locking and `gate`'s Git-Bash handling). Any identity probe or recovery subcommand MUST use only Python 3 stdlib, `git`, and `gh`/HTTPS `urllib`—zero POSIX-only tools (`ps`, `kill`, Unix sockets) or OS-specific keychain APIs.

### 4.1 Objective Decision Criteria Table

| Category | Criterion | Requirement / Scoring Anchor |
| --- | --- | --- |
| **Hard Invariant** | **H1. Exclusive Lease Safety** | Same-account concurrent workers cannot co-own an issue; fencing stays bound to immutable claim `sha`. |
| **Hard Invariant** | **H2. Zero Age-Based Stealing** | Elapsed time never authorizes release, takeover, or quarantine. |
| **Hard Invariant** | **H3. Privacy & Credential Hygiene** | Zero credentials, hostnames, paths, OS usernames, IPs, or personal emails in refs/comments/logs. |
| **Hard Invariant** | **H4. v1 Migration Safety** | Mixed v1/v2 readers/writers coexist cleanly; existing v1 claims inspect and release without breakage. |
| **Hard Invariant** | **H5. Cross-Platform Stdlib Parity** | Works identically on Linux, macOS, and Windows with Python 3 stdlib + Git + `gh`/HTTPS. |
| **Scored (1–5)** | **S1. Attribution Clarity** | Operator immediately knows responsible human/App from `claim-status` and GitHub issue context. |
| **Scored (1–5)** | **S2. Pre-PR Recoverability** | Safe, auditable recovery path when a checkout is lost before PR creation (e.g., `spec-approval`). |
| **Scored (1–5)** | **S3. Offline / Token Resilience** | Graceful degradation when `/user` fails, network drops, or App/PAT tokens lack user endpoints. |
| **Scored (1–5)** | **S4. Operational Simplicity & Cost** | Minimal API calls, zero new external services, low maintenance overhead for a 2-owner repo. |
| **Scored (1–5)** | **S5. Late-Write & Duplicate Safety** | Prevents duplicate intake/PR/merge/comment actions across crashes and handoffs. |
| **Scored (1–5)** | **S6. Privacy Minimization** | Exposes the minimum public identity fields needed on world-readable refs/comments (e.g., numeric `actor_id` / App slug vs. personal `login`) while preserving H3. |

---

## 5. Operator Scenario Walkthroughs

### 5.1 Crash After Admission

- **Failure Point:** Worker pushes `refs/heads/factory-claims/issue-<N>` (`phase="acquired"`) then crashes (a) before `job_write_intent=True` is written, (b) after `job_write_intent=True` (`factory/bin/job:192`) but before `save_job` writes `job.json`, (c) after `job init` before `job resume` writes `dispatch_intent` and `dispatch` flushes `event:"intake"`, or (d) after `job resume` writes `dispatch_intent` before intake starts.
- **Current Behavior & Gap:** Same-checkout `dispatch` reuses `.dispatch/<N>.json` and `job init` is idempotent; if `dispatch_intent` was written by `job resume`, a repeat `job resume` exits `23` to prevent double intake. **Gaps:** (1) In crash window (b) (`job_write_intent=True`, no `job.json`), `manual_release` evaluates both `never_admitted` (`job_write_intent is False`) and `local_evidence` (`job.json` exists) as `False`, so same-checkout `claim-release` falls through to foreign recovery unless idempotent `job init` is re-run first to finish writing `job.json`. (2) If the checkout is lost before a PR exists, foreign `job claim-release` fails because `cmd_recovery_status` requires a closed claim-bound PR, and remote operators cannot tell who owned the crashed checkout.
- **What an Operator Sees:**
  - *Remote:* `claim-status <N>` shows `sha`, `owner` UUID, `run`, `created_at` (with C4/C5: writer-reported `actor` + `actor_type`). No PR, no `refs/heads/<head>` branch pushed.
  - *Owning checkout:* `.dispatch/<N>.json`, `.claims/<hash>.json` (`phase="acquired"`, `job_write_intent`), and (after init/resume) `job.json` (`stage="intake"`, `dispatch_intent`).
- **How a Successor Recovers & Prevents Duplicate Actions:**
  - *Same checkout:* Inspect `job claim-status <N>` and `job.json`. If `job_write_intent=True` with no `job.json`, re-run idempotent `job init` first to restore `local_evidence`. If `dispatch_intent` is unset, follow the normal resume path. Once it is set, missing comments or artifacts do not prove non-delivery. Reconcile the one-shot handoff with the coordinator; do not replay it while delivery is uncertain. Before release, stop the worker and children, disable auto-resume, and settle all in-flight operations. If that cannot be established, leave the claim intact.
  - *Lost checkout (proposed recovery):* Use writer-reported attribution only to locate a contact. Establish that the worker and children have stopped, auto-resume is disabled and in-flight operations are settled; otherwise retain the claim. Park or close the issue to prevent fresh admission, not to fence an existing worker. Verify strictly zero remote `refs/heads/<head>` branch and zero PRs (across all states/bases) for `head`/`claim_sha`, release against the expected claim SHA, then explicitly restore issue eligibility before fresh admission.

### 5.2 Coordinator Disappearing During `spec-approval` (`#68` Case Study)

- **Failure Point:** Spec is posted (`request-spec-signoff`), `factory:spec-review` is added, `job.json` is in `spec-approval`, claim is retained. Original coordinator process exits or its checkout is lost before/after `@K0V4C` or `@TeodorDjelic` adds `factory:spec-approved`.
- **Current Behavior & Gap:** `job resume` rejects `spec-approval`; `job transition <id> build` verifies claim ownership and capacity, **not** GitHub spec-approval state; no watcher polls for approval; remote claim hides who owned the checkout and whether any coordinator is still watching `#68`; if the checkout is lost, foreign `claim-release` is dead-ended by `cmd_recovery_status` (no PR yet).
- **What an Operator Sees:**
  - *Remote:* `factory:spec-review` (and possibly `factory:spec-approved`) on `#68`, spec sign-off comment containing `<job-id>` (GitHub server-attested `.user`; under C5 also writer-reported actor code-span, `claim_sha` prefix, and deterministic `watcher_mode`), and remote claim ref.
  - *Owning checkout:* `job.json` (`stage="spec-approval"`), `spec.md`, `checkpoint.md`, intact `worktree` (if created) or none yet.
- **How a Successor Recovers & Prevents Duplicate Actions:**
  - *Same checkout:* Verify ownership (`job claim-verify <id>`), verify configured-owner (`@K0V4C`/`@TeodorDjelic`) approval for the exact posted `spec.md` revision on `#68`, run `job transition <id> build`, and continue with that exact `spec.md` (zero duplicate spec-writing or sign-off comments).
  - *Lost checkout:* Apply the shutdown and settlement checks above; neither a reported actor nor a parked issue proves the old worker stopped. Verify the issue is parked/closed and that zero remote `refs/heads/<head>` branches and zero PRs exist. Release against the expected SHA and restore issue eligibility before admitting a fresh `job_id`. Because `job transition ... build` does not verify spec approval, the successor run MUST obtain explicit configured-owner confirmation binding the **exact spec revision** (e.g., spec comment URL/hash) to the new run rather than inheriting a leftover `factory:spec-approved` label or unverified prior `approve spec` reply.

### 5.3 Concurrent Workers (Same-Account & Distinct-Account Clones + Linked Worktrees)

- **Failure Point:** Two workers scan the same open issue simultaneously via `dispatch`—either (a) two clones using **one shared GitHub account / App**, (b) two clones using **different maintainer accounts**, or (c) two processes on linked worktrees of the same local clone.
- **Current Behavior & Gap:** Remote `--force-with-lease=<ref>:` guarantees at most one clone wins (`observed == a["sha"]`). In the losing clone, `job init` observes the winner's SHA, records `phase="busy"`, and exits **`20`** (`AdmissionOutcome(20)`); `dispatch:attempt` consumes exit `20`, unlinks `.dispatch/<N>.json`, emits zero `intake` event, and `dispatch` exits **`0`** with JSONL `{"event": "done", "status": "idle", ..., "busy": 1}` when no other issue starts (`test_dispatch.py`, `test_factory.py`). Linked worktrees share `.git/erwin-worktree.lock` (`capacity_lock`), and `worktree` enforces `check_worktree_owner` (`test_worktree_lock.py`, `test_factory.py:test_linked_worktree_cannot_resume_another_checkouts_claim`). **Gap:** If the losing operator inspects `claim-status <N>`, they only see an opaque `owner` UUID and cannot tell whether *their own other machine* or *another maintainer* won the race.
- **What an Operator Sees:**
  - *Remote:* Exactly one claim commit at `refs/heads/factory-claims/issue-<N>`. With C4/C5, the loser immediately sees writer-reported `actor: K0V4C` + distinct `owner` UUID ("my other checkout holds this") vs. `actor: TeodorDjelic` ("co-maintainer holds this").
  - *Owning vs. losing checkout:* Winner has `phase="acquired"` and `job.json`; loser has `phase="busy"` and unlinked `.dispatch/<N>.json`.
- **How a Successor Recovers & Prevents Duplicate Actions:** Losing worker takes zero action (`busy` is terminal for that attempt). Because lease authority stays bound to `(owner, run, sha)` rather than GitHub account login, a same-account loser cannot pass `verify_job_claim` or `Effects.owner()`, preventing split-brain comments, labels, or PRs.

### 5.4 Interrupted Push, PR Creation, or Merge

- **Failure Point:** Worker crashes (a) mid-`create-pr` push (`publish`) or after pushing `refs/heads/<head>` but *before* `POST /pulls` (branch-only state), (b) mid-`POST /pulls` before `job.json` records `pr_number`, (c) mid-`merge-pr` `PUT /merge` before `merge_sha` is persisted, (d) after PR merge before issue closure (`disposition`) or before `job transition <id> merged`, or (e) during claim ref deletion (`cleanup`).
- **Current Behavior & Gap:** `github-effects.json` WAL distinguishes **post-effect reconciliation** from **pre-effect `Effects.begin()` blocks** (`Blocked: <name> has a prior intent without confirmed completion`):
  - `publish` intent checks `ls-remote` for exact `sha` and blocks if branch head changed.
  - `create-pr` intent reconciles via `linked_pr` (`head`, `base`, `Closes #<N>`, `<!-- erwin-claim:<sha> -->`) and reuses the created PR without opening a duplicate; if no matching PR exists while `create-pr` intent is present, `Effects.begin()` blocks rather than blindly re-posting.
  - `merge` intent blocks `merge-status` / `manual_release` if PR is still unmerged (`Indeterminate merge`), and confirms `merge_commit_sha` before writing `merge_sha` and closing the issue (`merge-disposition-checks` budget = 3). Crucially, `github merge-pr` leaves `job.json["stage"] == "merging"`, and `job cleanup` (`finish_cleanup`) rejects `"merging"` (`"Only terminal or parked jobs can clean up."`).
  - `cleanup` writes `phase="cleanup"` before `--force-with-lease=<ref>:<sha>` deletion (`blocked-cleanup` after 3 retries) and never recreates a deleted ref.
  - **Gaps:** (1) If the owning checkout is lost after `publish` pushed `refs/heads/<head>` but **before `POST /pulls`** (branch-only crash, zero PRs), both current `cmd_recovery_status` (requires 1 closed claim-bound PR) and strictly branch-absent C5-Lite pre-PR recovery refuse release while `refs/heads/<head>` exists. (2) If the owning checkout is lost while a PR is open, foreign `claim-release` intentionally blocks until a human settles the PR and issue, while opaque v1 attribution hides which operator holds the local `github-effects.json` WAL.
- **What an Operator Sees:**
  - *Remote:* Pushed branch `refs/heads/<head>` (`factory/<job-id>`), 0 or 1 claim-bound PR (`<!-- erwin-claim:<sha> -->`), PR `open`/`merged`/`closed` state, issue `open`/`closed` state, and attributed claim ref.
  - *Owning checkout:* `github-effects.json` pending key (`publish`, `create-pr`, `merge`, `close`, `merge-disposition-checks`), `job.json` (`pr_number`, `merge_sha`, `stage`), `.claims/<hash>.json` (`phase`).
- **How a Successor Recovers & Prevents Duplicate Actions:**
  - *Same checkout:* Re-run `github create-pr` (idempotent when PR exists with matching `sha`; blocks for manual check if `create-pr` intent has zero remote PR) or `github merge-pr` (reconciles an already-merged PR without replaying `PUT /merge`; blocks if `merge` intent is still unmerged). After `github merge-pr` confirms merge + issue disposition, run **`job transition <id> merged`** (which validates `merge_sha`/`merge-status`/`disposition`, persists `stage="merged"`, and runs `finish_cleanup`); reserve direct `job cleanup <id>` retries for interruptions *after* a terminal/parked stage (`merged`, `rejected`, `needs-info`) is already persisted.
  - *Lost checkout (PR exists):* Verify old worker stopped, inspect the single PR matching `head`/`claim_sha` on GitHub, settle it manually (merge or close + close/park issue), then run `job claim-release <N> --expected-sha <sha> --worker-stopped --operations-reconciled` (existing `cmd_recovery_status` succeeds once settled).
  - *Lost checkout (branch-only after `publish`, zero PRs):* Stop the old worker and children, disable auto-resume, and settle in-flight operations. Inspect the remote branch and record its tip SHA. Either salvage and settle a claim-bound PR, or park/close the issue and delete the unwanted branch only if its tip still equals the inspected SHA (compare-and-swap deletion). If the tip changes, stop and reconcile. After deletion, rerun **all** branch-absent recovery checks before releasing the claim against its expected SHA.

---

## 6. Provisional Recommendation, Rollout, Acceptance Tests & Open Decisions

### 6.1 Provisional Smallest-Safe Candidate (**Not Yet Selected**)

> **Important:** No design is selected or adopted in this PR (`docs/decisions.md` is untouched). The candidate below is a **provisional recommendation** for `@K0V4C` and `@TeodorDjelic` to accept, modify, or replace.

**Provisional Candidate: Option C5-Lite — Immutable 3-Layer Claim v2 (`Actor + Checkout + Run/SHA`) + Advisory Issue Handoff Metadata + Explicit Pre-PR Foreign Recovery**

1. **Additive v2 Claim Commit Payload (Immutable, Writer-Reported API Attribution):** Keep all v1 fields (`repo`, `issue`, `job`, `run`, `owner`, `created_at`, `head`, `base`) and add `schema_version: 2` plus optional writer-reported attribution:
   `actor: { type: "user"|"app"|"unknown", login: "<handle-or-null>", id: <int-or-null>, verified_via: "gh"|"rest"|"none" }`.
   Resolve once locally via `gh api user` / `GET /user`; if offline, unavailable, or `/user` returns `403`, write `type: "unknown", verified_via: "none"` without blocking lease safety. Enforce strict schema validation (`actor.type` enum, `actor.login` matching `^[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,38})(?:\[bot\])?$` or `null`, positive `int | null` for `actor.id`), treat commit-message `actor` strictly as advisory/writer-reported (never release or PR-author authority), and never collect tokens, hostnames, paths, OS usernames, or emails.
2. **Non-Authoritative Paused-Job Visibility (Strict Validation & Stable WAL Keys):** Include validated actor rendered inside inline code spans (`` `login` `` — no bare `@mention`, preventing mention or `<!-- erwin:... -->` / `<!-- erwin-claim:... -->` marker injection), `claim_sha` prefix, and fixed-enum `watcher_mode` (`"persistent-coordinator"` | `"manual-resume"`) in existing `request-spec-signoff` and `escalate` issue comments (zero extra Git ref writes, preserving immutable `sha` fencing; GitHub server-attested `.user` backs the comment). Keep `watcher_mode` deterministic per run so `Effects.comment`'s `[identity, number, body]` WAL dedup digest remains stable across retries.
3. **Scoped Pre-PR Lost-Checkout Recovery (Strictly Branch-Absent & Disposition-Gated):** `factory/bin/worktree create` creates `factory/<job-id>` locally; publication can create a remote branch before a PR exists. Extend `github recovery-status` / `job claim-release` with an explicit, opt-in pre-PR foreign-recovery mode (e.g., `--confirm-no-pr`) that **fails closed** unless ALL five conditions hold: (a) remote claim matches `--expected-sha`, (b) remote issue is confirmed closed or `factory:parked` (prevents fresh admission only), (c) strictly zero PRs exist for `head` across all states/bases, (d) strictly zero remote `refs/heads/<head>` branch exists, with no incomplete or errored lookups, and (e) the operator establishes worker and child shutdown, disabled auto-resume and settled in-flight operations before attesting `--worker-stopped --operations-reconciled`. If any condition is uncertain, retain the claim. Never bypass `cmd_recovery_status` when a PR or remote branch exists.

| Candidate | Hard Invariants (H1–H5) | S1 Attr. | S2 Pre-PR | S3 Offline | S4 Ops/Cost | S5 Late-Write | S6 Privacy Min. | Key Tradeoff |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| **C5-Lite (Provisional)** | **Pass** | 5 | 5 | 5 | 4 | 5 | 4 | Best overall balance; S6 is 4 (public `login`+`id` in ref; rises to 5 if owners choose numeric `id`/App slug in §6.4 #1). |
| **C4 Only (No pre-PR / watcher)** | **Pass** | 4 | 1 | 5 | 5 | 4 | 4 | Smaller diff, but leaves the `#68` lost-checkout `spec-approval` dead-end and approval-watcher ambiguity unresolved. |
| **Mandatory GitHub App Only** | **Pass** (with `owner`+`run`) | 4 | 1 | 3 | 2 | 4 | 5 | Highest privacy minimization (`app[bot]`, no personal handle), but high setup/key-rotation overhead and still needs `owner`+`run`+`sha` for same-App clones. |
| **Mutable Heartbeat Claim Ref** | **Fail (H1)** | 4 | 2 | 3 | 2 | 1 | 4 | Breaks immutable `sha` fencing (`job.json`, `<!-- erwin-claim:<sha> -->`), adds ref churn, and risks creeping toward age-based stealing. |

### 6.2 Rollout & Rollback Plan (Future Implementation)

- **Rollout (Reader-First):**
  1. Ship backward-compatible v1+v2 readers (`inspect_claim`, `verify_job_claim`, `manual_release`) first or in one coordinated pause-and-upgrade window (`SKILL.md`: pause active factories, reconcile open jobs/PRs, update all workers).
  2. Smoke-test create, read, attribution fallback, pre-PR recovery, and conditional delete in a **disposable GitHub repository** — never run race or takeover tests against production `K0V4C/Erwin` issues.
  3. Re-enable shared queue dispatch and verify `job claim-status` displays both legacy v1 and new v2 claims cleanly.
- **Rollback:** Revert writer to emit v1 payload while keeping v1/v2-tolerant readers (or roll back cleanly after active v2 claims finish). Because v2 only adds optional JSON fields to the commit message and preserves `--force-with-lease=<ref>:<sha>`, existing v1 `observe`/`send`/`verify_job_claim` logic continues to operate without corrupting active claims.

### 6.3 Concrete Future Behavioral Acceptance Tests (`factory/tests/`)

To be implemented in the single follow-up implementation issue (not in this research PR):

1. **Same-account concurrent workers (`test_claim_lifecycle.py` / `test_dispatch.py`):** Two clones mocking identical API `actor` (`login` + `id`) race on the same snapshot: direct `job init` exits `20` (`busy`) on the loser, while `dispatch` consumes exit `20`, emits zero `intake` event, and exits `0` with `{"event": "done", "status": "idle", ..., "busy": 1}`; the loser cannot pass `verify_job_claim` or `Effects.owner()`, and `claim-status` shows identical writer-reported `actor` with distinct `owner` UUIDs.
2. **Offline / missing / App-token attribution fallback (`test_claim_lifecycle.py`):** When `/user` times out or returns `403`, acquisition still succeeds with `actor.type == "unknown", verified_via == "none"`, preserving CAS exclusivity and mutation fencing.
3. **v1-to-v2 mixed-version compatibility (`test_claim_lifecycle.py`):** v2 `inspect_claim`, `verify_job_claim`, and `manual_release` cleanly handle a pre-existing v1 claim commit lacking `schema_version` and `actor`.
4. **Pre-PR lost-checkout recovery safety (`test_github_claims.py` / `test_claim_lifecycle.py`):** Foreign `claim-release --confirm-no-pr` succeeds only when `disposed(cfg, issue) == True`, zero remote `refs/heads/<head>` branch and zero PRs (any state/base) exist, and `--expected-sha` matches; it **fails closed** if the issue is still open/unparked (live pre-PR job), if any remote branch or PR exists, if any API/Git lookup fails, or if the remote SHA changed.
5. **Interrupted push / PR / merge non-duplication (`test_github_claims.py`):** Crashes after `publish` (including branch-only with zero PRs), `create-pr`, and `merge` WAL writes reconcile without duplicate PRs or replayed merges under v2 claims, and require `job transition <id> merged` after `merge-pr` before terminal `job cleanup`.
6. **Privacy, validation & marker-injection hygiene (`test_claim_lifecycle.py`):** Assert v2 claim commit messages and `claim-status` remote payloads never contain `socket.gethostname()`, `os.getlogin()`/`USER`/`USERNAME`, repo filesystem path, or `GH_TOKEN`/`GITHUB_TOKEN` values; reject malformed `actor.login`/`watcher_mode` (e.g., `@owner` mentions or `<!-- erwin-claim:... -->` markers) and assert code-span rendering in comments.

### 6.4 Remaining Owner Decisions (`@K0V4C` & `@TeodorDjelic`)

1. **Public Attribution Policy:** Approve storing writer-reported public GitHub `login` + numeric `id` in public `refs/heads/factory-claims/issue-*` commits, or prefer numeric `id` / App slug only in Git refs with `login` only in GitHub-authenticated issue comments?
2. **GitHub App Identity Scope:** Support personal `gh`/PAT writer-reported user identity first (with optional App fallback), or invest in a dedicated GitHub App installation before implementing v2 claims?
3. **Paused-Job Watcher Visibility:** Is deterministic `watcher_mode` in `request-spec-signoff` / `escalate` comments sufficient for `#68`-style handoffs, or should a lightweight explicit handoff command (e.g., `job claim-handoff` / issue comment) also be scoped?
4. **Pre-PR Lost-Checkout Guardrails:** Confirm that pre-PR foreign `claim-release` must always require remote issue disposition (`closed` or `factory:parked`) plus zero remote branch/PRs, and decide whether an explicit operator handoff comment on the issue should also be required before unparking/re-admitting.

### 6.5 Post-Merge Follow-Up Sequence

Verbatim from Issue `#69`:

> Sequence: once the research PR is reviewed and merged, the persistent factory coordinator should open one linked implementation issue based on the accepted findings and carry it through implementation and review; no premature implementation ticket or code changes in this research PR.
