# Report: everything since the fresh start (2026-11-23 to 2026-11-28)

Written 2026-11-28 by the orchestrator (Fable). It covers the work from the day my notes directory was started (2026-11-23) up to main `c06ae49`: 147 local commits (23, 63, 12, 21, 24 and 4 per day). Nothing was pushed; there is no remote.

This file is a guide, not the record. The record is:

- [bugs.md](bugs.md): every bug found, with file and line, what was fixed, what is still open. Item ids used below (B1, F16, SH13, FC1 ...) are headings or bullets there.
- [foundation-worklist.md](foundation-worklist.md): the day-by-day work list of 11-23 to 11-25.
- [AR-CODEBASE-ROADMAP.md](AR-CODEBASE-ROADMAP.md), [AR-FILE-INDEX.md](AR-FILE-INDEX.md) and the 19 chapters in [codebase-map/](codebase-map/): the map of the code made on the first day.
- `git log` on `main` (tag `baseline-2026-11-23` is the starting point).
- Evidence, briefs, worker reports and reviews per piece: `E:\AgentRocko\.team\out\<piece>\` (linked below as `../../.team/out/<piece>/`).

How sure each statement is: "seen live" means I saw it in the running app through Playwright or in AR's own records. "In source" means merged and tested, not seen in a running AR. Where I never checked, it says so.

## Contents

1. [Where AR stands now](#1-where-ar-stands-now)
2. [How the work was done](#2-how-the-work-was-done) and [how I use Playwright](#2a-how-i-use-playwright-on-the-real-window)
3. [What was done, day by day](#3-what-was-done-day-by-day)
4. [Issues found and fixed](#4-issues-found-and-fixed)
5. [Issues still open](#5-issues-still-open)
6. [My own mistakes](#6-my-own-mistakes)
7. [The owner's decisions in force](#7-the-owners-decisions-in-force) and [the rules on scope and testing](#7a-the-owners-rules-on-scope-and-on-testing)
8. [Where to find things](#8-where-to-find-things)

---

## 1. Where AR stands now

- **Running**: main `8f14b9c` (plus notes commit `c06ae49`), a fresh copy first started 2026-11-27 18:12 UTC (its birth record). Guardian `27fb2ef3...` installed 11-27. Image `build-e7f10b71...` of 11-25.
- **Chat**: Rocko runs on the owner's Claude sign-in, Opus 5.5 at High reasoning, in Claude's own session with its own tools plus AR's tools. First reply after a start about 37 s, later ones about 30 s (seen live 11-28).
- **Start**: 44 to 81 s to "page answers" over the last twelve starts; no Windows prompt (approve once).
- **Not done**: Codex and Grok were never run live with a sign-in. No local engine can be installed (LE1). The shared folder is not lean yet (11 GB, 9 GB of it optional installers; FS2). The image has not been rebuilt since 11-25, so image-bound changes wait (rule: I tell the owner first and wait).
- **Old data**: set aside, not deleted, in `E:\AgentRocko-setaside-20261125`.

## 2. How the work was done

- **Roles** (owner, 11-24): I orchestrate and review; I do not write the code. Astra (Codex gpt-6.2-astra) takes the hardest pieces, Sol (gpt-6.2-sol) regular coding and second review, Grok easy jobs. Before 11-24 night the workers were Claude Opus and Sonnet subagents with a Codex reviewer.
- **One piece**: a brief in `.team/out/<piece>/prompt.md`, a worker in its own git working copy under `.team/wt/<piece>`, one review round by the other model, one Linux test run in the `ar-dev-tests` distro, my read of the diff, a squash merge by me, then a live check in the running app through Playwright where the change can be seen.
- **Going live**: changes under `src/`, `contracts/`, `engines/` are installed by the guardian at the next AR start. Changes under `packaging/` or to sealed catalog entries need an image rebuild. Guardian changes need a guardian build, qualification and install with AR closed.
- **Scope rule** (owner, 11-24): no widening; a bug outside the piece goes into [bugs.md](bugs.md) and nowhere else.
- Common worker rules: `../../.team/out/COMMON-RULES.md`. Roster: `../../.team/out/roster/`.

## 2a. How I use Playwright on the real window

The owner's rule of 11-23: testing, UI checks and element inspection go through Playwright on the real inputs, and I may start and stop AR myself for it. "It works" is claimed only after such a check; unit tests are the workers' tool.

**What it attaches to.** Not a separate browser. AR's own window is a WebView2 page. Started with `tests/browser/launch_native_ui_profile.ps1 -Profile default`, the window opens a debug port (9229). Playwright (Node, installed globally, version 1.58.2 on 11-23) connects with `chromium.connectOverCDP('http://127.0.0.1:9229')` and picks the page whose address holds `127.0.0.1:10190`. So every click and keystroke lands in the same window the owner sees, with the owner's session; nothing is downloaded and no second sign-in exists.

**Start and stop.**
- Start: I write the launch time to a file, run the launch script, then `../../.team/out/first-real-start/watch.py <t0>` polls until the page answers and prints the seconds. I then look for a guardian error file (`guardian-state/last-error*`).
- Stop: `../../.team/out/ui-check/shutdown.mjs confirm` clicks the header's **Shut down** button, reads the confirmation dialog's text and buttons, and clicks **Shut down** in it, the way a person does. Without `confirm` it cancels. `stopwatch.py` times the close.
- I never answer a Windows prompt. With approve once on, a start shows none.

**The one-step driver.** `../../.team/out/cli-setup/step.mjs <name> "<js using page>" [waitMs]` is what I use for almost everything since 11-27:
1. Attaches, and from that moment collects console errors, page errors and every response with status 400 or above.
2. Runs the one step I give it (a click, typing, a selection, a navigation), with an 8 s limit per action. A failure prints `STEP ERROR` and the script still reports the page.
3. Waits (2.5 s by default), then prints: the address, the text of any open dialog or else of the main area, and the list of visible controls with their kind, label and `[disabled]` mark.
4. Saves a screenshot `<name>.png` beside it and prints the collected errors.

So after every step I read what a person would see and which buttons exist, before choosing the next step. I do not script a whole flow blind.

**Rules I follow when driving.**
- **Real inputs only**: `click`, `pressSequentially` (key by key, so the page's own handlers run), `selectOption`. I do not set values through scripts or call AR's API to fake a page action.
- **Find elements as a person does**: by role and visible name (`getByRole('button', { name: 'Send', exact: true })`), scoped to `main`, `header` or the open dialog. A control that cannot be found by its label is itself a finding (SN4: storage ticks had no label).
- **Verify before a click that changes something**: read the ticks or the dialog text first. This rule comes from my 11-23 slip where a selector matched nothing and the default ticks were applied.
- **Click everything** in a flow under test (owner, 11-27), including the wrong paths: cancel, a declined card, a refused removal.
- **Leave the window where it was** (Chat) and undo test values (a changed setting is set back).
- **Credentials are the owner's**: for the Claude sign-in I opened the form and read its states; the owner typed the code. I do not read or type any secret.

**Sending a chat message and judging the reply.**
- Type into `main textarea:visible`, click **Send**, then poll until the **Stop response** button is gone; that is the end of the turn.
- Read `main`'s text from my own message onward: the reply, the model line ("Agent Rocko · Claude · Opus 5.5 · Reasoning: High"), the footer ("36.2 s · 1 tool"), any fallback line, any approval bar.
- Time it from the click. While it runs I can sample the running line ("Responding", "Starting Claude's tools...").
- Since 11-28: two messages after a restart before judging (the first is a cold start).

**Checking the UI itself.**
- **Page sweep**: visit each of the 11 menu pages, wait, and record console errors and failed requests; the result I report is "N pages, 0 console errors, 0 failed calls". Scripts and pictures of the first sweeps: `../../.team/out/ui-check/` (`look.mjs`, `inspect-nav.mjs`, `settings.mjs`, `inputs.mjs`, `tour-*.png`, `set-*.png`).
- **Element inspection**: `page.evaluate` reads what is rendered: is a heading really an `h2`, is a tick inside a `label`, is a button disabled, is text clipped, what a `select` offers. Example: 14 of 14 headings rendered after `757755c`; the model disk tick not pre-ticked after `c192c08`.
- **Wording**: I read notices, dialogs and cards as text and judge them as a new user would (the unclear SDK notice, the raw-JSON approval card LP1, the clipped start message AO2 came from the owner's screenshot, not from me).
- **Network view**: when a page shows an error I capture the calls behind it (L1: the server answered 200 with 24 items while the page said "unavailable"; `../../.team/out/ui-check/media-calls.json`).
- **Screenshots**: every step saves one; I open the picture when the text is not enough (layout, a hidden window, a spinner).

**Playwright plus AR's own records.** The page shows what a person sees; the cause is in AR's records. After a live step I read, read-only, inside the Linux side: the guardian's `operations.jsonl` (start steps, approve once, shrink), the operation logs (`hints.py`, `timeline.py`, `why.py`, `coldrow.py` in `../../.team/out/still-not-right/`) and the fallback row. A claim "seen live" in this report means both agreed.

**What Playwright cannot see.** Windows prompts and the guardian's own windows (the start window, the shrink status window, error boxes) are not web pages: for those I rely on the guardian's log rows and on the owner's eyes (SH7, SH16, AO2). Sign-in pages of providers open in the owner's browser. Anything on a PC without WSL or WebView2 was never run.

**Limits of what I checked this way.** Chat was driven on the Claude account path only. Codex, Grok and hosted endpoints were not driven live. Most of the 11-26 session-stream pieces have no live check.

## 3. What was done, day by day

### 2026-11-23: map, baseline, first foundation fixes (23 commits)

- **Mapped the code**: roadmap, file index and 19 chapters ([codebase-map/](codebase-map/)), by read-only workers. Bugs found on the way: B1 to B14, O1 to O16 ([bugs.md](bugs.md) "From the codebase mapping").
- **Git baseline**: commit `6674440`, tag `baseline-2026-11-23`, 6,570 files. Plan and undo steps: `../../.team/out/git-baseline/PLAN.md`.
- **Settings off the models disk** (B4): three stores moved to `<state_root>/settings/`, seen live. `../../.team/out/settings-move/`.
- **Media Library blank page** (L1), **a bad saved render stopping the start** (B3), **a refused permission ending the turn** (B2): fixed.
- **Stale code removed** (`4b373b2`): the `legacy_api` layer, 41 modules and 52 test files. Its edit to `pyproject.toml` made the guardian refuse the start (F14); restored, and the rule narrowed in the guardian. Trace: `../../.team/out/stale-code/STALE-CODE.md`.
- **Limits**: settings revision ceiling, one rate-limit clock, single copies (`20c5592`). Audit: `../../.team/out/limits/LIMITS-AUDIT.md`.
- **Portability**: distro name and port taken from the installation (`981d52d`). Audit: `../../.team/out/portability/PORTABILITY-AUDIT.md`.
- **Storage**: preview finishes (F6), free-space check before large downloads (O5), then the cleanup engine, the Storage panel, Rocko's cleanup tools and the automatic keeper (`637d294`, `7b7b8f4`, `46b14b0`). One real cleanup from the page and one by Rocko through the approval card, seen live. Map and design: `../../.team/out/storage/STORAGE-MAP.md`, `STORAGE-DESIGN.md`.
- **Guardian, first build installed** (`9a15bb7`): reproducible build, ownership checks, installed stop script. Design: `../../.team/out/guardian/GUARDIAN-DESIGN.md`.
- **Tests**: CI on Python 3.11, Windows skip hook (82 collection errors to 0), a Linux test venv in the distro. Test map: `../../.team/out/safety-net/TEST-MAP.md`.

### 2026-11-24: guardian safety, limits, permission levels, parity, shrink (63 commits)

- **A start with unloadable source hung silently** (F16) and **the guardian could never see a dead server** (F17): the updater compiles changed files first; the guardian rolls back by itself and restarts a dead server. Both proven live by a forced failure and a `kill -KILL`. `../../.team/out/updater-compile/`, `../../.team/out/guardian-lost/JUDGE-TABLE.md`.
- **Limits that adapt**: backup model floor, workflows at once follow the machine, call watch limits learned per route, settings apply without a restart where they can (`10968d3`, `23c8c7a`, `85b48ba`). Field table: `../../.team/out/limits-live-settings/FIELDS.md`.
- **Start robustness**: render Recover needs proof the encode finished (F11), kept render files cleanable (F10), one damaged job record no longer stops the start (F8 in part), chat backup chain (B1 in part). `../../.team/out/render-recover/`, `render-leftovers/`, `bad-row/`, `backup-chain/DESIGN.md`.
- **The owner's answers** on levels, shrink, cleaning and parity (recorded in the work list, line of 11-24 afternoon).
- **Storage keep** 30 days by default (`f0fa904`); **permission levels**: four named levels per orchestrator, set from the page and by AR (`9da00c8`); **parity 1 and 2**: sub-orchestrators get Rocko's tools, page actions opened to agents through approval, stop switches changeable by agents (`803921d`, `ca3d43b`). Parity map: `../../.team/out/parity/PARITY-MAP.md`.
- **Disk shrink**: the guardian gives space back to Windows, first automatically, then on request only (owner's decision after the first sitting). The main disk's first shrink gave back 21.8 GB, seen live. Approve once made to survive a guardian update (AO1). Four guardian builds installed this day. `../../.team/out/guardian-shrink/`, `guardian-shrink-2/`, `shrink-app/`.
- **One-time clean** of test and build data (14.8 GB), with the owner present. `../../.team/out/clean/`.
- **Model removal** from the Model Library and by agents (`2472da9`), seen live on two models. `../../.team/out/model-remove/`.
- **Team change**: Astra, Sol, Grok replace the Claude workers (`.team/coder.sh`).

### 2026-11-25: image build, the fresh start, no pinned versions (12 commits)

- **Image built and qualified** (`build/portable/AgentRocko-0.1.0-20261125-...`), six findings about the refresh path (IR1 to IR6), and the image switch read end to end (IS1 to IS5: why it took 4 hours). `../../.team/out/image-refresh/plan.md`, `deep.md`.
- **Fresh start**: the owner chose a clean first-time installation. Old state set aside in `E:\AgentRocko-setaside-20261125`. A new installation could not start at all (roots order); fixed (`b204797`). One Windows approval now creates the model disk and sets up approve once (`604feb5`). `../../.team/out/fresh-start/plan.md`, `lean.md`.
- **A fresh AR installs nothing until the person chooses** (`3c58d3f`); start-up checks upstream only for installed engines (`960d1bf`).
- **Agents**: Codex through its SDK; none of the three pinned to a version; nothing installed at start (`c9800a9`). `../../.team/out/codex-sdk/`.
- **Image switch as the normal path**: source baseline follows the new image, a refusal no longer stops AR (`0f1ec11`). `../../.team/out/switch-seamless/`.
- New rule from the owner this day: never start a rebuild without telling first and waiting.

### 2026-11-26: the session stream (21 commits)

Audit by Astra and me of everything between a message and the model: `../../.team/out/session-audit/astra-audit.md`. Eight pieces merged, all in source:

- An endpoint that refuses streaming gets a plain request; learned limits kept per endpoint path (`4679cf4`, `refusals/`).
- Message count as a second budget, AR's own limit 1,024 messages (`52bfebe`, `history-count/`).
- Own-tools chat keeps Claude's whole reply (`8d5918a`, `own-tools-reply/`).
- Reply size follows the endpoint's output limit; a cut reply is kept, not failed (`d8152e7`, `reply-fit/`).
- Token counts calibrate from the provider's own numbers (`14a8806`, `token-calibration/`).
- Chat history follows the model's window, as a setting (`4500ec7`, `history-window/`).
- A tool that ran is not reported failed because its result is large (`3606962`, `tool-overflow/`).
- Earlier tool work stays visible as short references (`24f6c6c`, `tool-refs/`).
- Then the **archived history audit** (`../../.team/out/history-audit/astra-audit.md`): paged recall, whole kept replies, worker outputs found, self-healing index (`beb0779`, `history-pages/`, `history-exec/`).
- One broad Linux run (5,365 tests): 52 tests behind the new behaviour, fixed (`3b7fad0`); 167 fail on the code from before the session too (SA10).

### 2026-11-27: self-knowledge, start-up guard, the real first start, account agents (24 commits)

- **AR finds its way around its own code**: self-refreshing source index, own code first, a map, read a function by name (`bbfe0cc`). Audit and timings: `../../.team/out/self-audit/astra-audit.md`, `self-index/`, `self-gap/`.
- **First start traced in the code** (FS1 to FS5): `../../.team/out/first-start/trace.md`.
- **Build-on-demand dropped** on the owner's word ("no engine is at all to be built automatically"); the diff is kept at `../../.team/out/build-on-demand/work.patch` (LE1).
- **Guardian start-up guard** (`f212543`, `18fe6dd`, `474cbbe`): says at once when WSL or WebView2 is missing; no start, stop or restart step waits without end. Installed 11-27. `../../.team/out/start-guard/`.
- **Birth record and one-click starters** (`504aee6`): Rocko knows its first start and first conversation. `../../.team/out/birth-starters/`.
- **Copy reset to never-started, then the first real start**, measured step by step: 186.7 s, clean. Second start 54 s. Evidence: `../../.team/out/first-real-start/`, `fresh-reset/`.
- **Antigravity**: Google forbids account sign-in from apps like AR; the owner stopped my API-key substitute. Nothing merged.
- **Codex, Claude and Grok each run with their own tools in AR's sandbox plus AR's tools**, in chat and jobs (`60588d5`). `../../.team/out/agents-both-tools/`.
- **First account set up as a new user** (Claude, the owner did the sign-in): sign-in form fixed (`3c9b9fa`), notices in plain words (`a630616`), a chosen model applies without a restart and is really the one used (`70ca36c`), model line in the chat, headings render (`757755c`), every model the account software lists joins the pool (`06ccab4`). `../../.team/out/cli-setup/`, `cli-setup-smooth/`, `apply-without-restart/`, `notice-plain/`, `form-shows-saved/`, `self-knowledge/`.
- **First conversation**: happy birthday, questions about the system and itself. Findings fixed in `06ccab4` (wrong system name, Sonnet miscounted, own call not counted).

### 2026-11-28: the fallback hunt (4 commits)

- After `06ccab4` the first reply after each start fell back from Claude's own session to AR's slow step loop. Four merges on wrong theories (`00bd167`, `4ee91f9`, `8446e42`, `5e71179`), each fixing a real fault found on the way and adding evidence to the fallback record.
- The owner asked whether AR's own logs gave no hint. They did: Claude's first sign of life took 14.7, then 7.0, then 3.5 s. A second message without a restart ran natively. It was a cold start crossing a fixed 20 s limit.
- Fixed in `8f14b9c`: the 20 s wait starts when Claude's runtime starts; a 90 s cap for AR's own helper before that; an idle warm-up after start; settings `cli_tool_discovery_seconds` and `cli_prewarm`. Seen live: first reply after a start 37 s, 1 tool, no fallback. Evidence: `../../.team/out/still-not-right/` (briefs `prompt.md` to `prompt-6.md`, `hints.py`, `coldrow.py`, live rows), `fallback-2/` to `fallback-5/`.

## 4. Issues found and fixed

Ids point into [bugs.md](bugs.md). "Live" = seen in the running app.

| Area | Issue | Fix | State |
|---|---|---|---|
| Start | A new installation could not start (model disk roots order), FS1 of 11-25 | `b204797` | live |
| Start | Unloadable source hung the start for ten minutes, F16 | `042046e`, guardian | live (forced failure) |
| Start | Guardian never saw a dead server, F17 | `a743946`, guardian | live (`kill -KILL`) |
| Start | Any edit to `pyproject.toml` refused the start, F14 | `9a15bb7`, guardian | live |
| Start | A Windows prompt at every start, F15 | approve once on; one approval sets it up (`604feb5`) | live |
| Start | Approve once broke at every guardian update, AO1 | `a1c7c72` | live |
| Start | Missing WSL or WebView2 not explained; waits without end, FS1/FS2 of 11-27 | `f212543` | installed; not run on a PC without them |
| Start | One bad saved record stopped the whole server, B3, F8 (part) | `a9cd68a` and earlier | in source; no bad record here |
| Start | First-page notice about a kept file, RS1 | `5c89637` | live |
| Settings | Settings lost from the backup (on the models disk), B4 | settings move | live |
| Settings | Settings needed a restart | `85b48ba` | live (network wait) |
| Settings | A chosen chat model needed a restart | `70ca36c` | live |
| Storage | Preview never finished, F6 | `867ffb0` | live |
| Storage | No cleanup, no keep rule, media protected for ever, F7 | `637d294`, `7b7b8f4`, `46b14b0`, `f0fa904` | live |
| Storage | Disk file never shrank, O16 | guardian shrink, on request | live (21.8 GB back) |
| Storage | No way to remove a downloaded model, O6 | `2472da9` | live |
| Storage | No free-disk check before downloads, O5 | `867ffb0` | in source |
| Pages | Media Library blank, L1 | 1a | live |
| Chat | "0 tools" in the footer, SN6 | `a9f799c` | live |
| Chat | Fleet status too big for the model, L3 | `4768290`, `af7b8e2` | live |
| Chat | A reply at the output limit failed the turn | `d8152e7` | in source |
| Chat | 256-message limit | `52bfebe` | in source |
| Chat | Own-tools reply cut to 20,000 characters | `8d5918a` | in source |
| Chat | A large tool result reported as failed, SA5 | `3606962` | in source |
| Chat | Kept over-long replies and worker outputs could not be read back | `beb0779` | in source |
| Chat | One tool result read back in dozens of pages (23 steps for one answer) | `8446e42` | live (3 steps) |
| Self | No map of its own code, stale index | `bbfe0cc` | in source; index runs at start |
| Self | No memory of its own beginning | `504aee6` | live |
| Self | Wrong Linux system name, Sonnet "hooked up", own call not counted | `06ccab4` | live |
| Permissions | A refused permission ended the turn, B2 | 2a | in source |
| Permissions | No levels per orchestrator | `9da00c8` | live |
| Parity | Agents could not do what the page can | `803921d`, `ca3d43b`, `364e26e` | live in part |
| Accounts | Pasted sign-in code wiped by the status check | `3c9b9fa` | live (owner signed in) |
| Accounts | Rocko ran Sonnet at Medium, not the saved Opus at High | `70ca36c` | live |
| Accounts | Notices unclear (no account name) | `a630616` | live |
| Accounts | Chat did not show model and reasoning | `757755c` | live |
| Accounts | Models had to be added one by one | `06ccab4` (pool) | live for Claude |
| Accounts | Sandbox proxy blocked sign-in refresh; a turn held two slots | `00bd167` | in source |
| Accounts | Prompt write could deadlock with a large request | `5e71179` | reproduced offline, fixed |
| Accounts | First reply after a start fell back, cold start over 20 s | `8f14b9c` | live |
| Agents | Agents pinned to versions; installs at start | `c9800a9`, `3c58d3f` | in source |
| Agents | Account agents had AR's tools only | `60588d5` | live for Claude |
| Tests | Windows collection errors, cyclic payload, stale serve and catalog tests (T1, T2, T5) | `338a044`, `e6f4b70` | done |
| Code | 41 stale modules behind `legacy_api`, O14 | `4b373b2` | live |

## 5. Issues still open

Grouped by what they block. Every id is an entry in [bugs.md](bugs.md) with file and line.

### Blocks sharing AR with another person

- **LE1**: the local engine has no install path (archives set aside, build-on-demand dropped). How a person gets it is undecided.
- **FS2, FS4, FS5** (11-25): the folder is 11 GB with 9 GB optional installers; Install loses the download address; no payload host, no resume.
- **FC6**: Codex and Grok never run live (need their software and the owner's sign-in).
- **FS3** (11-27): even an API-only person must approve the model disk; the cancel message talks about migration.
- **F2, F3, F4**: a moved folder needs a repair script never run on a real move; a carried disk is ignored on a new machine; two copies share one models disk.
- **SG4**: the WSL message uses plain `wsl --install`. **Not proven**: any start on a PC without WSL or WebView2.
- **RS1**: one folder file differs from the image until a rebuild. **Image rebuild owed** before sharing (tell first, wait): also delivers F1 (resource budget follows the machine) and SW-A1.
- **IR1 to IR6, IS1 to IS5, F12**: the image refresh and switch path is slow and has defects; no source-refresh path works; `SW1` to `SW4` are the owner's "later" items.

### Speed

- **FC1**: about 10 s of every reply is Claude's runtime starting fresh.
- **FC2**: why the cold start got slower on 11-27 was never found.
- **FC3, RS3**: start time varies 44 to 81 s; the first 18.5 s are not broken down.
- **FS5** (11-27): the page can show ready while the source index still builds (27 s).

### Chat and context

- **FC5**: automatic context budget taken out; a safe version is not built.
- **FC4**: running line without the model on a native reply (seen once).
- **B1** (rest), **SA3, SA4**: backup chain gaps; a reply lost when AR is killed mid-turn.
- **HA10, SA15**: a turn waiting for approval across a tool-catalog version change cannot resume.
- **HA7**: large application-service results are shortened before saving and cannot be read back.
- **HA9**: a retried tool call on the own-tools path can run an effect twice.
- **SA1**: local API: a reply that is only a tool call is rejected. **SA2**: first hosted connection still needs a restart. **SA6, SA19**: a too-small model passes the connection check.
- **SA12**: no page link to open a kept over-long reply. **SA20, SA21**: earlier tool results in full not built.
- None of the 11-26 session-stream pieces has run against a hosted endpoint; only the Claude account path ran live.

### Permissions and approvals

- **PL1 to PL5**, **PA1 to PA3**, **PB1, PB2**: gaps around levels and what agents may change. **L4**: a message's action limit does not bound a workflow's worker.
- **LP1, LP2, LP6**: the approval card shows raw JSON, is easy to miss, and asks even when tightening. **LP4, LP5**: tool wording.
- **O15**: a direct edit to `src` goes live at the next start with no review by AR (the owner's call).
- **AT1 to AT3**: an agent with a shell can read its own account token; Grok has no no-save switch; the second-agent stop samples processes.

### Storage and shrink

- **SH18, LP7**: the model disk's shrink estimate (568 minutes) is unmeasured and probably far too high. **SH16**: the status window is not topmost. **AO2**: clipped message. Others: SH1 to SH4, SH9 to SH12, SH17, AO3, SU3 (native confirm box).
- **SK1 to SK5**, **S1 to S4**: keep-rule edges; producers that never say their work ended; `self-build` measured only.
- **MR1 to MR3, LP3**: model removal edges; every file listed as its own model.

### Start-up robustness

- **F8** (rest): Comfy workflow runtime loops, whole-store opens, the component-setup loop on a damaged row.
- **SG1, SG2, SG5**: two waits still read the disk on the watchdog thread; one exit code for every window failure; a power cut during a Linux replacement can need a person.

### Other

- **RS2, BS4**: the Linux clock is one hour ahead of Windows on this PC.
- **B5** (drum kit ignored), **B8** (styles blocked by the page's own policy), **B10** (Grok one job per login), **B12, O11**, **B13, B14**, **O1, O3, O4, O9** from the first-day mapping: recorded, not picked.
- **FC7**: an old sign-in shows "Sign in" once. **FS6**: an "Engine changes found" notice on an installation with no engines.
- **SW-A2 to SW-A7**: self-model cost, 9 to 19 calls to list all tools, my notes are not installed in AR, no test asks a real model about AR.
- **OB1, LP8**: one observability error row; "1 issue" in the footer on good turns. Not looked into.

### Tests that give no signal

- **SA10, AT6, T4**: about 167 tests fail in the test distro on old code too, about 100 because the tree sits under `/mnt` (the sandbox refuses it). List: `../../.team/out/session-audit/baseline.out`. Known-old list I compare against: `../../.team/out/birth-starters/known-old.txt`.
- **FC8**: old failures seen again on 11-28 (12 tests in four files).
- **T3** (stale ledger), **T6** (no PIL on Linux), **T7** (15 audio tests), **T8** (flake), **T9** (6 tests), **T10** (guardian temp folders), **T11/CS1** (32 UI tests), **CS3**, **HA11** (one may be a real replay fault).

## 6. My own mistakes

Kept here so they are not repeated; each has a rule now.

- **11-23**: I asked for a start while two workers were mid-edit; a half-written file was installed and the start hung (F16). Rule: start only on a committed tree with no worker running; workers edit in `.team/wt`.
- **11-23**: my cleanup script's selector matched nothing and I did not verify before clicking; the default ticks were applied (within what the owner asked, not what I intended). The script now verifies and stops.
- **11-23**: I told a worker the `fence-probe-*` leftovers were folders; they are files.
- **11-25**: a rebuild started without telling the owner. Rule: tell first, wait.
- **11-27**: I started building an API-key substitute for Antigravity when the wanted thing was not allowed. Rule: say so and stop.
- **11-27**: I merged guardian work before its lint gate ran (SG3).
- **11-27/28**: I tested only the first message after each restart and chased a cold start as a code break through four merges built on theories. Rule: two messages after a restart; read AR's own logs first; no fix merged without proof.
- **11-28**: I started a Linux run while a worker was editing the same tree; result discarded and rerun.
- Workers' console windows made the owner's mouse stutter; workers now run at most two test commands per round.

## 7. The owner's decisions in force

- Updates go live at a restart. Full autonomy when the person allows it; four levels per orchestrator; everything a person can set or do, AR and its sub-orchestrators can do from chat.
- Fable orchestrates and reviews; Astra, Sol and Grok code.
- Never start an image rebuild without telling first and waiting.
- Optional parts take the maker's latest; nothing pinned, prebuilt or hosted; no engine built automatically; a fresh AR installs nothing until the person chooses.
- Account agents use their own tools plus AR's tools. Every model an installed account lists joins the pool at default reasoning; Opus and above recommended for the master.
- Shrink on request only, offered after deletes. Generated media kept 30 days.
- For a trade-off the owner cannot judge: a robust dynamic default plus an option.
- Goal: a lean AR folder another person can start. Old data is set aside; ask before deleting any of it.
- No use of a Google account from AR (Antigravity).
- Large working data stays on E:. Local commits only; no remote without the owner's word.

## 7a. The owner's rules on scope and on testing

Quoted where I have the words; where it says "my reading" the owner did not set that detail. Full notes: `C:\Users\chris\.claude\projects\E--AgentRocko\memory\` (`stay-in-scope-and-test-less.md`, `stale-test-data-may-be-deleted.md`, `shareable-fresh-start-goal.md`, `live-check-two-messages.md`, `tell-before-any-rebuild.md`, `antigravity-no-account-use.md`, `options-with-dynamic-defaults.md`).

### Scope

- **No widening.** 11-24: "do not go any further out of scope, finish what you started now. New bugs you find that out of scope put th the bugs file." A bug that is not part of the piece in hand goes into [bugs.md](bugs.md) and stays there until the owner picks it. No worker is started for it.
- **Finish what is started before starting anything new.**
- **Why the rule exists**: on 11-24 the eight foundation answers had grown to about 25 pieces because I followed every bug a piece or a live check turned up, while the big items waited.
- **The old bug list waits.** 11-25: "forget 4 for now, those bugs will be handled after we are still on step 0 here". Step 0 is the clean, lean, shareable first install. I do not start the older items in bugs.md until the owner says step 0 is done.
- **Judge work by one question**: would a new user with the lean folder get this right.
- **A stated decision is built, not re-asked.** When the owner has decided, I do not park it behind a confirmation question.
- **A trade-off the owner cannot judge yet**: I do not ask; I build a robust dynamic default plus an option for the person and AR (11-26).
- **When the wanted thing is not allowed, say so and stop.** No substitute build (11-27, Antigravity).
- **No big audits on my own.** 11-23, about saved data: "just an fyi, its not that deep, all im saying is its ok to delete stale data if it breaks stuff."
- **Stale test data may be deleted when it breaks something**, and I say what I deleted. 11-24: "all data generated from testing and build may be deleted i dont care about it, ive said this." Not test data (my reading): keys, settings and routes, downloaded models, installed parts, the owner's own projects, and everything in `E:\AgentRocko-setaside-20261125` (ask first).
- **Anticipate the obvious, do not overcomplicate, fix properly.** When one account had a fault, the same fault is checked for the other two ("whatever that issue was with claude look at the other 2 CLI for the same issues"). That is in scope; chasing unrelated faults found on the way is not.
- **Answers**: short, direct, about AR only. "dont blow up the chat answer me concisely"; 11-27: "answer my questions directly and concisely."
- **Never present a guess as fact.**

### Rebuilding

- **No rebuild without the owner's permission.** 11-25: "do not ever rebuild again before telling me ever never again". I never start an image rebuild on my own: I say what would be rebuilt, why, and how long it takes, and I wait for the owner's yes. This overrides the older line in `AGENTS.md` that allowed large builds without approval.
- **What it covers**: the Linux image (`build-portable.ps1`, full or source refresh), an image switch, and anything that only a rebuild delivers.
- **How I keep a merge from needing one**: before merging I check the change touches nothing image-bound: `packaging/linux`, `packaging/windows`, or an existing entry in `config/product/optional-components.json`. Changes under `src/`, `contracts/`, `engines/` go live at a normal start. A version-line change in `config/product/harness-library/recursive-phase-dispositions.json` stays folder-only (it shows as the kept-file fact RS1 until the next rebuild).
- **Workers are told the same** in every brief: no build, no edits under `packaging/`, `native/`, `config/product/`.
- **Guardian builds** are a separate, small build (about 1 to 2 minutes); installing one needs AR closed and was done each time with the owner's word.
- **What waits for a rebuild today**: F1 (resource budget follows the machine), RS1, SW-A1, LE1's catalog entry, and the lean folder (FS2). None is started.
- **Kept since 11-25**: no rebuild was started after that day.

### Testing, over-testing and re-testing

- **"Test, dont over-test."** On 11-24 the owner asked me to rate my testing; my own honest rating was excessive.
- **One review round per piece** (my reading of "excessive"; the owner set no numbers). Sol's code is reviewed by Astra, Astra's by Sol. A second round only for something dangerous: deleting data, the guardian, the chat Stop path.
- **One Linux run per piece**, of the changed copy, compared with a list of known old failures I already have. Not both trees every time. Never two runs at once, and not while a worker edits that tree.
- **No reruns to chase one flake.** No re-review of rare edge cases of edge cases: they are recorded in bugs.md.
- **Live proof comes first.** A check in the running app through the real inputs matters more than another automated round. Commits are batched for one restart.
- **Live testing goes through Playwright on the real inputs**, and in a flow under test "you must click everything" (section 2a).
- **Two messages after a restart before judging** (11-28): the first reply is a cold start. Read AR's own logs before theorising.
- **No fix merged on an unproven theory** (my own commitment, 11-28). If the cause is unknown, the evidence capture is merged first.
- **Workers run at most two test commands per round** and test the final tree: their console windows made the owner's mouse stutter (11-27).
- **Test work never leaves data in the real installation.** A changed setting is set back; the window returns to Chat.
- **Honest, scoped claims.** "Seen live", "in source" and "not checked" are kept apart; a failing test is reported with its name.

### How well I kept them

- **Kept**: out-of-scope findings went to bugs.md (about 200 entries); one review round and one Linux run per piece since 11-24, with a second round only on fix-first verdicts.
- **Broken on 11-27/28**: the fallback hunt was five merges and twelve restarts for one fault, with fixes merged on theories. That was over-building and over-retesting of exactly the kind these rules forbid; reading AR's logs first would have needed one restart.
- **Stretched**: the fallback merges also carried adjacent fixes (proxy hold, recall paging, slot display) found on the way. Each was a real fault on the same path, but they made the change larger than the problem.

## 8. Where to find things

| What | Where |
|---|---|
| Every bug, fixed or open | [bugs.md](bugs.md) |
| Work list 11-23 to 11-25 | [foundation-worklist.md](foundation-worklist.md) |
| Code map | [AR-CODEBASE-ROADMAP.md](AR-CODEBASE-ROADMAP.md), [AR-FILE-INDEX.md](AR-FILE-INDEX.md), [codebase-map/](codebase-map/) |
| Baseline | tag `baseline-2026-11-23`; `../../.team/out/git-baseline/PLAN.md` |
| Storage map and design | `../../.team/out/storage/` |
| Guardian design, qualifications, kept prior exes | `../../.team/out/guardian/`, `../../.team/out/start-guard/` |
| Permission map, parity map | `../../.team/out/permissions/PERMISSION-MAP.md`, `../../.team/out/parity/PARITY-MAP.md` |
| Limits and portability audits | `../../.team/out/limits/LIMITS-AUDIT.md`, `../../.team/out/portability/PORTABILITY-AUDIT.md` |
| Start-up survey (bad records) | `../../.team/out/startup-robust/START-SURVEY.md` |
| Image build and switch | `../../.team/out/image-refresh/plan.md`, `deep.md`; `docs/qualification/` |
| Fresh start and lean folder | `../../.team/out/fresh-start/plan.md`, `lean.md`; `../../.team/out/fresh-reset/reset.ps1` |
| Session stream audit | `../../.team/out/session-audit/astra-audit.md` |
| History audit | `../../.team/out/history-audit/astra-audit.md` |
| Self-awareness audit | `../../.team/out/self-audit/astra-audit.md` |
| First start trace and timings | `../../.team/out/first-start/trace.md`, `../../.team/out/first-real-start/` |
| Account setup as a new user | `../../.team/out/cli-setup/`, `cli-setup-smooth/`, `self-knowledge/` |
| The fallback hunt | `../../.team/out/still-not-right/`, `fallback-2/` to `fallback-5/` |
| Linux test runner and known-old lists | `../../.team/out/session-audit/run-broad.sh`, `baseline.out`; `../../.team/out/birth-starters/known-old.txt` |
| Start, stop and page-driving scripts | `tests/browser/launch_native_ui_profile.ps1`; `../../.team/out/first-real-start/watch.py`; `../../.team/out/ui-check/shutdown.mjs`; `../../.team/out/cli-setup/step.mjs` |
| Live log readers (read-only) | `../../.team/out/still-not-right/hints.py`, `timeline.py`, `why.py`, `coldrow.py` |
| Old installation, set aside | `E:\AgentRocko-setaside-20261125` |
| My standing notes across sessions | `C:\Users\chris\.claude\projects\E--AgentRocko\memory\MEMORY.md` |
