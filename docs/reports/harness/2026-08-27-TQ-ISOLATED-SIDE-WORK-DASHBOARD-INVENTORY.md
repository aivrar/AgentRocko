# TQ isolated side-work dashboard inventory for Agent Rocko

Date: 2026-08-27

Source inspected read-only:
`E:\linux\template\app\apps\TQ_Server\isolated_side_work`

## Authority and interpretation

The user identified these files as extra future dashboards that were never
implemented in TQ and were never debugged as real product integrations. Treat
them as unqualified design/source donors for Agent Rocko, not as completed TQ
capabilities and not as applications to copy wholesale.

The source agrees with that boundary. Its own READMEs repeatedly call the
projects local-only, isolated, shadow, representative, fixture-backed, and
disconnected from the running application. Test and build scaffolding exists,
and several directories contain old dependency/build output, but that does not
prove live TQ integration, real-data correctness, or production qualification.
No dashboard tests or builds were run during this read-only AR inventory.

## Six prototype projects

### Model Meter Dashboard

Proposed surfaces:

- model/agent token use and cost, including explicitly unknown price coverage;
- routing and fallback explanations and local dry-run previews;
- capacity, queue, context pressure, SLO, and saturation forecasts;
- model portfolio, agent attribution, failures, trends, and collector health.

This is the one partial exception to the otherwise fixture-only group. It has a
one-shot Python collector intended to open TQ conversation history read-only,
read the budget ledger/telemetry, and write a bounded aggregate snapshot. It is
not a watcher, control plane, live adapter, or integrated dashboard. Its routing
and capacity views remain representative simulations.

### Model Training Workbench

Proposed surfaces:

- dataset versions, fingerprints, filters, splits, masks, and templates;
- immutable training recipes, SFT/DPO and LoRA/QLoRA configuration;
- resource/disk/duration preflight;
- run telemetry, curves, checkpoints, stopping and resume planning;
- evaluation gates, PEFT/GGUF conversion and quantization;
- artifact lineage, llama.cpp qualification, registration, and promotion.

It is entirely fixture-backed. It does not inspect hardware or packages, start
training, create checkpoints, convert/quantize artifacts, invoke llama.cpp, or
register a model. Every apparent action is an in-memory preview.

### Operations Governance Console

Proposed surfaces:

- tool, skill, and connector authority inventory;
- approvals and policy violations;
- configuration changes, drift, review, and rollback evidence;
- data inventory, redaction, retention/deletion planning, and audit ledger.

It is entirely representative and disconnected. Rehearsal controls update page
state only; they do not approve, invoke, mutate, export, retain, or delete real
TQ state.

### Incident Command Center

Proposed surfaces:

- incident register, severity, blast radius, alerts, and correlated timeline;
- bridge, routing, providers, tools, inference, and metering posture;
- provider availability, latency, rate limits, quota, credential-test metadata,
  and model-catalog changes;
- rehearsals for route draining, admission pause, and fallback adjustments.

All incident/provider data is representative. No log, database, event stream,
route, queue, service, provider, tool, credential, or model state is read or
changed. Production controls are only described.

### Evaluation & Regression Lab

Proposed surfaces:

- fixed-suite evaluation history and evidence confidence;
- baseline/candidate comparisons across models, agents, presets, and routes;
- regression tracking, scorer/coverage contracts, and promotion-readiness
  gates for quality, tools, latency, cost, and evidence volume;
- bounded evaluation-run planning.

It is fixture-backed and disconnected from TQ, model endpoints, benchmark and
scorecard data, Model Meter, and Incident Command. A run preview never calls a
model or starts a benchmark.

### Context & Memory Observatory

Proposed surfaces:

- session context occupancy, headroom, peaks, tool-result load, and pressure;
- memory provenance, trust, confidence, review, expiry, recall, and stale state;
- recall accounting and context lifecycle events such as summarization,
  pruning, truncation, fallback, and child-session projection;
- local what-if pressure projection.

It is fixture-backed and disconnected from TQ agents, databases, endpoints,
logs, prompts, completions, recalled content, and tool content.

## Broader backlog represented by the prototypes

`tq_dashboard_control_panel_ideas.md` maps ten intended operational areas into
the prototypes:

1. Model Meter and Cost.
2. Routing and Fallback Explorer.
3. Capacity, Queue, and SLO Monitor.
4. Incident Command Center.
5. Context and Memory Observatory.
6. Evaluation and Regression Lab.
7. Tool Safety and Approval Console.
8. Provider and Credential Reliability.
9. Change Management and Configuration Drift.
10. Data Governance and Retention.

It also names still-missing shared infrastructure: a unified read-only
observability gateway, shared operations shell, adapter/collection health,
trace search, operator inbox, durable history, replay/time travel, budget
enforcement, controlled promotion/rollback, notifications, extension SDK, and
system doctor/integration wizard.

## Agent Rocko transfer decision

These ideas belong in the AR product horizon, but the six Node projects must
not be appended as six independent applications, dependency installations, UI
servers, or public ports.

AR should:

- consolidate the useful views into its unified Operations Center, model/fleet
  explorer, Orchestrator Control Center, evaluation/training workspaces, and
  diagnostics/logging surfaces;
- reuse qualified information architecture, typed fixture shapes, safe
  read-only defaults, reducers, and visual interaction patterns where useful;
- replace fixtures with AR-owned versioned event, receipt, resource, logging,
  component, evaluation, training, memory, and governance contracts;
- serve the views through the one AR shell and public ingress on port 10190;
- share one frontend toolchain/dependency installation rather than retaining
  six duplicate React/Vinext package graphs;
- keep mutation behind explicit authority, exact previews, confirmation,
  durable tell-all logging, receipts, and rollback;
- qualify live-data freshness, redaction, restart behavior, performance,
  cancellation, failure, and cleanup before calling any surface implemented.

The Cloudflare/Vinext `worker/index.ts` files are generic preview/build adapters;
they are not TQ backend integrations and should not dictate AR deployment.

## Current conclusion

The dashboards are valuable and materially more detailed than the earlier AR
summary implied. They must be included in the donor-transfer inventory. Their
current status is **design-rich shadow prototype, operationally unqualified**.
They expand AR's future UI beyond the four donor application interfaces, but
they do not change the current statement that the unified AR dashboards remain
to be implemented and debugged against AR's real backend.
