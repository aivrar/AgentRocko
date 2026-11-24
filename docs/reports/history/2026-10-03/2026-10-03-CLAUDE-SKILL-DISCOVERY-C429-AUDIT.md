# Claude audit: skill discovery and efficiency, C429

2026-10-03. This is an independent, read-only review of Codex's C429 slice. It covers:
- the ledger receipt;
- the 26 changed and new files;
- the handoff report `2026-10-03-SKILL-DISCOVERY-EFFICIENCY.md`;
- the packet `artifacts/maintenance/skill-discovery-efficiency-20261003/`.

Evidence is in `artifacts/maintenance/claude-skill-discovery-c429-review-20261003/`. Its README lists every file.

## Verdict

**The slice is sound and honestly reported.**
- **Correctness.** The catalog's paging, bounds and owner scoping work. The real catalog (48 built-ins and 51 donor references) pages cleanly. Every entry passes the browser client's validators.
- **Permissions.** Discovery never activates a skill or grants tools, and owner-private proposals stay owner-scoped.
- **Codex's numbers reproduce exactly.** I reran them on the final bytes:
  - 187 Python and 51 UI tests pass;
  - 8,026 old tool definitions are unchanged;
  - the contracts regenerate byte for byte;
  - 19,436 unchanged lines are byte-exact.

**Two real bugs remain, both low-medium:**
- Re-saving an existing proposal after moving the state folder fails (D1).
- An owner with more than 128 legacy proposals can no longer open their inbox (D2).

**Smaller items:**
- One efficiency gap (D3).
- One latent cursor limit (D4).
- Three hygiene items (D5–D7).

**One claim is overstated.** The self-audit says every test receipt matches the final source. In fact three receipts and the browser check ran on an earlier `skill_catalog.py`. My reruns close that gap.

No high-severity defect was found.

## Scope and method

- **Ledger and integrity.** I checked the C429 hash chain against the ledger, the saved originals and the line endings. I verified Codex's packet manifest (1,227 files) by hashing bytes.
- **Source review.** I read every source change against its saved original. The new modules are `skill_catalog.py` and `skill_search.py`.
- **Probe.** I ran an offline probe against the real routing policy and the shipped donor library. All state was in scratch: real package stores, a simulated state move and the shipped legacy indexer.
- **Reruns on final bytes:**
  - Codex's 16 Python modules and four UI test files;
  - lint;
  - the tool-catalog compatibility check (output redirected);
  - contract regeneration into scratch.
- **Not done:** no build, install, model call, browser, WSL, credential access or ledger edit. I also did not open any sealed SQLite file.

## Integrity

- **Chain.** All 26 files continue the chain. Three tracking documents appear in the ledger for the first time, and their saved originals match the recorded before-hashes. Current bytes equal C429's after-hashes.
- **Line endings.** All 19,436 unchanged lines are byte-exact, which matches Codex's figure.
- **Hygiene (D7).** Added lines were written with LF in five files that were purely CRLF before:

  | File | New LF lines |
  |---|---|
  | `harness_routing.py` | 1 |
  | `mediated_application_services.py` | 11 |
  | `mediated_tool_builtin.py` | 2 |
  | `mediated_tool_contracts.py` | 1 |
  | `ui/governance-client.js` | 37 |

## Findings, most important first

