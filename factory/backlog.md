# Factory Backlog

Add candidate tasks below as unchecked items, or use GitHub Issues labeled `factory`.

## Active Factory Infrastructure
- [ ] **CI PR Merge Build Matrix (Active — [#8](https://github.com/K0V4C/Erwin/issues/8))**: Replaced the earlier deferred `#2` backlog item. Real native PR merge build validation across Android, iOS (`--no-codesign`), macOS, Linux, Windows, and Web is now tracked as ready GitHub Issue [#8](https://github.com/K0V4C/Erwin/issues/8) and implemented in its dedicated PR.

## Deferred Factory Infrastructure (Remember for Later)
- [ ] **#8 — OFS LLM-as-a-Judge Scorers & Self-Improvement Loop**: Add Open Factory Spec rubrics (`factory/scorers/{spec-fidelity,review-efficiency}/scorer.md`), a `./factory/bin/score` ledger (`factory/metrics/scores.jsonl`), and a `self-improver` agent to automatically audit recurring failure/rework trends and propose prompt/convention refinements. *(Deferred by @K0V4C for future factory iterations once enough real job history accumulates.)*

## Product Features
- [ ] Follow the dependency-ordered GitHub Issues roadmap (`#8`–`#45`) indexed in [`docs/roadmap.md`](../docs/roadmap.md) and grounded in [`docs/product-spec.md`](../docs/product-spec.md). All product, research, and cloud-gated issues start with `factory:needs-info` until explicitly activated by the owner.

