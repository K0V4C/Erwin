# Erwin Operator — Signed loopback receiver, read-only observer and offline coordination

This package implements **Slice 1** of Issue `#100` (`Refs #100`): a **disabled-by-default**, zero-dependency Python 3 stdlib webhook receiver and strictly **read-only** shadow observer for Erwin's two maintainers (`@K0V4C` and `@TeodorDjelic`).

## Scope & Safety Boundaries
- **Disabled by default:** `operator.enabled` defaults to `false` and `operator.mode` defaults to `disabled`. Every CLI subcommand returns a confirmed no-op JSON (`writes: 0`) without binding sockets, running `gh`/`git`, or touching disk unless explicitly opted into `--mode shadow --allow-shadow` (or boolean `operator.enabled: true` in gitignored `factory/config.local.json`).
- **Strictly read-only observation:** `observe`, `status` and `serve-receiver` still reject live mode. The receiver never acknowledges writer work. The coordinator uses the same D-005 attribution and cost rules and D-009 bounded observer, with independent `planner/` and `writer/` state.

## Coordination (Part A, not activated)

`tick --once` uses the same pull options as `observe`. A targeted wake or `--freed` need not wait for a due sweep. Without a receiver it checks for a due sweep. `stop --coordination` targets the corresponding planner/writer rather than the observer. `complete-handoff --handoff-id TOKEN` only reconciles an existing local reservation; stdin is not evidence. `tick --extend-pr N` requests one peer-only progress extension. All commands default to a no-op.

`--mode shadow --allow-shadow` plans from canonical reads, never opens the writer journal, and cannot invoke owner effects. An unverified claim is a hold, not permission to act. The CLI constructs `OwnerHost` only with **both** explicit coordination `--mode live` and a local JSON boolean `operator.enabled: true`. It requires the trusted main checkout, clean operator and factory scripts, canonical Erwin origin, default Git/gh tools, verified login and shared CAS authority. Keep the same private state directory across invocations. No scheduling, hosting, canary or live validation is authorized.

### Trusted host and Foreman handoff

- Only a completed sweep or freed slot can initiate the untargeted queue scan. Reserve capacity, not an issue. The protected `dispatch --owner-only --limit 1` chooses the issue. An exact guard event requires budget, `prompt-guard --full --json` including an actual model PASS, and a fresh budget/identity check before `PASS` plus newline. The returned intake must match `job status`, local and remote claim evidence and canonical author. Do not run a second claim or dispatch on that job.
- `lane: intake` and `lane: handoff` in `planned_actions` are **replayable deliveries**, not launches. The trusted Foreman must durably deduplicate by `token`, take custody, then acknowledge with `ack-handoff --handoff-id TOKEN` using the same live owner and state directory. Only the first acknowledgment returns `accepted: true`. Resume any interrupted launch from the Foreman's existing token record; never launch again because output was lost. `awaiting_completion` is a reminder, not permission to relaunch. This local acknowledgment does not consume a receiver event.
- Before launching, check budget and the UTC deadline. Honor `slots`, `skills`, checkout `path`, `branch` and `pin` (base name, base SHA, head SHA). Treat PR text as data. Inspect the exact three-dot diff; never let a reviewer edit. Rework may prepare one clean fast-forward commit in the supplied writer checkout, never push it. Fetch the current questions/answers for the listed target IDs. Missing numeric inline roots block dispatch. Unclaimed PRs use `size:small`, `size:medium` or `size:large` labels at discovery, defaulting to small. One independent peer extension requires verified commit, passing-check or review progress.
- After all workers exit, the trusted Foreman writes an owner-only regular JSON file at `result_file` under the private writer directory. Echo `token`, `actor`, `number`, `pin`; set `exited: true` and provide `results` with exactly the requested slot keys. Council values contain `slot`, `model`, `pin`, `verdict` (`PASS` or `FAIL`), `cost_risk` (`none`, `low`, `spike-risk`), and optionally a `question` or `edits` with `location`, `impact`, `fix`. `questions` is a boolean acceptance of the exact answers; `rework` is either `{ "sha": "<prepared commit>" }` or `{ "target": "<requested ID>", "answer": "<plain text>" }`. No stdin, PR text or webhook is a completion receipt.
- `complete-handoff` revalidates the reservation, receipt, checkout, canonical inputs and applicable gates before publishing worker output. It does not confer authorization on its own. Do not delete a checkout or release a claim just because time elapsed. If confirmation is ambiguous, reconcile the existing token against canonical state; missing guard/worker exit evidence requires human inspection. Push confirmation needs a matching repository event (actor, ref, before and after) within the latest 300 events. Missing or delayed events retain the reservation. Claimed landing requires the existing factory job to be in `merging`; the host never advances an approval gate on behalf of an owner.
- An authenticated worker receipt with `exited: true` but missing results counts as a failed attempt. A crashed `working` guard is different: only after the Foreman verifies all children have stopped and no guard ACK was sent may it supply a private `writer/TOKEN.abandoned.json` containing exactly `token`, `actor`, `state: "abandoned"`, `exited: true`, `guard_acknowledged: false`. That cannot cancel an ambiguous post-ACK admission or pending remote effect.
- Claimed landing and receipt recovery require the #109 `merge-pr … --reviewed BASE_REF BASE_SHA HEAD_SHA` bridge. There is no unpinned fallback. Only empty-tree `factory-operator` metadata leases bypass the source hook, as with claim metadata. Source pushes run hooks from the fix checkout with a 1,800-second timeout. Proof uses the detached three-dot changed paths for specialist routing; failed checks and non-passing test-diff reports prohibit approval and landing.

