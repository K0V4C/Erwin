# Stage: Pre-Review Goal-Loop Critic

Run a fast, cheap goal-verification pass (`claude-haiku-5.5`) after deterministic `validate`
passes and **before** spending tokens on the 3-model review panel.

## Inputs
- `factory/stages/GOALS.md`
- `factory/jobs/<job-id>/spec.md`
- `factory/jobs/<job-id>/round-<N>/checks.md`
- `factory/jobs/<job-id>/round-<N>/diff.patch`

## Rules
- Check each goal G1–G6 objectively against the actual diff and spec.
- Output `VERDICT: PASS` only if every applicable goal is satisfied.
- Output `VERDICT: REVISE` with crisp bullet-point fixes if any goal is missed so `builder`
  fixes trivial misses cheaply before the 3-model panel ever runs.
