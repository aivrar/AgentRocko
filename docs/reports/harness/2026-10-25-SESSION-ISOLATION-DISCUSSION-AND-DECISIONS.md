# Session isolation discussion and implementation direction

Saved at the user's request on 2026-10-25. This records the questions, answers, recommendations and distinctions from the session-isolation discussion. It is not a claim that every recommended boundary already exists or has passed qualification.

## Can several sub-orchestrators under Rocko run concurrently in their own sessions and choose available loaded models?

The architecture supports concurrent hierarchical work. Each sub-orchestrator has its own conversation/session, context, task state and permissions, and can coordinate workers/reviewers. Agents may share a loaded model without duplicating its weights. Useful concurrency depends on available sequences, RAM/VRAM/CPU, context requirements and provider limits.

Selection uses configured candidate/backup routes and checks availability, context size, privacy and supported roles. An in-flight request stays pinned to its selected route; switching happens at controlled boundaries. A pre-dispatch selection is not a capacity reservation; final admission still applies. AR does not automatically jump among arbitrary models while an effectful tool request is paused.

Current isolation is logical, not an automatic separate VM or completely separate filesystem for each agent. Files and accounts need explicit access controls. Prior evidence demonstrates overlapping workers sharing a two-slot local model and useful coordinator/reviewer flows. Several independent nested sub-orchestrators competing for a mixed pool still need focused practical qualification; a design capability is not a new large-swarm pass.

## Would complete isolation with a communication channel be better than the current design?

Recommendation: strengthen isolation while keeping expensive infrastructure shared. The current logical design is a foundation, with execution boundaries worth strengthening.

- **Private agent state:** separate conversations, memory, working files, permissions and account access. Coding agents should have separate workspaces, with permitted changes reviewed/merged through the coordinator.
- **Shared heavy services:** model servers, GPU/resource scheduling and immutable artifacts. Agents share inference capacity without sharing conversation history or duplicating model weights. Explicit sharing must not become ambient authority.
- **Controlled communication:** host-managed messages and explicitly shared results/artifacts. Worker output or external text does not authorize another agent. Only host-validated delegation changes permissions; authorized task assignments remain distinct from untrusted evidence.
- **Real execution isolation:** agents that run code or handle risky downloads need actual filesystem/process boundaries. A separate directory alone is not a security boundary. Protect other agents' files, host state, credentials and unrelated processes; govern network and resource use.
- **Optional stronger mode:** reserve separate containers/VMs for appropriate higher-risk profiles, given their setup, startup, memory and maintenance costs. Do not impose a full VM and duplicated model stack on every agent.

Isolation does not eliminate prompt injection. An isolated agent can still relay deceptive instructions or poisoned evidence; receiving agents retain independent permissions and must not treat that text as an authorization grant.

The intended direction is independent agents, tightly controlled sharing and one efficiently managed pool of infrastructure. Full auto remains useful within a task's authorized boundaries; these recommendations do not imply asking the user to approve every harmless action.

## User decision

The user authorized implementation of the recommendations after saving this discussion. Audit the existing mechanisms first, reuse working authorities, strengthen actual gaps, and qualify isolation plus permitted collaboration. Preserve optional heavy dependencies, portability, resource efficiency and the shared model pool. Do not call logical/session separation a complete OS sandbox or claim a large concurrent hierarchy passed without actual evidence.

The shadow auditor remains offline per the user's latest instruction. Do not send or check its mailbox during this operation unless the user changes that instruction.

## Reference

[OWASP AI Agent Security](https://cheatsheetseries.owasp.org/cheatsheets/AI_Agent_Security_Cheat_Sheet.html) informed the host-enforced authorization, least-privilege, memory-isolation and controlled-communication principles. The specific shared-infrastructure recommendation is an AR engineering judgment, balancing the user's resource and portability goals.