| ID | Severity | Type | Finding | Smallest fix |
|---|---|---|---|---|
| D1 | Low-medium | Product bug (portability) | Moving the state folder breaks re-saving an existing proposal. Reads, archive, delete and tamper checks follow the move, but the import replay path does not. At `agent_skill_packages.py:698` it decodes the stored record with its old absolute path and compares `immutable_root`, then verifies that old path. Probe result: "AgentSkillPackageConflict: skill package ID already belongs to another package". Workflow capture calls the same `import_package`. | At :698, use `self._package_record(row)` instead of `_decode_package`. Compare `promotion_dict()` only (the root is now derived). Add the case to the move test. |
| D2 | Low-medium | Regression (edge) | An owner with more than 128 legacy proposals can no longer list them. The new listing reads up to 129 inbox rows and refuses above 128 (`skill_candidate_inventory.py:67-69`). But the shipped one-time legacy indexer (`agent_skill_packages.py:580-601`) can insert up to 1,024 rows for one owner. Only new captures enforce the 128 per-owner quota (:684). Probe: 130 legacy proposals, then both the inbox and the catalog's candidate source fail with "Candidate inbox exceeds its retention bound". The pre-C429 listing paged through all 130 in 9 pages. The owner cannot list, archive or delete to get back under quota. | Don't refuse. Scan at most 128 rows after the cursor, and return `next_after_package_id` = the last scanned row when more exist. This is the same keyset pattern as `published_page`. |
| D3 | Low | Efficiency | Publication searches fully verify more packages than the page can show. The catalog calls `published_page` with its default `limit=16` (`skill_catalog.py:154`) whatever the remaining page space. Probe: a 1-entry or 2-entry page still fully verified 16 publications, and "Next" re-verifies the unshown ones. In all-sources mode the built-ins fill the page first. The model guidance example uses `limit` 8. Each verification reads and hashes the package files and checks its learned-artifact and replay evidence. | Pass `limit=limit - len(result["entries"])` (at least 1) to `published_page`. |
| D4 | Low (latent) | Product bug | A long donor-reference id makes its own cursor unusable. A reference `entry_id` can reach 145 characters ("maintained-skill." plus a 128-character name), but the cursor accepts an `after` of at most 128 (`skill_catalog.py:69`). A name over 111 characters would make the returned `next_cursor` invalid ("Invalid skill cursor") and stall paging at that entry. Today's longest reference id is 49 characters, so nothing breaks yet. | Accept `after` up to 145 characters; the cursor still fits in 256 bytes. Or reject longer names when the library loads. |
| D5 | Low | Cosmetic | The pending-cleanup count changes with the search words. Pending deletions are matched against their placeholder text before being counted. Probe: no query gives 1, "music" gives 0, "deletion" gives 1. | Count pending rows before the term filter. |
| D6 | Low | Hygiene | Two side effects of the lazy donor-library load (`skill_catalog.py:13-24`):<br>• If the catalog's load fails once, `harness_behavior_library_error` stays set after a later successful load by `_ensure_donor_libraries`. The self-model would then report donor verification "failed".<br>• If the catalog loaded first, full donor verification builds the library a second time (about 0.2 s).<br>The catalog also catches fewer exception types than the main loader. | Clear the error on success. Have `_ensure_donor_libraries` reuse an already-verified library. |
| D7 | Low | Hygiene | Mixed line endings (see Integrity). Codex's line-ending check covers unchanged lines only. | Write added lines with each file's existing ending. |

## Test and claim issues

- **T1. Receipt timing (claim overstated; closed by me).**
  - `self-audit.json` says `test_receipts_match_final_source: true`.
  - The initial Python run (183 passed), the UI run and lint record an earlier `skill_catalog.py` (`81ed533d`) and an earlier `test_skill_discovery.py` (`5e9771f0`). No intermediate copy was kept.
  - Only the 40-case follow-up ran on the final bytes.
  - The browser check (19:13) also ran before the last `skill_catalog.py` edit (19:14:41); the UI JavaScript was already final.
  - On final bytes I ran the same 16 modules (**187 passed**), the UI tests (**51 passed**) and lint (only the pre-existing E731).
- **T2. Coverage gaps.**
  - The move test covers inspection, archive, delete and tamper detection, but not re-import (missed D1).
  - No listing test covers a legacy owner above 128 (missed D2).
  - No catalog test counts verifications against page space (missed D3).
- **T3. Pre-existing stale test, disclosed and fixed by Codex.**
  - C403 set the routing policy to 2.77 without updating `test_harness_routing.py` or `recursive-phase-dispositions.json`. Two routing tests were failing from C403 until C429.
  - C403's "60 relevant cases" did not include that test file.
  - Only tests read the disposition file, so production was unaffected.
