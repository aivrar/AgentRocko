# Next releases: lean packaging, portability and source updates

Recorded 2026-10-19 local time (2026-10-20 UTC), after C1253. This preserves the user's release questions, the answers, and the ideas to revisit while testing and updating the main project. It is a planning reference, not a claim that lean packaging or shared model storage is implemented.

## User direction

The latest release and tester were **tests of portability and distribution**. Their successful delivery is a milestone, not the desired final download size. The next releases should be made as lean as practical while keeping startup, installation, editing and updates understandable.

The user said:

> "these last releases were tests for portability and distribution. obviously we need to lean it down as much as possible. i dont want to actualy have to download anything from github but someplaces for the ffmpeg perhaps and other libraries they are better off downloading. this is all going to be a balance but i dont see any way out of downloading to get the lean release just right."

Preserve that balance: bundle what makes a reliable, useful core; obtain suitable third-party libraries from their reviewed upstream distribution when needed. GitHub hosting was an earlier assistant suggestion, **not an agreed requirement**. Avoid making users depend on downloading AR payloads from GitHub. Determine the download source per component; some upstream projects themselves distribute through GitHub, and those cases need to be made explicit rather than silently assuming a universal hosting policy.

The immediate work remains testing and updating the main project. This documentation request does not authorize starting another build, moving model disks, downloading packages, or modifying the ready test releases.

## Current delivered baseline

The authoritative completed-operation record is [C1253 RESULT](../../artifacts/maintenance/current-portable-release-20261019/RESULT.md). Its [delivery inventory](../../artifacts/maintenance/current-portable-release-20261019/delivered-packages.json) and [native UI proof](../../artifacts/maintenance/current-portable-release-20261019/tester-native-ui.json) retain the exact evidence. Do not rewrite those sealed records to describe a future design.

| Copy | Folder | Display name | WSL distro identity | Public port | State at completion |
| --- | --- | --- | --- | --- | --- |
| Main project/personal app | `E:\AgentRocko` | Agent Rocko | `linbox-Agent_Rocko` | 10190 | Existing personal installation; accounts and models preserved |
| Shareable release | `E:\AgentRocko\releases\AgentRocko-Release` | Agent Rocko | `linbox-Agent_Rocko_Release` | 10190 | Pristine master; Linux distro not imported/registered |
| Personal tester | `E:\AgentRocko\shadow_auditor\AgentRocko-Tester` | Agent Rocko - Tester | `linbox-Agent_Rocko_Tester` | 10191 | Fresh native first start qualified; own empty storage; stopped |

There are three app folders and three distinct intended Linux identities, **not three different public ports or three initialized distros**. Main and release both use 10190 and cannot run on that port simultaneously. Their display names are also the same. A future copy must have an appropriate independent profile if simultaneous operation is wanted.

The current package is approximately **39.6 GB decimal / 36.8 GiB before first-use extraction**. The existing Linux image is 30,941,542,400 bytes. Other files, approximately 8.6 GB, include bundled optional installer archives. The image also contains substantial GPU/creative dependencies. Optional *use* currently does not mean those bytes are absent from the download. No model weights or personal accounts are included.

These are full-folder releases. Start `AgentRocko.exe`; its `AgentRockoRuntime.exe` companion is used internally. Sharing only the EXEs is insufficient for this delivery. First installation adds an extracted Linux disk and storage/cache files beyond the distribution size.

## Questions and answers preserved

The wording below is normalized for readability. Distinctions between tested behavior and proposed capabilities are retained explicitly.

### 1. Do we now have three separate AR distros with three different names and ports?

**Answer:** Three separate app copies with distinct Linux identities, but only two public port values: main 10190, release 10190, tester 10191. The release's Linux distro remains uninitialized until first launch. Main and release cannot run simultaneously on their shared port. See the table above for names and paths.

### 2. Was the tester another build, or a copy with its port changed?

**Answer:** The small updated Windows EXEs were built once, and the release was assembled using the existing qualified Linux image. The tester was copied from that same release, with its display name, port and Linux identity changed. It did not need a second full application/image build.

The lengthy tester work was first-use verification, installation of its separate Linux environment, and native startup/shutdown qualification. Reusing one build does not eliminate the installation cost of another independent distro.

