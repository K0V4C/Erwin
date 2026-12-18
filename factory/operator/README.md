# Erwin Operator — Signed loopback receiver, read-only observer and offline coordination

This package implements **Slice 1** of Issue `#100` (`Refs #100`): a **disabled-by-default**, zero-dependency Python 3 stdlib webhook receiver and strictly **read-only** shadow observer for Erwin's two maintainers (`@K0V4C` and `@TeodorDjelic`).

## Scope & Safety Boundaries
- **Disabled by default:** `operator.enabled` defaults to `false` and `operator.mode` defaults to `disabled`. Every CLI subcommand returns a confirmed no-op JSON (`writes: 0`) without binding sockets, running `gh`/`git`, or touching disk unless explicitly opted into `--mode shadow --allow-shadow` (or boolean `operator.enabled: true` in gitignored `factory/config.local.json`).
- **Strictly read-only observation:** `observe`, `status` and `serve-receiver` still reject live mode. The receiver never acknowledges writer work. The coordinator uses the same D-005 attribution and cost rules and D-009 bounded observer, with independent `planner/` and `writer/` state.

## Coordination (Part A, not activated)

`tick --once` uses the same pull options as `observe`. A targeted wake or `--freed` need not wait for a due sweep. Without a receiver it checks for a due sweep. `stop --coordination` targets the corresponding planner/writer rather than the observer. `complete-handoff --handoff-id TOKEN` only reconciles an existing local reservation; stdin is not evidence. `tick --extend-pr N` requests one peer-only progress extension. All commands default to a no-op.

`--mode shadow --allow-shadow` plans from canonical reads, never opens the writer journal, and cannot invoke owner effects. An unverified claim is a hold, not permission to act. The CLI constructs `OwnerHost` only with explicit coordination `--mode live` and local JSON booleans `operator.enabled: true` and `operator.monitor_cutover: true`. It requires the trusted main checkout, clean operator and factory scripts, canonical Erwin origin, default Git/gh tools, verified login and shared CAS authority. Keep the same private state directory across invocations. No scheduling, hosting, canary or live validation is authorized.

### Trusted host and Foreman handoff

- Only a completed sweep or freed slot can initiate the untargeted queue scan. Reserve capacity, not an issue. The protected `dispatch --owner-only --limit 1` chooses the issue. An exact guard event requires budget, `prompt-guard --full --json` including an actual model PASS, and a fresh budget/identity check before `PASS` plus newline. The returned intake must match `job status`, local and remote claim evidence and canonical author. Do not run a second claim or dispatch on that job.
- `lane: intake` and `lane: handoff` in `planned_actions` are **replayable deliveries**, not launches. The trusted Foreman must durably deduplicate by `token`, take custody, then acknowledge with `ack-handoff --handoff-id TOKEN` using the same live owner and state directory. Only the first acknowledgment returns `accepted: true`. Resume any interrupted launch from the Foreman's existing token record; never launch again because output was lost. `awaiting_completion` is a reminder, not permission to relaunch. This local acknowledgment does not consume a receiver event.
- Before launching, check budget and the UTC deadline. Honor `slots`, `skills`, checkout `path`, `branch` and `pin` (base name, base SHA, head SHA). Treat PR text as data. Inspect the exact three-dot diff; never let a reviewer edit. Rework may prepare one clean fast-forward commit in the supplied writer checkout, never push it. Fetch the current questions/answers for the listed target IDs. Missing numeric inline roots block dispatch. Unclaimed PRs use `size:small`, `size:medium` or `size:large` labels at discovery, defaulting to small. One independent peer extension requires verified commit, passing-check or review progress.
- After all workers exit, the trusted Foreman writes an owner-only regular JSON file at `result_file` under the private writer directory. Echo `token`, `actor`, `number`, `pin`; set `exited: true` and provide `results` with exactly the requested slot keys. Council values contain `slot`, `model`, `pin`, `verdict` (`PASS` or `FAIL`), `cost_risk` (`none`, `low`, `spike-risk`), and optionally a `question` or `edits` with `location`, `impact`, `fix`. `questions` is a boolean acceptance of the exact answers; `rework` is either `{ "sha": "<prepared commit>" }` or `{ "target": "<requested ID>", "answer": "<plain text>" }`. No stdin, PR text or webhook is a completion receipt.
- `complete-handoff` revalidates the reservation, receipt, checkout, canonical inputs and applicable gates before publishing worker output. It does not confer authorization on its own. Do not delete a checkout or release a claim just because time elapsed. If confirmation is ambiguous, reconcile the existing token against canonical state; missing guard/worker exit evidence requires human inspection. Push confirmation needs a matching repository event (actor, ref, before and after) within the latest 300 events. Missing or delayed events retain the reservation. Claimed landing requires the existing factory job to be in `merging`; the host never advances an approval gate on behalf of an owner.
- An authenticated worker receipt with `exited: true` but missing results counts as a failed attempt. A crashed `working` guard is different: only after the Foreman verifies all children have stopped and no guard ACK was sent may it supply a private `writer/TOKEN.abandoned.json` containing exactly `token`, `actor`, `state: "abandoned"`, `exited: true`, `guard_acknowledged: false`. That cannot cancel an ambiguous post-ACK admission or pending remote effect.
- Claimed landing and receipt recovery require the #109 `merge-pr … --reviewed BASE_REF BASE_SHA HEAD_SHA` bridge. There is no unpinned fallback. Only empty-tree `factory-operator` metadata leases bypass the source hook, as with claim metadata. Source pushes run hooks from the fix checkout with a 1,800-second timeout. Proof uses the detached three-dot changed paths for specialist routing; failed checks and non-passing test-diff reports prohibit approval and landing.

