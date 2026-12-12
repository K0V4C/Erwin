---
name: ponytail-help
description: Quick reference card for Erwin's five vendored Ponytail skills and lean levels.
---

> **Provenance:** Vendored from [DietrichGebert/ponytail](https://github.com/DietrichGebert/ponytail) at pinned commit `4b36f09c2754e7663f93afe1ee8b79b684e59356` (MIT License; see `.github/skills/ponytail/LICENSE`). Scoped to Erwin's five installed skills.

# Ponytail Help

Display this reference card when invoked. One-shot, do NOT change mode,
write flag files, or persist anything.

## Levels

| Level | Trigger | What changes |
|-------|---------|--------------|
| **Lite** | `/ponytail lite` | Build what was asked, name the smaller option in one line. |
| **Full** | `/ponytail` | The smallest complete change, a check where the logic needs one, and a reply that names what was skipped and any risk. Default. |
| **Ultra** | `/ponytail ultra` | Also questions the request and pushes back before building. |

Level sticks until changed or session end.

## Installed Skills in Erwin

| Skill | Trigger | What it does |
|-------|---------|--------------|
| **ponytail** | `/ponytail` | Smallest-complete-change mode: least new code, clear replies that name skipped work and risks. |
| **ponytail-review** | `/ponytail-review` | Quality review of a diff: bugs, security, load, missing tests, speed, what to cut. Each finding says what goes wrong and how to fix it. |
| **ponytail-audit** | `/ponytail-audit` | Read-only quality and lean audit for the whole repo, ranked. |
| **ponytail-debt** | `/ponytail-debt` | Read-only ledger of `shortcut:` comments to track as follow-ups in `factory/backlog.md` or GitHub Issues. |
| **ponytail-help** | `/ponytail-help` | This reference card. |

## Deactivate

Say "stop ponytail" or "normal mode". Resume anytime with `/ponytail`.
`/ponytail off` also works.

## Erwin Guardrails

- Erwin vendors only the five project-local skills listed above. Upstream `ponytail-task-to-pr`, `ponytail-gain`, and global user-home hooks/plugins are intentionally excluded in favor of `/factory`, `./factory/bin/gate`, and Erwin's mandatory 3-model parallel review panel.
- Interactive `/ponytail*` skills complement `/factory` and never bypass `./factory/checks.sh`, isolated git worktrees, `protected_paths`, behavioral tests, security, accessibility, or Erwin's ban on committed `TODO`/`FIXME` comments.

## More

Upstream docs + examples: https://github.com/DietrichGebert/ponytail/tree/4b36f09c2754e7663f93afe1ee8b79b684e59356