The shipped `Create another copy.cmd` tool copies the public inventory and establishes the independent profile without a new application build or target-host Python. It excludes accounts, models, live Linux disks, caches and other personal state. A used folder copied in Explorer is not automatically a valid independent instance.

### 3. Could the model image be moved into the tester so its models are available there?

**Answer given:** The separate `models.vhdx` can in principle be reused by the tester while the apps are fully stopped and the disk is detached. The model files would be present, but the tester might need to rediscover/register them. Accounts and saved routes are separate and do not transfer merely with model files. Copying instead of moving would preserve the main app's models.

**Qualification boundary:** No model-disk transfer was performed or tested in this Q&A. Before implementing it, check the tester's storage paths, disk identity/ownership, mount mapping and inventory reconciliation. Do not promise that dropping a VHDX into the folder automatically completes setup. Copying a large model disk also consumes substantial time and space.

### 4. Could several AR instances all point to one model image?

**Answer given:** Hypothetically yes, through a shared-storage arrangement: one service owns/mounts the model disk and several instances read shared model files while keeping independent app state.

**Current limit:** The portable setup does not support simply having each instance independently mount/write the same VHDX. Shared downloads, updates, deletion, ownership and shutdown would need coordination. Shared model-file storage also does not automatically share loaded GPU memory; using one inference service over its API is a separate way to reuse an already loaded model.

Shared model storage remains a future design option, not part of the delivered qualification.

### 5. Do you remember the extra steps that made startup slow?

**Answer:** Yes. Fresh first use read the roughly 31 GB archive repeatedly for integrity verification, WSL import, and first-use qualification registration, which hashed the archive again. The final tester's startup **plus UI checks** took 1501.535 seconds, approximately 25 minutes, on this machine and drive. That is not a measurement of import alone, nor a universal startup estimate.

First-use registration has an `already_registered` fast path for later launches. Do not imply every ordinary restart or source edit repeats the complete first-use sequence. Repeated archive reads and streaming verification/import remain optimization opportunities; they were not all fixed in C1253.

The related first-use logic is in [first_use_qualification.py](../../src/agent_rocko/first_use_qualification.py). Preserve archive identity, import completeness and independent qualification; improve redundant work without weakening those checks.

### 6. Can work on the original project's source update the releases without rebuilding?

**Answer:** Most ordinary supported Python/backend and UI edits can. Each release has its own source copy: transfer the relevant updated source to that release's editable checkout, close AR and reopen it. The stopped-app updater handles supported changes and failed-start rollback. Changes in the main checkout do not automatically propagate to other release folders.

Windows launcher/native changes require rebuilding the small Windows EXEs. Dependency, bootstrap, catalog or system changes are not arbitrary ordinary source edits; they use their applicable reviewed component/catalog/image path and can require installation or rebuilding. Do not bypass change-class or catalog guards.

When distributing a modified source tree or using the copy tool again, regenerate the public inventory through the supported publication path. A stale inventory must not be treated as a current release. See [source update and restart reference](self-update-and-restart.md), including C1243's operator workflow.

### 7. What would a lean version look like? Could the EXE deploy files and download dependencies?

**Answer given as a proposal:** A small starting package could contain the launcher, internal restart/runtime helper and essential configuration. First launch could deploy editable source and acquire a minimal Linux environment. Inference engines, creative libraries and model weights would be optional on-demand installations. Installed content is reused on later starts.

The initial suggestion included GitHub Releases or another download host. The user's later direction above supersedes any assumption of mandatory GitHub hosting: select a practical per-component bundle/download balance, with direct upstream downloads such as FFmpeg where appropriate.

Making fewer initial files is compatible with extracting helpers and source on first use. The installed app will naturally have more directories. Tidiness is not the same as disk-size reduction.

Crucially, putting the existing 31 GB image behind a download link only moves its cost from distribution to first launch. A genuinely lean release needs a smaller base image and optional dependency payloads, not only a smaller visible EXE.

## Design principles for the next release operation