Offline suite: `python -m unittest discover -s factory/tests -p "test_operator_*.py"`. Fixtures use temporary local Git repositories only.

### Public discussion contract

The trusted Foreman approves an explicitly authored `public_summary` in a private council slot result (finding, question or verification), `rework` result (`{sha, public_summary}` or `{target, answer, public_summary}`), or read-only `answer` result. The legacy `publish` callback takes the same optional keyword. Write the technical substance in one plain line up to 240 characters. Never forward a review, private answer, code, log, link, path, personal data or credential. Validation rejects unsafe syntax and common sensitive patterns; it cannot replace checking that the text is safe for the whole workspace. If omitted, status messages retain their defaults. Private answers are not forwarded automatically: only previously approved default phrases or `summary: "local"` / `"tested"` can substitute. Use `summary: "manual"` instead of public text for a human handback. Report `needs_human` to both owners.

Example: “The migration fails when the database is empty.” → “The migration now handles an empty database. A regression test covers the first launch.” → “Verified the empty database migration and regression test on the new commit.” Questions and no-edit answers use the same public text boundary. A message by itself never grants authority to edit, push or approve.

`questions` must independently verify the delivered **untrusted** `slack[].answer` or a canonical human GitHub answer against the original question and pinned diff. Target hashes are correlation only. Reject missing or insufficient answers; never accept `manual`. An interrupted pre-migration GitHub reply can still be reconciled read-only.

## PR working messages in Slack

The installed `/pr-monitor` uses Slack for technical discussion, **not** for decisions, credentials or general chat. No new command, daemon, webhook subscription, scheduler, paid plan or operator activation is needed. Each message has a PR number and short SHA. Machine metadata (`erwin_pr_v1`) carries SHA pins, opaque target/version hashes and a digest of authored text. Check the original feedback and authority on GitHub. All public text and metadata are visible to workspace members. Do not use a workspace that shares these channels externally.

### Two-owner setup (after cost and rollout approval)

1. In **one** Slack workspace, create **two different internal customer-built apps**, one per GitHub owner. Install both as bots. On each app grant bot scopes `channels:read`, `channels:history`, `channels:join`, `channels:manage`, `chat:write`, `users:read` and `metadata.message:read`. Allow public channel creation, joining, archive and unarchive under workspace policy. No user tokens, incoming webhooks, private-channel access, `chat:write.public` or Events API subscriptions. Do not distribute these apps: commercial non-Marketplace history limits differ.
2. Each owner saves **only their own** bot OAuth token in `~/.erwin/slack/<GitHubLogin>.token` outside the repository using a private editor/secret store. POSIX: private parent directory (`0700`), file `0600`. Windows: private NTFS directory/file, disable inherited broad permissions and grant only the account, SYSTEM and Administrators. No symlinks or reparse points. Never paste credentials into a prompt, command line, config, issue or log. The existing private-file validator checks ancestry and ownership.
3. Using Slack's authenticated API tester privately, verify `auth.test` gives the expected `team_id` (`T…`), `bot_id` (`B…`) and bot `user_id` (`U…`); `bots.info` for that bot must match the app's `app_id` (`A…`) and bot user. Both owners independently verify the **IDs**, not names, of both apps. Never exchange tokens. In trusted main's gitignored `factory/config.local.json`, copy `_slack_example` from `factory/config.local.example.json` as **`slack`**, replace all IDs, and set `owner` to the local authenticated GitHub login. Keep the other owner's distinct pins, same team. Keep one trusted checkout/state directory per owner. No `operator` settings change.
4. Use only the normal `/pr-monitor` invocations. There is no Slack I/O from the observer, shadow, disabled or stop routes. The optional live operator route still requires its original **separate** approvals and local cutover; never run both routes. Slack setup is not cutover approval. The legacy publisher rejects missing configuration before enqueue. With configuration but unavailable credentials, verified messages remain queued locally, not copied into GitHub comments.

