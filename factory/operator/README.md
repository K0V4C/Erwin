# Erwin Operator — Slice 1 (Signed Loopback Receiver + Read-Only Shadow Observer)

This package implements **Slice 1** of Issue `#100` (`Refs #100`): a **disabled-by-default**, zero-dependency Python 3 stdlib webhook receiver and strictly **read-only** shadow observer for Erwin's two maintainers (`@K0V4C` and `@TeodorDjelic`).

## Scope & Safety Boundaries
- **Disabled by default:** `operator.enabled` defaults to `false` and `operator.mode` defaults to `disabled`. Every CLI subcommand returns a confirmed no-op JSON (`writes: 0`) without binding sockets, running `gh`/`git`, or touching disk unless explicitly opted into `--mode shadow --allow-shadow` (or boolean `operator.enabled: true` in gitignored `factory/config.local.json`).
- **Strictly read-only:** Zero GitHub write methods, zero `git push`/`fetch`/`worktree`, zero work-ack API, zero LLM/subagent dispatch, and `--mode live` is rejected as deferred to `#100` follow-up.
- **Full writer/merge preservation:** The full writer/merge operator code and its exclusive tests remain pinned at `refs/erwin-recovery/issue-100/full-operator-43493e3` for later `#100` rollout after protected maintenance (`PM-1`, `PM-2`) and external hosting/cost sign-off.
- **Historical `D-005` note (`docs/decisions.md`):** `D-005` in `docs/decisions.md` was recorded before the owner-authorized split of `#101` (and `docs/decisions.md` is intentionally not edited in this slice to avoid overlapping another active worktree). In Slice 1, `D-005`'s **marker-stripping rules** (standalone hidden `<!-- erwin: Re: ... -->`, legacy `Re:`, CommonMark code spans, fences, blockquotes) and **commit attribution rules** (exact official Copilot trailer alongside independent verified owner author/committer checks, noreply-only human trailers, zero substring trust) remain active in `comments.py` and `observer.py`, while `D-005`'s **per-slot council cost-risk gate** applies to the deferred writer/review-submission follow-up pinned at `refs/erwin-recovery/issue-100/full-operator-43493e3`.

## CLI Security & Transport Rules
- **Secret & token files only (never argv/logs):** `serve-receiver` requires `--secret-file` and `--tokens-file`; `observe --receiver-url ...` requires `--receiver-token-file`. All secret/token paths must be private regular files (symlinks rejected; POSIX `chmod 600` required). `--tokens-file` must map a non-empty subset of `trusted_owners` (`K0V4C`, `TeodorDjelic`) to strictly distinct `>= 16`-character bearer tokens.
- **Loopback-only receiver & strict pull transport:** `serve-receiver --host` accepts only numeric loopback (`127.0.0.1` or `::1`; e.g., `0.0.0.0` is rejected). `observe --receiver-url` allows plaintext `http://` only for numeric loopback (`127.0.0.1` / `::1`, proxies disabled), requires TLS-verified `https://` for remote hosts, and refuses HTTP redirects.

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
