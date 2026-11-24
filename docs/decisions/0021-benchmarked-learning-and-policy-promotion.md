# ADR 0021: Benchmarked learning and policy promotion

Date: 2026-08-28

Status: accepted and foundation-qualified on a controlled offline fixture

## Context

TQ contains trajectory capture, learned-skill admission, PRM/LoRA experiments,
and an opt-in improvement scheduler. Those are useful donor ideas, but final-
trajectory labels are weak step supervision, its learned corpus was not proven
active, and feature names do not prove benefit. AR needs learning that cannot
silently lower quality, contaminate held-out evidence, or place an unqualified
candidate into ordinary work.

The governing rules remain **No fancy precarious voodoo code** and **Speed is
King; Quality is God**. Learning therefore uses explicit immutable evidence,
ordinary deterministic algorithms, independent identities, and reversible
state. Faster failure is never a win.

## Decision

### Content-free normalized trajectories

`LearningTrajectory` records hashes and bounded structural facts rather than
raw prompts or outputs. Each step carries its exact action/evidence hashes,
status, latency, CPU/RSS/GPU time, provider tokens/cost, repair flag, and review
finding count. The trajectory binds fixture/split/workload/session/operation/
capsule/build/policy identity, artifacts, outcome, quality, user acceptance,
reviewers, and exact summed provider cost. SQLite records are immutable and
rehash on replay.

### Frozen paired held-out gates

`HeldOutPolicyGate` freezes at least 20 exact case IDs and their manifest,
fixture hash, baseline/candidate, proposer/evaluator/reviewer separation,
quality tolerance, performance floors, and significance threshold before
promotion. `HeldOutPolicyEvaluator` requires complete paired case sets and an
independent review bound to the exact baseline and candidate result manifests.
Acceptance and quality non-regression precede speed and cost. A one-sided exact
binomial sign test supplies the statistical gate; faster or cheaper rejected
work is a tie, never improvement.

### Explicit offline planning simulator

`OfflinePlannerSimulator` is a CPU-only deterministic mechanism qualifier
informed by `rl-agents` planning and budget concepts. It schedules explicit
acyclic task DAGs under fixed time, memory, and parallelism limits. Policies
are strict data containing one supported strategy, not executable code. The
first frozen fixture compares FIFO with required-critical-path ordering. This
proves policy-selection mechanics only; it is not a semantic-agent or
competitor benchmark.

### Frozen historical-failure curriculum

`HistoricalFailureCurriculum` stores immutable content-addressed replay
fixtures. Every source, failure, repair, and fixture hash belongs to exactly
one case and split. Development cases may be used for training; held-out cases
may only be retrieved for evaluation and record the exact evaluator exposure.
Held-out hashes in candidate-training provenance fail closed. Qualification
requires an exact passing replay set by the gate evaluator.

### Shadow, canary, activation, and rollback

`LearnedArtifactAuthority` stores candidate bytes by content hash. A proposal
starts in shadow and cannot affect ordinary resolution. Qualification binds
the frozen gate, exact result manifests, independent review, and historical
replay records in one durable evidence record. Only explicitly named canary
assignments resolve the candidate; everyone else continues receiving the
active baseline. Every canary must pass, the baseline must remain unchanged,
and content must rehash before activation. The prior exact artifact remains
available for restart-safe rollback.

`BenchmarkedLearningAuthority` is the canonical product composition joining
training-provenance checks, required historical replays, and artifact
qualification. The lower stores remain explicit authorities rather than
hidden callbacks or dynamically discovered plugins.

## No-voodoo consequences

- Learned policy content is strict bounded data, never imported Python.
- Case membership and split are explicit; no task-text heuristic, random split,
  or mutable “holdout” list decides trust.
- Results, reviews, qualification, canaries, and rollback use exact IDs and
  hashes with durable SQLite transactions.
- All counts, bytes, metrics, fixtures, tasks, and canary sets are bounded.
- A missing case, stale baseline, failed review, quality regression, failed
  canary, corrupt content, escaped path, or held-out leak is a visible failure.
- No retry loop converts unavailable or invalid evidence into success.

## Rejected alternatives

- Promote a learned skill because its generating trajectory completed.
- Score speed before correctness or count faster failures as wins.
- Train on, tune against, or accidentally expose held-out failures to the
  candidate builder.
- Let the proposer evaluate or review its own candidate.
- Route an arbitrary percentage of production by a hidden hash function.
- Store mutable policy files or raw sensitive conversations in the learning
  index.
- Treat a controlled simulator as proof of real semantic or competitive
  superiority.

## Qualification evidence

The frozen 20-case fixture produced 20 paired wins, no losses or ties, no
acceptance or quality regression, equal perfect controlled quality, mean
elapsed time of 790 microseconds for FIFO and 395 for required-critical-path,
and an exact one-sided sign-test result of one millionth. Three historical
failures replayed successfully. Three explicit canary assignments passed;
activation survived authority reconstruction and exact rollback restored the
baseline.

The focused H5 gate reports 22 passed in 2.21 seconds with Ruff clean. The
broad backend regression gate reports 1,290 passed, 5 expected skips, and 353
passed subtests in 84.60 seconds. No model, GPU, provider credential, listener,
second Python, venv, or UI was used.

Exact commands and hashes are recorded in
`docs/qualification/2026-08-28-h5-benchmarked-learning.json`.

## Honest remaining boundary

H5 foundation completeness is 78%. Representative live agent workloads,
actual learned skill/routing/context/model candidates, live model-harness
selection, production-metric automatic rollback, real user-acceptance signal,
and a neutral competitor benchmark remain open. The controlled fixture proves
that AR can qualify and reverse an explicit policy improvement; it does not
prove that AR has learned better semantic reasoning.

Owners: ADR 0016, ADR 0018, ADR 0019, and ADR 0020
