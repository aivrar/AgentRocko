## Completed first phase / current result

See [2026-10-03-HARNESS-NATIVE-PRIMARY-RESULTS.md](2026-10-03-HARNESS-NATIVE-PRIMARY-RESULTS.md).
C389/C390 record this initial selection and failed-quality turn; C391/C392 repair
the paging/status issues and record the readable new answer. Owned source/model/
browser processes are stopped. Same-model reviewer advice remains open.
Earlier in-progress text below is historical, not the current checkpoint.

# Harness managed-local primary: source and user journey

2026-10-03. Continues the harness roadmap; Claude's spot audit is help, not a stop.
C374/C375 already recorded its repairs. No app/native build, install, activation,
download or credential access in this slice.

## Source changes

A user can select an exact existing saved local load setup in Models > Connect.
The revisioned settings retain that snapshot across restart without starting a
model or reserving a GPU. Models > Load applies the same snapshot and requires a
fresh resource/identity review. The fleet remains the sole owner of inference,
loaded-context readback, process containment and capacity.

Every native primary dispatch binds the conversation/operation caller namespace,
loaded configuration and generation. API and CLI primary choices remain available
and clear only the prior native primary; reviewer and other settings are retained.
Completed chat, direct inference and recursive results replay before trying to
bind a running model. Previously stored settings keep their exact normalized
shape, and no tool catalog or API contract was changed.

UI inspection corrected the help destination to Models > Load, put the local
heading above its controls, and returns a saved local primary to that connection
path on the first status load without overriding subsequent user choices.

## Checks

- 69 final runtime cases pass (11 new local-primary plus 58 related runtime,
  recursive-memory and request-identity cases).
- 55 final first-connection UI cases pass.
- 17 relevant fleet/resolver boundary cases pass; 17 deselected.
- Earlier settings/bootstrap/endpoint batch: 116 existing cases passed; two new
  fixture errors were repaired and are covered by final native-primary tests.
- Ruff clean. Twelve source/test files are individually recorded; 18,058 unchanged
  lines retain exact bytes including their endings. pyproject.toml is unchanged.
- Self-audit found binding before completed recursive replay. Its regression fails
  on the draft and passes after moving binding to actual dispatch.

## Live journey (qualification in progress)

The source app uses fresh private settings and actual installed qualification
metadata. At revision zero no CLI or endpoint was configured. An existing exact
Qwen/Buun 16K setup was saved, selected through the headed UI, and persisted at
revision one after restart. Startup did not load it. Screenshots and requests are
saved in the packet below.

The first load correctly failed resource admission because the qualification
launcher reused an older test broker database. This was an operator isolation
mistake, not a model or production harness failure. The launcher now gives this
private state its own broker/configuration. No effect retry was made until the
failed attempt was terminal and source/browser cleanup was confirmed.

Pending: real primary chat, unload/status checks and owned cleanup. This is not
clean-machine sign-in, installed/native acceptance or general local-orchestrator
qualification. No rating or broad backlog status is changed by this feature.

## Evidence / resume

[Packet](artifacts/maintenance/harness-managed-local-primary-20261003/README.md)
contains originals, final snapshots, source changes, exact test logs, self-audit,
headful UI commands/screenshots and startup/shutdown receipts. Historical failed
drafts remain evidence; do not rerun one-time scripts or successful checks.

Next focused proofs remain genuine reviewer-suggestion admission into another
campaign version and useful learned procedures on the planned held-out pairs.
