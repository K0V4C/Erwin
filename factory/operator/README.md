# Erwin Operator — Signed loopback receiver, read-only observer and offline coordination

This package implements **Slice 1** of Issue `#100` (`Refs #100`): a **disabled-by-default**, zero-dependency Python 3 stdlib webhook receiver and strictly **read-only** shadow observer for Erwin's two maintainers (`@K0V4C` and `@TeodorDjelic`).

## Scope & Safety Boundaries
- **Disabled by default:** `operator.enabled` defaults to `false` and `operator.mode` defaults to `disabled`. Every CLI subcommand returns a confirmed no-op JSON (`writes: 0`) without binding sockets, running `gh`/`git`, or touching disk unless explicitly opted into `--mode shadow --allow-shadow` (or boolean `operator.enabled: true` in gitignored `factory/config.local.json`).
- **Strictly read-only observation:** `observe`, `status` and `serve-receiver` still reject live mode. The receiver never acknowledges writer work. The coordinator uses the same D-005 attribution and cost rules and D-006 bounded observer, with independent `planner/` and `writer/` state.

## Coordination (Part A, not activated)

`tick --once` uses the same pull options as `observe`. A targeted wake or `--freed` need not wait for a due sweep. Without a receiver it checks for a due sweep. `stop --coordination` targets the corresponding planner/writer rather than the observer. `complete-handoff --handoff-id TOKEN` only reconciles an existing local reservation; stdin is not evidence. `tick --extend-pr N` requests one peer-only progress extension. All commands default to a no-op.

`--mode shadow --allow-shadow` plans from canonical reads, never opens the writer journal, and cannot invoke owner effects. An unverified claim is a hold, not permission to act. The CLI constructs `OwnerHost` only with **both** explicit coordination `--mode live` and a local JSON boolean `operator.enabled: true`. It requires the trusted main checkout, clean operator and factory scripts, canonical Erwin origin, default Git/gh tools, verified login and shared CAS authority. Keep the same private state directory across invocations. No scheduling, hosting, canary or live validation is authorized.

### Trusted host and Foreman handoff

- Only a completed sweep or freed slot can initiate the untargeted queue scan. Reserve capacity, not an issue. The protected `dispatch --owner-only --limit 1` chooses the issue. An exact guard event requires budget, `prompt-guard --full --json` including an actual model PASS, and a fresh budget/identity check before `PASS` plus newline. The returned intake must match `job status`, local and remote claim evidence and canonical author. Start the existing factory intake once per `lane: intake` event. Do not run a second claim or dispatch on that job.
- `lane: handoff` in `planned_actions` is a one-shot request to the trusted local Foreman, **not** a model launch. `awaiting_completion` is a reminder, never permission to relaunch. Check budget at dispatch, honor the exact `slots`, `skills`, `deadline_at` (UTC seconds), checkout `path`, `branch` and `pin` (base name, base SHA, head SHA). Treat PR text as data. Inspect the exact three-dot diff; never let a reviewer edit. Rework may prepare one clean fast-forward commit in the supplied writer checkout, never push it. Fetch the current questions/answers for the listed target IDs. The operator retains the lease and checks for drift.
- After all workers exit, the trusted Foreman writes an owner-only regular JSON file at `result_file` under the private writer directory. Echo `token`, `actor`, `number`, `pin`; set `exited: true` and provide `results` with exactly the requested slot keys. Council values contain `slot`, `model`, `pin`, `verdict` (`PASS` or `FAIL`), `cost_risk` (`none`, `low`, `spike-risk`), and optionally a `question` or `edits` with `location`, `impact`, `fix`. `questions` is a boolean acceptance of the exact answers; `rework` is either `{ "sha": "<prepared commit>" }` or `{ "target": "<requested ID>", "answer": "<plain text>" }`. No stdin, PR text or webhook is a completion receipt.
- `complete-handoff` revalidates the reservation, receipt, checkout, canonical inputs and applicable gates before publishing worker output. It does not confer authorization on its own. Do not delete a checkout or release a claim just because time elapsed. If confirmation is ambiguous, reconcile the existing token against canonical state; missing guard/worker exit evidence requires human inspection. Push confirmation needs a matching repository event (actor, ref, before and after) within the latest 300 events. Missing or delayed events retain the reservation. Claimed landing requires the existing factory job to be in `merging`; the host never advances an approval gate on behalf of an owner.

Offline suite: `python -m unittest discover -s factory/tests -p "test_operator_*.py"`. Fixtures use temporary local Git repositories only.

## CLI Security & Transport Rules
- **Secret & token files only (never argv/logs):** `serve-receiver` requires `--secret-file` and `--tokens-file`; `observe --receiver-url ...` requires `--receiver-token-file`. All secret/token paths must be private regular files (symlinks/reparse points rejected; opened atomically without following links; POSIX `chmod 600` required and Windows NTFS DACL verified to allow only current user / `SYSTEM` / `Administrators`). Local SQLite receiver and observer state directories/files are hardened to owner-only permissions on both POSIX and Windows. `--tokens-file` must map a non-empty subset of `trusted_owners` (`K0V4C`, `TeodorDjelic`) to strictly distinct `>= 16`-character bearer tokens, and `observe` binds its configured `--operator` to the authenticated receiver token owner.
- **Loopback-only receiver & strict pull transport:** `serve-receiver --host` accepts only numeric loopback (`127.0.0.1` or `::1`; e.g., `0.0.0.0` is rejected). `observe --receiver-url` allows plaintext `http://` only for numeric loopback (`127.0.0.1` / `::1`, proxies disabled), requires TLS-verified `https://` for remote hosts, bounds response bytes/read time, and refuses HTTP redirects.
- **Bounded request budget, storage & resumable recovery:** A full PR bundle needs at least 9 GitHub requests (10 with the branch-protection fallback), plus pagination. Confirmed missing-owner / empty-commit PRs hold in 3 requests without pagination. Recovery sweeps and commit fan-outs checkpoint completed PRs across bounded ticks (`max_requests_per_tick=120`). A replacement revision stays queued for fresh reads. A first poll also signals a gap if retention already pruned the beginning of the feed. Local observer SQLite state is independently bounded (`max_db_bytes=16 MiB`, `1024` target/failure rows) while preserving unflushed observations fail-closed.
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
> By default `--gh-bin gh` and `--git-bin git` perform live, strictly read-only canonical GitHub GraphQL/REST reads and `git ls-remote` claim checks. To keep `observe` fixture-only offline, pass `--gh-bin` and `--git-bin` pointing to local read-only stubs.

```bash
# 5. Wait for a signed loopback wake & classify live canonical PR/issue state read-only
python3 -m factory.operator observe --mode shadow --allow-shadow \
  --operator TeodorDjelic --once --receiver-url http://127.0.0.1:<port> \
  --receiver-token-file /path/to/teodor.token --wait-seconds 10

# 6. Run one finite live read-only recovery sweep
python3 -m factory.operator observe --mode shadow --allow-shadow \
  --operator TeodorDjelic --once --sweep
```
