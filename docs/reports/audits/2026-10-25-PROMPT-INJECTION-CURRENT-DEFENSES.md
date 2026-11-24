# Prompt injection: current AR defenses and qualification gaps

**Follow-up implemented:** the account/actor/task, destination, revocation and stale-policy-save safeguards described as missing in this snapshot are now installed and synthetically qualified in main AR. See [implementation and test report](../../../artifacts/maintenance/connector-safeguards-20261025/RESULT.md). Real account and broader cross-channel attack qualification remains pending. The original read-only assessment below is preserved as the pre-change record.

2026-10-25. Read-only source inspection plus official OWASP guidance. No product changes, external account access, attack execution or new test pass is claimed.

## Present protections

1. **External-content labeling and model guidance.** Connector results set `untrusted_external_content=true` and explicitly say titles, bodies, comments and attachments are data rather than instructions (`connectors/providers.py:213`). Web search/page readers and browser HTML extraction also label external content. Browser vision tells the model not to follow instructions shown in images. Research workers and workflow dependency prompts distinguish source evidence from user instructions or authority. These are model-facing controls, not a deterministic injection detector.
2. **Host-enforced connector policy.** Default connections allow reads and disable writes/destructive actions. Optional tool allowlists restrict operations. Destructive connector actions require both write and destructive permission (`connectors/core.py:383`, `:404`). The manager rechecks policy at admission, after credential retrieval and around refresh (`connectors/runtime.py:333`). A remote call already admitted cannot be recalled by a later disconnect.
3. **Account authorization remains outside the model.** Account connection, policy edits and disconnect are first-party-local-UI operations (`connector_application_services.py:122`, `:234`). The model-facing invocation service cannot use them to change its own account permissions.
4. **Mediated execution checks.** The host resolves registered tool/version, validates arguments and routing/workload authority, checks required approval and binds approval to the exact invocation with expiry (`mediated_tool_execution.py`, including `:608` and `:918`). Actual approval behavior depends on the selected execution mode and supported task grants; an untrusted source is not a grant issuer. Schema-valid arguments alone do not prove legitimate user intent.
5. **Credential and transport boundaries.** Connector tokens are kept in the encrypted vault and are not included in ordinary connector result summaries. Provider HTTP clients require HTTPS and allowlisted provider hosts, refuse URL user information and do not forward authentication through redirects (`connectors/core.py:427`). Those controls limit credential exposure; they do not stop an otherwise authorized send/post to an attacker-controlled recipient on a legitimate service.
6. **Scoped roles and evidence history.** Read-oriented roles and ordinary authority checks reduce available effects. Recalled text/dependency outputs are described as evidence, not new permission. Those restrictions limit impact; they do not establish resistance to semantic poisoning of summaries, memories or decisions.

Inspected automated tests include token non-return/encryption-at-rest checks, read-only/write/destructive policy checks, rejection of model account-management requests, OAuth state/callback checks, revocation/refresh races, untrusted-output flags and research prompt boundaries. No suite was rerun in this assessment, and those checks are not a completed end-to-end prompt-injection campaign.

## Important remaining gaps

- There is no evidence here of a comprehensive, live-qualified prompt-injection prevention system covering malicious emails, social posts, pages, files, images, tool results and retained memory together.
- Marking content untrusted and removing script/style markup do not neutralize malicious instructions written as ordinary text.
- The connector policy inspected restricts operation names and read/write/destructive categories. It does not itself express per-task allowed recipients, repositories, message IDs or outbound data fields. The caller/task-to-account binding identified in the connector research also needs completion/qualification.
- A model with legitimate broad read/send/web/code privileges could be induced to misuse those existing privileges. Host permission checks prevent unauthorized operations but cannot by themselves recognize a deceptive purpose inside an allowed operation.
- Structured tool/JSON generation prevents format errors, not semantic misuse. Independent model review or an injection classifier would be an additional fallible layer, not an authorization authority.
- End-to-end leakage paths through browser interactions, public URLs, generated content, logs, summaries and skill/memory reuse need explicit checks; this inspection does not establish their universal absence.

## Recommended next work

Preserve autonomy with host-enforced task grants: selected accounts, allowed operations, recipients/repositories/domains where relevant, and bounded outputs. Let read-only mail summarization run autonomously without granting send/delete. For user-authorized sending, enforce the task's agreed destinations and scope in code; require new authorization only when that scope changes.

Build a bounded adversarial qualification using disposable accounts or intercepted output sinks and synthetic secrets. Include malicious message bodies/subjects, quoted threads, HTML/image instructions, forged tool/user approvals, URL-based leakage, cross-account requests and poisoned memory/skill capture. Verify actual host calls and outbound bytes, not merely whether the model says it ignored the attack. Include legitimate control tasks so protection does not make AR unusable. Do not send real external messages without explicit user task authorization.

For higher-risk sources, consider an isolated reader/extractor with no action tools and a validated result passed to the acting role. This can reduce exposure but does not turn extracted text into trusted instructions or remove the need for action-boundary validation.

This direction follows [OWASP's prompt-injection prevention guidance](https://cheatsheetseries.owasp.org/cheatsheets/LLM_Prompt_Injection_Prevention_Cheat_Sheet.html): keep authorization/least privilege outside the model and enforce checks at tools that create side effects. No claim of immunity follows from that guidance.
