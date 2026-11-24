# Agent Rocko H5 benchmarked learning report

Date: 2026-08-28

Status: H5 backend foundation implemented and controlled-mechanism qualified;
representative semantic learning and live policy selection remain open

## Outcome

AR now owns one traceable backend path from normalized experience to a shadow
candidate, frozen paired evaluation, independent review, historical-failure
replay, explicit canary, activation, restart, and exact rollback.

Implemented and qualified:

- content-free normalized trajectories with step-local evidence, reviews,
  failures/repairs, resource usage, provider cost, and user acceptance;
- immutable trajectory storage with replay collision and hash verification;
- frozen held-out case/fixture identities and complete paired results;
- acceptance- and quality-first comparison with an exact one-sided sign test;
- independent review cryptographically bound to both result manifests;
- a deterministic explicit-DAG offline simulator with time, memory, and
  concurrency budgets and strict non-executable policy data;
- immutable historical-failure fixtures, frozen development/held-out splits,
  evaluator exposure, candidate-provenance leakage checks, and exact replay;
- content-addressed shadow candidates invisible to ordinary production work;
- assignment-only canaries, all-pass activation, durable evidence and lifecycle
  ledgers, restart reconstruction, tamper detection, and exact rollback;
- one canonical coordinator joining provenance, regression, and qualification.

No UI work, model loading, GPU use, provider credential, second Python, venv,
new port, engine install, or optional-component build occurred.

## Doctrine applied

**No fancy precarious voodoo code** means policy files are strict JSON data,
task graphs and splits are explicit, evidence is content-addressed, state is
transactional, and every trust transition is named and tested. There is no
runtime code injection, prompt-string policy selection, reflection dispatch,
random holdout assignment, mutable in-place policy, or silent fallback pass.

**Speed is King; Quality is God** means the system measures paired accepted-
result latency and cost, but acceptance and quality regressions fail before
speed is considered. Faster failure is explicitly a tie. A candidate cannot
trade verification, historical regressions, review, canary safety, or rollback
for a lower elapsed number.

## Controlled evidence

- Frozen cases: **20**.
- Paired result: **20 wins, 0 losses, 0 ties**.
- Acceptance: baseline 20/20; candidate 20/20.
- Controlled quality: baseline and candidate 1,000,000 micros; zero regressions.
- Mean simulated elapsed time: FIFO **790 us**; required-critical-path
  **395 us**; 50% lower.
- Exact one-sided sign-test p-value: **1 millionth**.
- Historical failure replays: **3 passed**.
- Explicit canaries: **3 passed**.
- Restart reconstruction and exact rollback: passed.
- Focused H5 gate: **22 passed in 2.21 seconds**; Ruff clean.
- Broad backend gate: **1,290 passed, 5 skipped, 353 subtests passed in 84.60
  seconds**.

These are deterministic control-mechanism results, not wall-clock model
benchmarks. The machine's GPUs remained untouched.

## Honest rating

H5 foundation completeness is **78%**. It is not 10/10 because the following
material proof is still absent:

- representative live model-backed agent task trajectories and user outcomes;
- promoted real skill, routing, context, or model-policy candidates;
- live harness consumption of the selected artifact on ordinary operations;
- automatic rollback driven by qualified production/canary health metrics;
- a larger non-synthetic historical failure corpus;
- neutral equivalent-task measurement against the principal harnesses.

The architecture now prevents unqualified learning from leaking into ordinary
work and supports traceable reversal. H6 backend ecosystem/product surfaces
can proceed, while live semantic qualification remains an explicit later gate.