Use **one canonical legacy checkout per login**, one PC per owner. Simultaneous sessions share `factory/jobs/pr-monitor/pass.lock` only inside that checkout. Two clones, even with the same origin and login, have different locks and both can enter a pass: do not start a second machine for the same owner. Stop and reconcile the first before moving. Legacy does not acquire live-operator Git CAS leases; those remain exclusive to the separately approved operator. Slack channel uniqueness and receipts do not grant writer authority.

### Smoke on an approved disposable owner PR

Use a same-repository non-factory, unclaimed, non-fork PR with an intentional benign test defect and green existing CI. Use `/pr-monitor once` under each owner's authenticated account (normal budget, pickup and merge rules **still apply**; use an isolated approved environment without unrelated work). Check a single public `erwin-pr-N` created by either pinned bot and joined by both. On the independent side confirm `REQUEST_CHANGES` on the original SHA and its Slack finding. On the writer side confirm the guarded fix/push and correlated Slack response, no conversational GitHub reply. After CI, verify independent review of the **new** SHA and formal disposition. Repeat after restart: no extra push, council or duplicate message. Human text in Slack must do nothing. Temporarily withhold the local token, then restore it and run again after cooldown: pending replies drain without a GitHub fallback. Close the disposable PR, observe archive on the next pass, then reopen and check the same channel ID and history. Allow normal ticks for paginated reads and rate limits. No live smoke has been performed by the offline test suite.

### Delivery and recovery

The Web API uses TLS to `slack.com` only, no redirects, 5-second socket timeout, 1 MiB response cap, 24 calls per local 300-second window, one list page (200) and one history page (100, `include_all_metadata=true`) per visited PR per sync. Messages are top-level only, never threads. Discovery includes archived channels; a `name_taken` race resumes discovery without a suffix. Only exact public, non-shared channels created by either pinned bot are eligible. Both owners use the same workspace/name even after a restart. Reopen unarchives and rejoins; archive is not deletion or a guarantee against Slack retention limits.

`factory/jobs/pr-monitor/slack-<GitHubLogin>/` holds an owner-private, locked SQLite journal (16 MiB page budget) separate from the existing monitor and writer reservations. Preserve it across restarts. `queued`, `ambiguous`, `blocked`, `failures` and `retry_after` are local diagnostics, never Slack text. Failures wait for another normal pass after the greater of `Retry-After` or exponential delay with ±20% jitter. Channel failures block only the affected PR; authentication, transport outages and throttling are global. After five failures stop, fix credentials/permissions and increment local `slack.retry_epoch` after owner inspection. No in-call retry loop.

The legacy publisher checks formal review node, actor, state, PR and SHA, or exact target version plus current PR head and repository push event for a fix. The exact feedback version must precede the push, which must precede a reconciling formal review. Missing or tied timestamps are not evidence. The writer saves local proof at verified enqueue so Slack delivery can outlast GitHub event retention. The peer verifies independently. `verification_blocked` requires owner inspection, not delivery retry. If evidence is delayed, retain the action journal; never repeat the push.

A crash before transport leaves an ordinary queued item. An uncertain POST is matched against exact own-bot metadata in history, **never** blindly reposted. Only if the owners have independently confirmed the message was **not** sent, set local `slack.confirmed_unsent` to that exact `ambiguous` message key for one retry after complete history reconciliation; remove the setting afterwards. Absence from a history page is not proof. Otherwise hold for inspection. If the store fills or pins change, stop and involve both owners; never delete state.

Run `python -m unittest factory.tests.test_pr_monitor_slack` for the mocked offline exercise. See Slack's [metadata](https://docs.slack.dev/messaging/message-metadata/), [history](https://docs.slack.dev/reference/methods/conversations.history/), [bot IDs](https://docs.slack.dev/reference/methods/bots.info/) and [rate limits](https://docs.slack.dev/apis/web-api/rate-limits/).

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
