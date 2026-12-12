---
name: ponytail-debt
description: Read-only audit of shortcut comment markers into a debt ledger for reporting deferred items to track as follow-ups in factory/backlog.md or GitHub Issues.
---

> **Provenance:** Vendored from [DietrichGebert/ponytail](https://github.com/DietrichGebert/ponytail) at pinned commit `4b36f09c2754e7663f93afe1ee8b79b684e59356` (MIT License; see `.github/skills/ponytail/LICENSE`). Adapted minimally for Erwin's guardrails.

Every deliberate ponytail shortcut is marked with a `shortcut:` comment naming
its ceiling and upgrade path (older code may say `ponytail:`). This collects them into one ledger so a deferral
can't quietly become permanent.

## Scan

Grep the repo from the repository root for comment markers, skipping `.git` and everything the
`.gitignore` files ignore (dependencies, build output, caches, in any stack). Resolve and check the
repository root first so a failed discovery aborts instead of running `git -C "" grep`:

```bash
repo_root="$(git rev-parse --show-toplevel)" || { echo "Error: not inside a Git worktree" >&2; exit 2; }
git -C "$repo_root" grep --no-index --exclude-standard -nE '(#|//|/[*])[[:space:]]*(shortcut|ponytail):'
```
(Add other comment prefixes if your stack uses them.)

Check the command exit code: `0` means markers were found, `1` means zero matches (clean ledger), and any exit code `>1` (including root-discovery exit `2`) is a scan failure (report the error and do not claim a clean ledger).

If the user names their own marker word, grep for that word instead.

Each hit is one ledger row. The comment prefix keeps prose that merely mentions
the convention out of the ledger. Skip hits that are not a deferral, like a note
about a keyboard shortcut.

## Output

One row per marker, grouped by file:

`<file>:<line>, <what was simplified>. ceiling: <the limit named>. upgrade: <the trigger to revisit>.`

The convention is `shortcut: <ceiling>, <upgrade path>`, so pull the ceiling
and the trigger straight from the comment. Want an owner per row too? add
`git blame -L<line>,<line>`.

Flag the rot risk: any marker comment that names no upgrade path or
trigger gets a `no-trigger` tag, those are the ones that silently rot.

End with `<N> markers, <M> with no trigger.` Nothing found: `No shortcut debt. Clean ledger.`

## Boundaries

Reads and reports only, changes nothing. One-shot.

## Erwin Guardrails

- This skill strictly inspects and reports only; it never modifies code, `factory/backlog.md`, or GitHub Issues directly.
- Any creation of `factory/backlog.md` entries or GitHub Issues, and any removal or resolution of `shortcut:` comments, must happen in a separate authorized follow-up through Erwin's normal isolated git worktree, PR, `./factory/bin/gate`, and 3-model review flow.
- Erwin's ban on committed `TODO`/`FIXME` comments (`AGENTS.md`, `factory/stages/GOALS.md` G6) remains strictly enforced; never introduce `TODO`/`FIXME` comments or untracked `shortcut:` deferrals in committed code.
