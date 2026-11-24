# Optional wait evidence tolerates malformed JSON shapes: C687

Shadow CL-18 is reproduced and fixed. Workflow wait extraction checks decoded argument objects and result/follow-up/workflow mappings before dereferencing. Production wait extraction requires a string state before finite-set membership. Invalid optional wait evidence returns None: it cannot pause a turn, claim a notification or crash this extractor. No blanket exception handler, tool re-dispatch, workflow mutation, permission, deadline, context/catalog version or valid-wait semantics changed.

Thirteen new cases include eleven helper-shape counterexamples and two real scripted model-turn integrations. Twelve fail on original source: eleven helpers and the workflow integration. The production integration already passed before, so no production-turn regression is inferred from that case. Final34 cases pass, including existing genuine-yield, changed-progress, no-notification, old-policy and interrupted/replay behavior. Ruff and unchanged-line/hash checks pass. These are source/offline checks, not attribution of any captured live failure; exact successful tool result handling is unchanged.

C686's UI result stands: actual present sao-open-1.0, missing Small labelled, Start disabled, path-free catalog facts and clean source/browser shutdown. Its packet has three PNGs, of which two relevant views were inspected; 'one useful screenshot' in its report was imprecise. Its 84-file seal remains unchanged. Loader-file presence is not complete model integrity or load/quality qualification. No build, install, activation, download, model call, GPU work or additional UI launch here.

Continue the authorized creative orchestration plan at independent review/tasklist, placement/mode and learned-skill benefit gates. CR01-CR10 remain in progress.

Evidence: artifacts/maintenance/creative-wait-shape-guards-20261007/manifest.json.