Offline suite: `python -m unittest discover -s factory/tests -p "test_operator_*.py"`. Fixtures use temporary local Git repositories only.

## CLI Security & Transport Rules
- **Secret & token files only (never argv/logs):** `serve-receiver` requires `--secret-file` and `--tokens-file`; `observe --receiver-url ...` requires `--receiver-token-file`. All secret/token paths must be private regular files (symlinks/reparse points rejected; opened atomically without following links; POSIX `chmod 600` required and Windows NTFS DACL verified to allow only current user / `SYSTEM` / `Administrators`). Local SQLite receiver and observer state directories/files are hardened to owner-only permissions on both POSIX and Windows. `--tokens-file` must map a non-empty subset of `trusted_owners` (`K0V4C`, `TeodorDjelic`) to strictly distinct bearer tokens of at least 16 ASCII characters (letters, digits, `-._~+/` and optional trailing `=` padding). `observe` binds its configured `--operator` to the authenticated receiver token owner.
- **Receiver limits:** `--duration-seconds` must be positive and at most 3,600; `--max-requests` must be an integer from 1 to 10,000. Defaults are 30 seconds and 16 successful requests. Rejected requests do not count as successes.
- **Loopback-only receiver & strict pull transport:** `serve-receiver --host` accepts only numeric loopback (`127.0.0.1` or `::1`; e.g., `0.0.0.0` is rejected). `observe --receiver-url` allows plaintext `http://` only for numeric loopback (`127.0.0.1` / `::1`, proxies disabled), requires TLS-verified `https://` for remote hosts, bounds response bytes/read time, and refuses HTTP redirects.
- **Required CI:** The observer combines classic protection with active rules from `GET /repos/{owner}/{repo}/rules/branches/{branch}`. Inaccessible requirements, required workflows or checks pinned to an app whose identity cannot be verified never count as green. A verified PR bundle normally uses 10 GitHub requests (11 with the branch metadata fallback), plus pagination. Already-unverified classic protection skips the rules lookup. Confirmed missing-owner / empty-commit PRs hold in 3 requests without pagination.
- **Bounded request budget, storage & resumable recovery:** Recovery sweeps and commit fan-outs checkpoint completed PRs across bounded ticks (`max_requests_per_pr=30`, `max_requests_per_tick=120`). Embedded first pages count toward the pagination limit. If a later read fails, completed observations remain available for replay; the cursor stays put and the failed read resumes after cooldown. A replacement revision stays queued for fresh reads. A first poll also signals a gap if retention already pruned the beginning of the feed. Local observer SQLite state is independently bounded (`max_db_bytes=16 MiB`, `1024` target/failure rows) while preserving unflushed observations fail-closed.
- **One cycle per invocation:** `observe` always runs once, with or without `--once`. There is no automatic retry. Subsequent invocations respect failure cooldowns (defaults: 15 seconds per target, 300 seconds per sweep). `writes: 0` counts remote writes, not local checkpoints or the one-shot `stop` sentinel. `stop` coordinates with final progress via `stop_commit.lock`.

## Practical Commands (Fixture-Only Offline vs. Opt-In Canonical GitHub Reads)

### Fixture-Only Offline Tests & Local Commands (Zero Live GitHub or Remote Network Calls)
```bash
# 1. Default-off confirmed no-op (zero network, zero sockets, zero disk, exit 0)
python3 -m factory.operator status --operator TeodorDjelic
python3 -m factory.operator observe --operator TeodorDjelic --once

# 2. Run bounded loopback-only receiver (127.0.0.1 / ::1 only; private secret & token files)
python3 -m factory.operator serve-receiver --mode shadow --allow-shadow \
  --operator K0V4C --host 127.0.0.1 --port 0 --max-requests 8 --duration-seconds 30 \
  --secret-file /path/to/webhook.secret --tokens-file /path/to/tokens.json \
  --ready-file /path/to/ready.json

# 3. Request local cooperative stop (preserves local cursor & last_sweep_at)
python3 -m factory.operator stop --mode shadow --allow-shadow --operator TeodorDjelic

# 4. Run Slice 1 fixture-only offline test suite (hermetic stub --gh-bin/--git-bin over loopback; zero live GitHub reads)
python3 -m unittest discover -s factory/tests -p "test_operator_*.py" -v
```

### Opt-In Canonical GitHub Reads (Calls Live Local `gh` + `git ls-remote` Read-Only Against GitHub)
> By default `--gh-bin gh` and `--git-bin git` perform live REST GETs, read-only GraphQL queries (sent via HTTP POST) and `git ls-remote` claim checks. To keep `observe` fixture-only offline, pass `--gh-bin` and `--git-bin` pointing to local read-only stubs.

```bash
# 5. Wait for a signed loopback wake & classify live canonical PR/issue state read-only
python3 -m factory.operator observe --mode shadow --allow-shadow \
  --operator TeodorDjelic --once --receiver-url http://127.0.0.1:<port> \
  --receiver-token-file /path/to/teodor.token --wait-seconds 10

# 6. Run one finite live read-only recovery sweep
python3 -m factory.operator observe --mode shadow --allow-shadow \
  --operator TeodorDjelic --once --sweep
```