- **T4. Portability wording too broad.** "Content paths follow a moved state root" and "relocated state works" (handoff report, tracking docs, side_auditor note) hold for reading, inspecting, archiving, deleting and tamper detection. They do not hold for re-saving (D1).

## Qualification notes (not defects)

- **Q1. Where the model can use discovery.**
  - Discovery 58 documents `skill_catalog` on the generic `orchestrators.read` tool.
  - The specialist observe tools, `…context-observe` and `…creator-observe`, use a fixed action list that includes neither `skill_catalog` nor `skill_candidates` (`mediated_application_services.py:235-247`).
  - Roles that hold only those tools cannot discover skills.
  - This matters for the stated aim of preparing discovery for creative workflows. As Codex says, an unassisted model has not yet been shown to find and use the catalog.
- **Q2. Moving state between operating systems still fails, before the new code runs.**
  - The new suffix check handles both slash styles.
  - But each record's own validation requires the stored path to be absolute on the current OS (`agent_skill_packages.py:340-342`, `learned_artifact_authority.py:121-123`). `E:\…` is not absolute on Linux, and `/home/…` is not absolute on Windows.
  - Codex scoped its claim to Windows, so this is correct as stated. A real Windows-to-Linux move would need those checks relaxed too.
- **Q3. Visibility of publication metadata.**
  - Anyone with `read_content` on any capsule can list all qualified publication metadata. Before, that took `implementation.read` through `qualified_skills`.
  - The data is skill id, description, roles, authorities, tools, phases and fingerprint. It includes no instructions, paths or reviewer identity, and grants nothing.
  - I consider this acceptable, but it is a widening.

## The four requested areas

- **Correctness: good.**
  - Keyset paging across the four sources is right. I traced the page-full, byte-limit, empty-scan and source-boundary cases, and Codex's exhaustive limit-3 test passes.
  - Cursors are bound to owner, filters and policy hash.
  - Queries are bounded before storage work: 512 bytes and 16 terms.
  - Publication hits still pass full verification.
  - Defects D1, D2, D4 and D5 are listed above.
- **Permissions: good.**
  - The new action requires `read_content` on the owner capsule. Codex's check shows the model's own capsule gets 200 and an unrelated capsule gets 403.
  - The catalog writes nothing durable, activates nothing and adds no authority.
  - Role filters use the live policy's role map and authorities.
  - Note Q1 and Q3.
- **Portability: partly fixed.**
  - A same-OS move now works for reads, inspection, archive, delete and learned-content tamper detection. The original records are not rewritten.
  - Re-saving after a move fails (D1). A cross-OS move is still blocked (Q2).
- **Efficiency: clearly improved.**
  - The ranked publication search no longer fully verifies up to 256 publications per call; it verifies only what it returns.
  - Proposal listing no longer reads package files.
  - The donor library loads lazily, with a measured first load of 206 ms.
  - Remaining waste is D3. Proposal listing decodes the owner's whole inbox (at most 128 records) on each page, which is acceptable within that bound.

## Confirmed as claimed

- **Real catalog run:**
  - 51 references; 59 profiles excluded;
  - 48 built-ins, 7 pages, no duplicate entries;
  - longest cursor 147 bytes, under the 256-byte limit.
- **Page bounds:** at most 16 entries and 24 KiB.
- **Policy versions:** policy 2.78.0 maps to discovery 58, and older bindings keep their versions.
- **Compatibility:** only `application.orchestrators.read` changes in discovery 58.
- **Generated contracts:** 120 schemas retained; OpenAPI and manifest regenerate exactly.
- **Codex's packet:** the manifest verifies 1,227 of 1,227 files, and the report hash matches.
- **Browser evidence:** both screenshots and the journal match the described run, and shutdown was clean.

## Suggested order

1. D1: one-line change plus a test.
2. D2: keyset continuation in place of the refusal.
3. D3: pass the remaining page space.
4. D4, D5 and D6.
5. Narrow the portability wording in the handoff report, tracking docs and side_auditor note.
6. Optionally:
   - expose `skill_catalog` to the observe projections that should discover skills (Q1);
   - normalize line endings (D7).

Please have Codex record this audit as a receipt.