1. **Lean useful core.** Identify the minimum environment required to launch the app, report resources, connect an available AI source, chat and install optional capabilities. Decide its actual dependency inventory before setting a size target. No unmeasured promise of a tiny EXE or fast installation.
2. **Choose bundling versus downloading per component.** Consider source availability, size, platform compatibility, license/redistribution, reliability, repeated installation cost and update frequency. FFmpeg and other suitable libraries may be better fetched from their supported upstream distribution. Do not assume every library must be bundled or every library must be downloaded.
3. **Optional means absent until needed where feasible.** Avoid carrying huge unused creative/GPU runtimes and installer archives in the default core merely because their use is optional. Preserve an offline/full-bundle option if useful; it is a different delivery profile.
4. **Convenient first run.** The app handles approved downloads and setup with clear progress, expected size/disk needs, errors, interruption/resume and retries. Users should not have to assemble a working installation manually. Missing optional components should not block unrelated working features.
5. **Current, compatible installation inputs.** At explicit installation/update, resolve the latest compatible supported upstream version, record/freeze its exact identity and verify it. Do not silently replace an established working runtime on every launch or describe an untested upstream build as qualified.
6. **Portable bulk storage.** Models, optional environments, download caches and working disks stay under the app's portable root or an explicitly chosen location, not a hard-coded C: destination. Keep Linux model access inside the intended Linux storage layout; do not accidentally reintroduce a Windows-mounted large-weight loading bottleneck.
7. **Preserve editable source and reproducibility.** Deploy source and the build/packaging instructions needed to understand and reproduce a release. Ordinary supported edits should keep the edit/close/reopen workflow. Optional build tools can be acquired when a build is actually requested rather than all being runtime requirements.
8. **Build once, make independent copies.** Reuse common qualified EXEs and image payloads. Give each independent copy its own profile, user state and storage ownership. Surface and refuse port conflicts; do not adopt another copy's running service. Preserve the existing copy helper rather than rebuilding for a name/port change.
9. **Keep downloads and retained data bounded.** Support safe cleanup of obsolete optional archives, superseded runtimes and backups with explicit ownership/in-use checks. Preserve models, user work and necessary recovery data. A lean first download must not grow into unexplained permanent cache duplication.
10. **Keep private data out of releases.** Accounts, tokens, conversations, models and personal state remain excluded from public inventories. A tester with reused private data is not the pristine shareable master.

## Open work to consider when release work resumes

These are follow-up candidates, not work started by this document.

| Area | What remains to decide or check |
| --- | --- |
| Minimal image | Measure the present image and installer archives by component; choose the smallest useful base and preserve component independence. |
| Packaging shape | Choose one visible launcher with extracted helpers versus the current visible companion; decide which files are initially bundled and which deploy on first use. |
| Download sources | Decide verified sources per library and where AR-owned payloads would live without requiring GitHub downloads. Account for upstreams whose own official distribution is GitHub. |
| First-use speed | Measure verification, import, registration and source update separately; eliminate unnecessary repeated reads while keeping completeness and recovery checks. Consider safe streaming/resume only where supported. |
| Copy identity | Address the current main/release 10190 collision for concurrent use; avoid confusing identical display names. Verify real simultaneous copy behavior when needed. |
| Model transfer | Qualify reuse of an existing detached model VHD and inventory discovery without moving/deleting main data. |
| Shared models | Decide whether sharing is worth supporting. If so, design single-owner mounting and coordinated mutations before allowing several instances to use one image. |
| Updating test copies | Keep source promotion/restart simple; maintain accurate inventories and distinguish source-only from native/dependency changes. |
| Resource and storage lifecycle | Show installed/downloaded/temporary space clearly; clean only owned obsolete content, with in-use and recovery checks. |
| Release acceptance | Verify a fresh standard-user native launch, interrupted acquisition/install recovery, offline behavior after setup, ordinary source update/restart, independent copy identity and clean shutdown. Reuse existing valid evidence and run only necessary checks for changed boundaries. |

## How to pick this back up

Continue testing and improving the main project now. At the next release operation, read this document, C1253's completed result and the source-update reference first. Reconcile them with any later source/component work before designing the lean bundle. Do not rerun C1253's historical controller scripts or rewrite its sealed evidence.

No release was rebuilt, no app was launched, and no models or libraries were moved/downloaded to create this planning record.
