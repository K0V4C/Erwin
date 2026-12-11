# Factory Backlog

Add candidate tasks below as unchecked items, or use GitHub Issues labeled `factory`.

## Deferred Factory Infrastructure (Remember for Later)
- [ ] **#2 — True 5-Platform GitHub Actions Build Matrix**: Add `.github/workflows/erwin-builds.yml` with `macos-latest` (`flutter build ios --no-codesign` + `flutter build macos --release`), `windows-latest` (`flutter build windows --release`), and `ubuntu-latest` (`flutter build apk --debug` + `flutter build linux --release` + `flutter build web`) so `validate-builds` can verify real compilation on all 5 platforms on PRs before reviewers run. *(Explicitly deferred by @K0V4C until after first working app iteration.)*
- [ ] **#8 — OFS LLM-as-a-Judge Scorers & Self-Improvement Loop**: Add Open Factory Spec rubrics (`factory/scorers/{spec-fidelity,review-efficiency}/scorer.md`), a `./factory/bin/score` ledger (`factory/metrics/scores.jsonl`), and a `self-improver` agent to automatically audit recurring failure/rework trends and propose prompt/convention refinements. *(Deferred by @K0V4C for future factory iterations once enough real job history accumulates.)*

## Product Features
- [ ] Run `/factory plan` against `docs/product-spec.md` to generate the initial MVP GitHub Issues queue.

