# C1080: bounded local comparison stopped at the quality gate

The serial half finished in 202.54 seconds and was correctly rejected. The parallel half was not started. There is no accepted speedup or lead-autonomy claim, and no production code changed.

## Actual result

Two operator-planned, read-only Qwen3.8-27B tasks used the same managed stock profile as the earlier accepted coding work: two 32K request slots, reasoning off, Q4_K_M weights and q8 KV. Sol 6.1 medium independently reviewed the output. Eleven exact cases and both source fingerprints were frozen and checked before inference. Both variants were prepared with identical source, prompts, routes and limits; only identifiers and worker concurrency differed.

- `chunks`: two complete source reads, then all five expected JSON answers with the correct types.
- `retry`: seven complete reads of the same 1,148-byte file, then tool-call markup instead of the six-case JSON answer. This is not an accepted answer.
- Sol independently read both files, validated the first answer and correctly rejected the missing second answer. It gave the correct six values itself. No timeout or transport-format failure is claimed for the reviewer.
- Eleven local calls and two Sol calls were recorded. Worker provider intervals span 140.44 seconds with zero overlap, as expected for the serial policy. The observed workflow finished in 202.54 seconds, inside the frozen 660-second observation ceiling. There were no retries, repair rounds, edits, tests or execution/edit task grants.
- Normal user chat visibility grants were created during operator setup. The frozen `no_new_grants` wording was too broad; it means no workspace execution/edit grants, not no grant records.

The independent offline qualifier checks exact JSON values and types, source hashes/content, source reads and review; `accepted` alone would not establish correctness. It does not treat Python boolean/integer equality as exact JSON equality. The oracle and comparison scripts are operator assistance, not model-owned planning.

## Time, UI and cleanup

Cold setup is separate: the plan-time check took 225.88 seconds and load took 229.21 seconds, followed by a ready check. These are observed endpoint intervals, not an attribution of every second to hashing or model initialization. No model download or runtime/app build occurred.

The source app ran in one visible Edge window. The comparison helper opened Process but initially did not open the individual workflow's View panel. The final saved, inspected screenshot explicitly shows the correct owner and blocked workflow after View was selected. Do not claim that this helper displayed the detailed live task list throughout the run.

Normal UI shutdown stopped the managed model and source app. Browser cleanup reports zero workers/resources, the source port is closed, and the isolated resource broker has zero active workloads/processes/activities/provider reservations. Its resource configuration hash is preserved. No global WSL shutdown or Omni change occurred. This is source qualification, not installed/native qualification.

## Audit follow-through and next work

Shadow C141 was read whole with its coder letter, acknowledged by exact hashes and archived. It confirms the earlier accepted coding continuation and C1078's current-source test-evidence projection. C1079 opened four previously unexposed schemas; only three were subsequently used. The unused `repository.file_hash` schema lookup is not necessary-work evidence. Earlier sealed reports remain unchanged.

C141 also confirms that deleting a released workspace copy leaves its test rows/logs occupying the shared 128-run ceiling. Next: make reviewed copy cleanup reclaim its owned history safely, retaining exact review identity, busy exclusion, the global bound and recovery after partial cleanup. Clarify fresh execution versus historical source evidence in that same boundary. No retry of this failed local lane is scheduled without a material change.

## Evidence

Packet: `artifacts/maintenance/harness-matched-helper-inspection-20261013/`.

- Frozen inputs: `criteria.json`, `oracle-proof.json`, `source-pins.json`, `fixture/`.
- Normal public setup/Run: `setup.json`, `comparison.json`, `worker-load.json`.
- Actual result checks: `qualify.py`, `qualification.json`; failed qualification remains explicit.
- Event proof: `code-export/receipt.json`: 10,557 previous events unchanged, 151 new events, 35 new blobs, all event hashes validated and no unresolved artifact references.
- UI: `operator-ui-final/matched-block-visible.png` and matching snapshot; exact command results/journals retained.
- Cleanup: `linux-cleanup.json`, browser quit result; audit: `C141-ack.json`.

The serial result is a useful boundary observation, not a concurrency pass. Broader research reliability, planning/review cost, smaller-model roles, useful learned-skill benefit, other hardware and installed/native qualification remain open.
