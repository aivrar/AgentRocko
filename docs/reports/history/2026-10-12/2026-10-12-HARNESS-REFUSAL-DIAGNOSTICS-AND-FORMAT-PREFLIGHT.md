# C1010: task refusals and remaining local formats

The C96 shadow review confirms C1009's research permission boundary. Its smaller
reporting issue is corrected in source: a task-permission refusal before a model
call now emits a preflight-refused diagnostic, without a fictitious provider start
or failure. The refusal remains durable and terminal on exact replay.

The existing failure record's closed host-failure field carries the new refusal
kind. Older failure/observation records remain readable; no saved events are
rewritten. Tool permissions, actual research authorization, routing/catalogs,
API contracts, budgets and provider requests are unchanged.

Verification: the new end-to-end refusal/replay case fails on C1009's false
provider events and passes after correction. All **54** cases in the final run
pass, covering that case, public-research dispatch, failure reconstruction,
task budgets and service cancellation. Unchanged lines retain their endings.
The live source process remains C1009; this diagnostic correction is not claimed
as live-tested.

## Local-format progress

The earlier format plan wrongly assumed its separately qualified runtime packs
were installed in this harness state. The first ExL3 plan refusal is preserved.
ExLlamaV3 was subsequently installed through the visible normal component UI;
the background setup completed. This was an optional component setup, not an
app distribution build. Frozen tasks and tests were not changed.

Normal ExL3 plan verification took 280.74 seconds; load took 290.54 seconds.
The supported route reported two available 16K slots and no active invocation.
These are cold setup measurements, not coding performance.

H2j's single UI request then failed at the **Grok lead's first model call**, with
a timeout after about 243 seconds. It created no workflow and never exercised
the ExL3 worker. No edit/test/result or independent review can be credited.
H2jb is one bounded retry using GPT 6.1 Sol as lead, a fresh original copy, the
same user request, unchanged frozen tests, the same permissions, and the already
loaded ExL3 model. No result is claimed while it runs.

HyperQwen remains next, with its full 32 GiB working-RAM reservation and normal
current-state component setup if needed. Bonsai remains excluded because the
earlier passing private binary does not match the available managed profile.
No repeated known-bad pairing or private runtime substitution is authorized by
this checkpoint.

## References

- [Operation roadmap](2026-10-12-HARNESS-EFFICIENCY-AND-SWARMS.md)
- [C1010 evidence](artifacts/maintenance/harness-swarms-20261012/checkpoint-C1010/manifest.json)
- [Final diagnostic changes](artifacts/maintenance/harness-swarms-20261012/research-diagnostic-source-changes.json)
- [Final targeted tests](artifacts/maintenance/harness-swarms-20261012/research-diagnostic-final.txt)
- [C96 whole-read acknowledgement](artifacts/maintenance/harness-swarms-20261012/shadow-C96-ack.json)
- [Original failed H2j request](artifacts/maintenance/harness-swarms-20261012/h2j-run.json)
- [Frozen retry criteria](artifacts/maintenance/harness-swarms-20261012/h2jb-criteria.json)

The broader operation continues. Public-research completion, coding-extension
acceptance, smaller-model quality, simple-task speed and useful learning retain
their stated limits; this receipt does not close them by inference.
