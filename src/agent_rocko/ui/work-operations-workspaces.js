"use strict";

import {loadingState,errorState} from "./ui-states.js";
import { validateOrchestratorGraphSnapshot } from "./orchestrator-workspaces.js";
import { buildSelfAwarenessWorkbench } from "./governance-workspaces.js";
import {
  OPERATIONS_VIEW_LIMITS, LOG_DASHBOARD_LIMITS, LOG_FAILURE_GROUPS, LOG_FAILURE_KINDS, LOG_SPANS, LOG_STORE_CHOICES,
  LogQueryError, buildLogsQuery, countWords, describeSearched, earlyAnswer, failureCountGroups, failureKindLabel, logRowCells, mergeOlderRows, newerOffer,
  newestFirst, olderPageCursor, requestIdIn, sameTimeRows, searchedSpan, spanText
} from "./operations-view-model.js";
import { RecursivePollScheduler } from "./poll-scheduler.js";
import { debugReportButton } from "./debug-report.js";
import { createExecutionHistoryPanel } from "./execution-history-panel.js";
import { createWorkspaceCheckpointPanel } from "./workspace-checkpoints.js";

const MAX_ROWS = 100;
const MAX_TEXT = 16_384;
const MAX_RECALL_TEXT = 1024 * 1024;
const HISTORY_QUERY = /^.{1,4096}$/s;
const SHA256 = /^[0-9a-f]{64}$/;

export const WORK_OPERATIONS_LIMITS = Object.freeze({
  rows: MAX_ROWS,
  historyQueryCharacters: 4096,
  logs: 50
});

function object(value, field) {
  if (value === null || typeof value !== "object" || Array.isArray(value)) {
    throw new TypeError(`${field} must be an object`);
  }
  return value;
}

function boundedText(value, field, maximum = MAX_TEXT) {
  if (typeof value !== "string" || value.length > maximum) {
    throw new TypeError(`${field} must be bounded text`);
  }
  return value;
}

function boundedArray(value, field, maximum = MAX_ROWS) {
  if (!Array.isArray(value) || value.length > maximum) {
    throw new TypeError(`${field} exceeds its browser bound`);
  }
  return value;
}

export function validateHistorySearchPage(value) {
  const page = object(value, "history search page");
  if (!Number.isSafeInteger(page.generation) || page.generation < 0) {
    throw new TypeError("history generation is invalid");
  }
  boundedText(page.query_sha256, "history query digest", 128);
  const hits = boundedArray(page.hits, "history hits", MAX_ROWS);
  const identities = new Set();
  for (const [index, raw] of hits.entries()) {
    const hit = object(raw, `history hits[${index}]`);
    for (const field of ["capsule_id", "stream_id", "event_type", "event_hash", "payload_sha256", "content_sha256", "receipt_sha256", "excerpt"]) {
      boundedText(hit[field], `history hits[${index}].${field}`);
    }
    if (!Number.isSafeInteger(hit.sequence) || hit.sequence < 1 ||
        !Number.isInteger(hit.occurred_at_ns) || hit.occurred_at_ns < 1 ||
        !Number.isSafeInteger(hit.score_microunits)) {
      throw new TypeError(`history hits[${index}] coordinates are invalid`);
    }
    const identity = `${hit.stream_id}\0${hit.sequence}`;
    if (identities.has(identity)) throw new TypeError("history hits contain duplicate identities");
    identities.add(identity);
  }
  if (page.next_cursor !== null) boundedText(page.next_cursor, "history cursor", 4096);
  if (typeof page.truncated !== "boolean") throw new TypeError("history truncation truth is invalid");
  return page;
}

export function validateHistoryRecallDocument(value, expected = null) {
  const document = object(value, "history recall document");
  const fields = ["capsule_id", "stream_id", "sequence", "event_type", "event_hash", "payload_sha256", "content", "content_sha256", "receipt_sha256"];
  const actual = Object.keys(document).sort();
  if (actual.length !== fields.length || actual.some((name, index) => name !== [...fields].sort()[index])) {
    throw new TypeError("history recall document fields differ from the exact contract");
  }
  for (const field of ["capsule_id", "stream_id", "event_type"]) boundedText(document[field], `history recall ${field}`);
  if (!Number.isSafeInteger(document.sequence) || document.sequence < 1) throw new TypeError("history recall sequence is invalid");
  boundedText(document.content, "history recall content", MAX_RECALL_TEXT);
  for (const field of ["event_hash", "payload_sha256", "content_sha256", "receipt_sha256"]) {
    if (!SHA256.test(document[field])) throw new TypeError(`history recall ${field} is invalid`);
  }
  if (expected !== null) {
    const hit = object(expected, "history recall expected hit");
    for (const field of ["capsule_id", "stream_id", "sequence", "event_type", "event_hash", "payload_sha256", "content_sha256", "receipt_sha256"]) {
      if (document[field] !== hit[field]) throw new TypeError(`history recall crossed ${field}`);
    }
  }
  return document;
}

export async function recallHistoryHit(applicationClient, hit, { signal = null } = {}) {
  if (!applicationClient || typeof applicationClient.invoke !== "function") throw new TypeError("applicationClient must expose invoke()");
  const expected = object(hit, "history recall hit");
  boundedText(expected.stream_id, "history recall stream ID");
  if (!Number.isSafeInteger(expected.sequence) || expected.sequence < 1) throw new TypeError("history recall sequence is invalid");
  const query = new URLSearchParams({ action: "recall", stream_id: expected.stream_id, sequence: String(expected.sequence) });
  const value = await applicationClient.invoke(`/history?${query}`, { signal });
  return validateHistoryRecallDocument(value, expected);
}

export function projectScheduleDirectory(value) {
  const graph = validateOrchestratorGraphSnapshot(value);
  const owners = new Map(graph.capsules.map((item) => [item.capsule_id, item]));
  const goals = new Map(graph.goals.map((item) => [item.goal_id, item]));
  const rows = graph.schedules
    .slice()
    .sort((left, right) => {
      const leftDue = BigInt(left.next_due_at_ns), rightDue = BigInt(right.next_due_at_ns);
      return (leftDue < rightDue ? -1 : leftDue > rightDue ? 1 : 0) || left.schedule_id.localeCompare(right.schedule_id);
    })
    .slice(0, MAX_ROWS)
    .map((schedule) => Object.freeze({
      ...schedule,
      owner_name: owners.get(schedule.owner_capsule_id)?.name ?? schedule.owner_capsule_id,
      goal_objective: goals.get(schedule.goal_id)?.objective ?? "Goal is not present in this bounded graph"
    }));
  return Object.freeze({
    revision: graph.revision,
    rows: Object.freeze(rows),
    omitted: Math.max(0, graph.schedules.length - rows.length),
    lastEventHash: graph.last_event_hash
  });
}

export function summarizeEvaluationEvidence({ updates, historyStatus, failures: answer }) {
  const requirements = Array.isArray(updates?.requirements) ? updates.requirements.length : null;
  const archiveOk = historyStatus?.ok === true;
  // lf1 (slice 4): every failure of the span counted by the log search (the failures action), whatever its level.
  const failures = Number.isSafeInteger(answer?.failures?.total) ? answer.failures.total : null;
  return Object.freeze({
    archive: archiveOk ? "verified" : historyStatus === null ? "unavailable" : "not verified",
    updateRequirements: requirements,
    recentFailureRecords: failures,
    recentFailureWords: countWords(answer, failures), // cut1 (C1): "at least N: ..." when older files were not read.
    recentFailureWordsDay: countWords(answer, failures, " in 24 hours"),
    promotionClaim: "not inferred"
  });
}

export function createRequestLanes(reportError = () => {}) {
  if (typeof reportError !== "function") throw new TypeError("reportError must be a function");
  const lanes = new Map();
  let active = true;
  let suspended = false;
  const run = async (lane, context, read, accept) => {
    if (!active || suspended) return null;
    lanes.get(lane)?.abort();
    const controller = new AbortController();
    lanes.set(lane, controller);
    try {
      const value = await read(controller.signal);
      if (active && !suspended && lanes.get(lane) === controller && !controller.signal.aborted) accept(value);
      return value;
    } catch (error) {
      if (error?.name !== "AbortError" && active && lanes.get(lane) === controller) reportError(context, error);
      return null;
    } finally {
      if (lanes.get(lane) === controller) lanes.delete(lane);
    }
  };
  const abort = () => {
    for (const controller of lanes.values()) controller.abort();
    lanes.clear();
  };
  return Object.freeze({
    run,
    suspend() { if (!active || suspended) return false; suspended = true; abort(); return true; },
    resume() { if (!active || !suspended) return false; suspended = false; return true; },
    dispose() { if (!active) return false; active = false; abort(); return true; }
  });
}

function el(tag, className = "", text = null) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== null) node.textContent = String(text);
  return node;
}

function human(value) {
  return String(value ?? "unavailable").replaceAll("_", " ");
}

function timestamp(ns) {
  const millis = typeof ns === "string" && /^[0-9]{1,19}$/.test(ns)
    ? Number(BigInt(ns) / 1_000_000n)
    : typeof ns === "number" ? ns / 1_000_000 : NaN;
  if (!Number.isFinite(millis)) return "Unavailable";
  const date = new Date(millis);
  return Number.isFinite(date.getTime()) ? date.toLocaleString() : "Unavailable";
}

export function formatScheduleInterval(ns) {
  if (ns === null) return "One time";
  if (!(typeof ns === "string" && /^[1-9][0-9]{0,18}$/.test(ns)) && !(Number.isSafeInteger(ns) && ns > 0)) throw new TypeError("schedule interval must be exact positive nanoseconds");
  let remaining = BigInt(ns);
  const parts = [];
  for (const [scale, unit] of [[86400000000000n, "day"], [3600000000000n, "hour"], [60000000000n, "minute"], [1000000000n, "second"], [1000000n, "millisecond"], [1000n, "microsecond"], [1n, "nanosecond"]]) {
    const count = remaining / scale;
    if (count) { parts.push(`${count} ${unit}${count === 1n ? "" : "s"}`); remaining %= scale; }
    if (parts.length === 2) break;
  }
  return parts.join(" ") + (remaining ? " …" : "");
}

function bytes(value) {
  if (!Number.isFinite(value) || value < 0) return "Unavailable";
  const units = ["B", "KiB", "MiB", "GiB", "TiB"];
  let amount = value;
  let index = 0;
  while (amount >= 1024 && index < units.length - 1) { amount /= 1024; index += 1; }
  return `${amount.toFixed(index === 0 ? 0 : amount >= 10 ? 1 : 2)} ${units[index]}`;
}

function button(label, onClick, { secondary = false, disabled = false } = {}) {
  const result = el("button", `button${secondary ? " secondary" : ""}`, label);
  result.type = "button";
  result.disabled = disabled;
  result.addEventListener("click", onClick);
  return result;
}

function status(value, tone = "info") {
  return el("span", `status-chip ${tone}`, human(value));
}

function panel(kicker, title, description = "") {
  const node = el("section", "panel wo-panel");
  node.append(el("span", "panel-kicker", kicker), el("h2", "", title));
  if (description) node.append(el("p", "", description));
  return node;
}

function facts(rows) {
  const list = el("dl", "wo-facts");
  for (const [label, value] of rows) {
    const item = el("div", "wo-fact");
    item.append(el("dt", "", label), el("dd", "", value ?? "Unavailable"));
    list.append(item);
  }
  return list;
}

function empty(title, copy) {
  const node = el("div", "empty-state wo-empty");
  node.append(el("strong", "", title), el("p", "", copy));
  return node;
}

function errorCopy(error) {
  const raw = typeof error?.message === "string" && error.message.trim()
    ? error.message.trim()
    : "The information could not be loaded.";
  return raw.length > 1024 ? `${raw.slice(0, 1021)}...` : raw;
}

function mountRenderer(deps, initialState, drawFactory, loadFactory, { reloadOnProductState = true } = {}) {
  return () => {
    const target = deps.panel();
    const state = initialState();
    const lanes = createRequestLanes((context, error) => {
      state.error = errorCopy(error);
      state.status = state.value === null ? "unavailable" : "partial";
      deps.reportError(context, error);
      draw();
    });
    let mounted = true;
    let suspended = false;
    const draw = () => { if (mounted) target.replaceChildren(drawFactory(state, load)); };
    // poll2: poll is true only for a reload the timer caused: the publication of a timed product-state read's result.
    // A button's load (given its click event), the first load and the tab's return stay unmarked: a person's read.
    const load = (poll = false) => loadFactory(state, lanes, draw, poll === true);
    draw();
    load();
    return {
      dispose() { mounted = false; lanes.dispose(); },
      suspend() { if (!mounted || suspended) return; suspended = true; lanes.suspend(); },
      resume() { if (!mounted || !suspended) return; suspended = false; lanes.resume(); load(); },
      onProductState(productState) { if (reloadOnProductState && mounted && !suspended) load(productState?.polled === true); }
    };
  };
}

export function workerSoftwareName(worker, componentNames = new Map()) {
  if (worker.component_id?.startsWith("comfyui.")) return componentNames.get("omni.comfyui") || "ComfyUI";
  if (worker.component_id === "tts-engine") return componentNames.get("tts.engine") || "Speech engine";
  if (worker.component_id === "omni-minimax-music3") return "MiniMax Music 3";
  return componentNames.get(worker.component_id) || human(worker.component_id);
}

function workersRenderer(deps) {
  return mountRenderer(
    deps,
    () => ({ status: "loading", value: null, error: null, componentNames:new Map(), labelsRequested:false, includeStopped:false, afterItemId:null }),
    (state, load) => {
      const root = el("section", "wo-stack");
      const head = panel("WORKER DIRECTORY", "App workers", "See the background workers managed by Agent Rocko. Open Operations to check their resource use.");
      head.append(button(state.status === "loading" ? "Refreshing…" : "Refresh", load, { secondary: true, disabled: state.status === "loading" }));
      root.append(head);
      const section = state.value?.section;
      if (!section) {
        root.append(state.status === "loading"?loadingState("Loading background workers…",{element:el}):errorState(new Error(state.error||"Background workers could not be read"),{element:el,fallback:"Background workers could not be read. Try Refresh.",onRetry:load}));
        return root;
      }
      head.append(facts([["Workers on this page",section.items.length],["More workers available",section.page.has_more?"Yes":"No"]]));
      if(state.error)head.append(el("p","inline-error",state.error));
      const controls=el("div","creator-actions"),filter=el("label","creator-check"),includeStopped=el("input","creator-checkbox");
      includeStopped.type="checkbox";includeStopped.checked=state.includeStopped;filter.append(includeStopped,el("span","","Include stopped workers"));controls.append(filter);
      controls.append(button("First page",()=>{state.afterItemId=null;load();},{secondary:true,disabled:state.status==="loading"||section.page.after_item_id===null}),
        button("Next page",()=>{state.afterItemId=section.page.next_item_id;load();},{secondary:true,disabled:state.status==="loading"||!section.page.has_more}));
      head.append(controls);
      const source=el("details","wo-details");source.append(el("summary","","Directory details"),facts([["Provider",section.provider_id],["Freshness",section.health.freshness],["Completeness",section.health.completeness]]));head.append(source);
      const grid = el("section", "wo-card-grid");
      const counts = new Map();
      const cards=[];
      for (const worker of section.items) {
        const name=workerSoftwareName(worker,state.componentNames);counts.set(name,(counts.get(name)||0)+1);
      }
      for (const worker of section.items) {
        const component=workerSoftwareName(worker,state.componentNames);
        const count=counts.get(component);
        const shortId=worker.worker_id.slice(-8);
        const suffix=section.items.some(row=>row.worker_id!==worker.worker_id&&row.worker_id.endsWith(shortId))?worker.worker_id:shortId;
        const card = panel("APP WORKER", `${component}${count>1?` · ${suffix}`:""}`);card.title=`Worker ID: ${worker.worker_id}`;
        card.append(status(worker.state, worker.has_failure ? "danger" : ["ready", "loaded"].includes(worker.state) ? "ready" : "info"), facts([
          ["Software",component],["Warm policy",human(worker.warm_policy)],["Cleanup verified",worker.cleanup_verified?"Yes":"No"],["Updated",timestamp(worker.updated_at_ns)]
        ]));
        const details=el("details","wo-details");details.append(el("summary","","Worker IDs and details"),facts([
          ["Worker ID",worker.worker_id],["Component ID", worker.component_id], ["Capability", worker.capability_id], ["Operation", worker.operation_id],
          ["Generation", worker.generation], ["Warm policy", human(worker.warm_policy)], ["Cleanup verified", worker.cleanup_verified ? "yes" : "no"],
          ["Updated", timestamp(worker.updated_at_ns)]
        ]));card.append(details);
        grid.append(card);cards.push({card,worker});
      }
      const noActive=empty("No workers running on this page","Include stopped workers to see past activity. If more pages are available, check those too.");
      const filterCards=()=>{
        for(const {card,worker} of cards)card.hidden=!state.includeStopped&&worker.state==="stopped"&&!worker.has_failure&&worker.cleanup_verified;
        noActive.hidden=cards.some(({card})=>!card.hidden);
      };
      includeStopped.addEventListener("change",()=>{state.includeStopped=includeStopped.checked;filterCards();});filterCards();
      if(section.items.length)root.append(noActive);
      root.append(section.items.length ? grid : empty("No app workers on this page", "Workers appear here when Agent Rocko starts a service or background job."));
      return root;
    },
    (state, lanes, draw, poll) => {
      state.status = "loading"; state.error = null; draw();
      if (!state.labelsRequested) {
        state.labelsRequested=true;
        lanes.run("worker-labels","Worker software names",signal=>deps.componentsClient.firstRun({signal}).catch(()=>null),value=>{
          state.componentNames=new Map((value?.offers||[]).map(offer=>[offer.id,offer.display_name]));draw();
        });
      }
      return lanes.run("workers", "Work workers", (signal) => deps.operationsClient.readSupplemental("private-workers", { afterItemId:state.afterItemId,limit: OPERATIONS_VIEW_LIMITS.maxSupplementalItems, signal, poll }), (value) => {
        state.value = value; state.status = "ready"; draw();
      });
    }
  );
}

function schedulesRenderer(deps) {
  return mountRenderer(
    deps,
    () => ({ status: "loading", value: null, error: null }),
    (state, load) => {
      const root = el("section", "wo-stack");
      const head = panel("SCHEDULED WORK", "Schedules", "See when your agents will run scheduled tasks. Ask Rocko to create or change a schedule.");
      head.append(button(state.status === "loading" ? "Refreshing…" : "Refresh", load, { secondary: true, disabled: state.status === "loading" }));
      root.append(head);
      if (!state.value) { root.append(empty(state.status === "loading" ? "Reading schedules" : "Schedules unavailable", state.error || "Choose Refresh to try again.")); return root; }
      head.append(facts([["Schedules shown", state.value.rows.length]]));
      const directoryDetails = el("details", "wo-details");
      directoryDetails.append(el("summary", "", "Schedule data details"), facts([["Graph revision", state.value.revision], ["More schedules outside this view", state.value.omitted], ["Event hash", state.value.lastEventHash]]));
      head.append(directoryDetails);
      const grid = el("section", "wo-card-grid");
      for (const schedule of state.value.rows) {
        const card = panel(schedule.schedule_kind === "interval" ? "REPEATING TASK" : "ONE-TIME TASK", schedule.goal_objective, "");
        card.append(status(schedule.enabled ? "enabled" : "paused", schedule.enabled ? "ready" : "warning"), facts([
          ["Agent", schedule.owner_name], ["Next due", timestamp(schedule.next_due_at_ns)], ["Repeat", formatScheduleInterval(schedule.interval_ns)]
        ]));
        const details = el("details", "wo-details");
        details.append(el("summary", "", "Schedule details and timing"), facts([["Schedule ID", schedule.schedule_id], ["Agent ID", schedule.owner_capsule_id], ["Goal ID", schedule.goal_id], ["Interval (nanoseconds)", schedule.interval_ns ?? "One time"], ["Revision", schedule.revision]]));
        card.append(details);
        const actions = el("div", "wo-actions");
        actions.append(button("View agent's work", () => { deps.selectCapsule?.(schedule.owner_capsule_id); deps.navigate?.("chat", "process"); }, { secondary: true }));
        card.append(actions); grid.append(card);
      }
      root.append(state.value.rows.length ? grid : empty("No schedules", "No schedules are available for the agents you can access."));
      return root;
    },
    (state, lanes, draw, poll) => {
      state.status = "loading"; state.error = null; draw();
      return lanes.run("schedules", "Work schedules", (signal) => deps.applicationClient.invoke("/orchestrators?action=snapshot&view=directory&time_format=decimal", { signal, poll }), (value) => {
        state.value = projectScheduleDirectory(value); state.status = "ready"; draw();
      });
    }
  );
}

function historyRenderer(deps) {
  return () => {
    const target = deps.panel();
    const executionHistory = createExecutionHistoryPanel({ applicationClient: deps.applicationClient });
    const state = { status: "loading", capabilities: null, archive: null, page: null, query: "", error: null, recallStatus: "idle", recallHit: null, recall: null, recallError: null };
    const lanes = createRequestLanes((context, error) => { state.error = errorCopy(error); state.status = "partial"; deps.reportError(context, error); draw(); });
    let mounted = true;
    let suspended = false;
    let basePromise = null;
    const readBase = () => {
      if (!mounted || suspended) return Promise.resolve(null);
      if (basePromise !== null) return basePromise;
      state.status = "loading"; state.error = null; draw();
      const pending = Promise.all([
        lanes.run("history-capabilities", "History capabilities", (signal) => deps.applicationClient.invoke("/history?action=capabilities", { signal }), (value) => { state.capabilities = object(value, "history capabilities"); }),
        lanes.run("history-refresh", "History refresh", (signal) => deps.applicationClient.invoke("/history?action=refresh", { signal }), (value) => {
          state.archive = object(object(value, "history refresh").verification, "history verification");
        })
      ]).then(() => { if (mounted && !suspended) { state.status = state.error ? "partial" : "ready"; draw(); } })
        .finally(() => { if (basePromise === pending) basePromise = null; });
      basePromise = pending;
      return pending;
    };
    const search = () => {
      const query = state.query.trim();
      if (!HISTORY_QUERY.test(query)) { state.error = "Enter 1–4096 characters to search permission-scoped history."; draw(); return; }
      state.recallStatus = "idle"; state.recallHit = null; state.recall = null; state.recallError = null;
      state.status = "searching"; state.error = null; draw();
      const params = new URLSearchParams({ action: "search", query, limit: "50" });
      lanes.run("history-search", "History search", async (signal) => {
        await deps.applicationClient.invoke("/history?action=refresh", { signal });
        return deps.applicationClient.invoke(`/history?${params}`, { signal });
      }, (value) => {
        state.page = validateHistorySearchPage(value); state.status = "ready"; draw();
      });
    };
    const recall = (hit) => {
      state.recallStatus = "loading"; state.recallHit = hit; state.recall = null; state.recallError = null; draw();
      return lanes.run("history-recall", "History recall", async (signal) => {
        try {
          return await recallHistoryHit(deps.applicationClient, hit, { signal });
        } catch (error) {
          if (error?.name !== "AbortError") { state.recallStatus = "error"; state.recallError = errorCopy(error); draw(); }
          throw error;
        }
      }, (value) => { state.recall = value; state.recallStatus = "ready"; state.recallError = null; draw(); });
    };
    function draw() {
      if (!mounted) return;
      const root = el("section", "wo-stack");
      const head = panel("HISTORY", "Search past conversations and work", "Find saved messages and job records you have permission to read. Open a result to read its saved content.");
      const form = el("form", "wo-search");
      const input = el("input", "creator-input"); input.type = "search"; input.maxLength = 4096; input.value = state.query; input.placeholder = "Search messages, projects or jobs"; input.setAttribute("aria-label", "History query");
      input.addEventListener("input", () => { state.query = input.value; });
      form.append(input, button(state.status === "searching" ? "Searching…" : "Search", search, { disabled: state.status === "searching" }));
      form.addEventListener("submit", (event) => { event.preventDefault(); search(); });
      head.append(button(state.status === "loading" ? "Updating search…" : "Refresh archive", readBase, { secondary: true, disabled: state.status === "loading" }), form);
      const indexDetails = el("details", "wo-details");
      indexDetails.append(el("summary", "", "Search index details"), facts([["Archive verified", state.archive?.ok === true ? "Yes" : state.archive ? "No" : "Unavailable"], ["Generation", state.archive?.generation], ["Streams", state.archive?.streams], ["Documents", state.archive?.documents], ["Permission scoped", state.capabilities?.permission_scoped === true ? "Yes" : "Unavailable"], ["Canonical receipts", state.capabilities?.canonical_receipts === true ? "Yes" : "Unavailable"]]));
      head.append(indexDetails);
      if (state.error) head.append(el("p", "operations-inline-warning", state.error));
      root.append(head);
      if (state.page) {
        const results = panel("SEARCH RESULTS", `${state.page.hits.length} matches on this page`, state.page.truncated ? "More matches exist; refine the search." : "All matches for this search are shown.");
        const list = el("ol", "wo-history-list");
        for (const hit of state.page.hits) {
          const item = el("li", "wo-history-hit");
          item.append(el("strong", "", hit.excerpt), facts([["Agent", hit.capsule_id], ["Stream", hit.stream_id], ["Sequence", hit.sequence], ["Event", hit.event_type], ["Occurred", timestamp(hit.occurred_at_ns)], ["Receipt", hit.receipt_sha256]]));
          item.append(button(state.recallStatus === "loading" && state.recallHit === hit ? "Opening…" : "Open saved content", () => recall(hit), { secondary: true, disabled: state.recallStatus === "loading" }));
          list.append(item);
        }
        results.append(state.page.hits.length ? list : empty("No matches", "Try different words or refresh the archive. Only records you have permission to read are included.")); root.append(results);
      }
      if (state.recallStatus !== "idle") {
        const recalled = panel("EXACT RECALL", state.recall ? `${state.recall.event_type} · sequence ${state.recall.sequence}` : "Canonical evidence document", "Recall is permission-scoped and cross-checked against the selected search hit's stream, sequence, hashes, and receipt.");
        if (state.recallStatus === "loading") recalled.append(el("p", "operations-inline-warning", "Loading saved evidence…"));
        else if (state.recallStatus === "error") recalled.append(el("p", "operations-inline-warning", state.recallError || "Exact recall failed."));
        else if (state.recall) {
          recalled.append(facts([["Agent", state.recall.capsule_id], ["Stream", state.recall.stream_id], ["Sequence", state.recall.sequence], ["Event hash", state.recall.event_hash], ["Payload SHA-256", state.recall.payload_sha256], ["Content SHA-256", state.recall.content_sha256], ["Receipt", state.recall.receipt_sha256]]));
          recalled.append(el("pre", "media-json wo-history-recall", state.recall.content));
        }
        root.append(recalled);
      }
      root.append(executionHistory.element);
      target.replaceChildren(root);
    }
    draw(); readBase();
    return { dispose() { mounted = false; lanes.dispose(); executionHistory.dispose(); }, suspend() { if (!mounted || suspended) return; suspended = true; lanes.suspend(); executionHistory.suspend(); }, resume() { if (!mounted || !suspended) return; suspended = false; lanes.resume(); executionHistory.resume(); readBase(); } };
  };
}

function evaluateRenderer(deps) {
  return mountRenderer(
    deps,
    () => ({ status: "loading", value: null, error: null }),
    (state, load) => {
      const root = el("section", "wo-stack");
      const head = panel("CHECKS", "Checks & update readiness", "Check saved-history integrity, pending updates and recent errors. Test results appear only after tests have actually run.");
      head.append(button(state.status === "loading" ? "Refreshing…" : "Refresh evidence", load, { secondary: true, disabled: state.status === "loading" })); root.append(head);
      if (!state.value) { root.append(empty("Checks not yet available", state.error || "Reading history integrity, pending updates and recent error summaries.")); return root; }
      const summary = summarizeEvaluationEvidence(state.value);
      head.append(facts([["Saved history", summary.archive], ["Pending updates", summary.updateRequirements], ["Failures in the last 24 hours", summary.recentFailureWords]]));
      for (const warning of describeSearched(state.value.failures).warnings) head.append(el("p", "operations-inline-warning", `Failure count: ${warning}`));
      const grid = el("section", "wo-card-grid");
      const gates = [
        ["Saved history", summary.archive, "History can be recalled when its integrity check passes."],
        ["Pending updates", summary.updateRequirements === null ? "unavailable" : summary.updateRequirements === 0 ? "clear" : `${summary.updateRequirements} pending ${summary.updateRequirements === 1 ? "update" : "updates"}`, "Updates remain explicit and are never started here."],
        ["Recent failures", summary.recentFailureWordsDay ?? "unavailable", "Every failure the logs recorded in the last 24 hours. Open Investigate to see each one's reason."],
        ["Tests", "Not run here", "This page reports saved checks. It does not run a test suite."]
      ];
      for (const [title, value, copy] of gates) { const card = panel("READINESS SIGNAL", title, copy); card.append(status(value, value === "clear" || value === "verified" ? "ready" : "info")); grid.append(card); }
      root.append(grid); return root;
    },
    (state, lanes, draw, poll) => {
      state.status = "loading"; state.error = null; draw();
      return lanes.run("evaluate", "Evaluate evidence", async (signal) => {
        const [updates, historyRefresh, failures] = await Promise.all([
          // poll2: no mark on updates or the history refresh (it rebuilds): the server never samples them (cli.py
          // _page_poll_allowed), so a mark would only split them from a person's same read.
          deps.componentsClient.updates({ signal }),
          deps.applicationClient.invoke("/history?action=refresh", { signal }),
          deps.operationsClient.searchLogs({ span: "24h", store: "main" }, { action: "failures", limit: 1, signal, poll })
        ]);
        const refresh = object(historyRefresh, "history refresh");
        return { updates, historyStatus: object(refresh.verification, "history verification"), failures };
      }, (value) => { state.value = value; state.status = "ready"; draw(); });
    }
  );
}

function trainingRenderer(deps) {
  return mountRenderer(
    deps,
    () => ({ status: "loading", value: null, error: null }),
    (state, load) => {
      const root = el("section", "wo-stack");
      const head = panel("OPTIONAL CAPABILITY", "Model training", "Find optional software for training and fine-tuning. Open Models › Install to review installation requirements.");
      head.append(button(state.status === "loading" ? "Refreshing…" : "Refresh catalog", load, { secondary: true, disabled: state.status === "loading" }), button("Install training software", () => deps.navigate?.("models", "install"), { secondary: true })); root.append(head);
      const firstRun = state.value?.firstRun;
      const componentState = state.value?.state;
      if (!firstRun) { root.append(empty("Training catalog unavailable", state.error || "The optional-component catalog has not returned.")); return root; }
      const offers = firstRun.offers.filter((offer) => /train|fine.?tun|lora|dataset/i.test(`${offer.id} ${offer.display_name} ${offer.description} ${offer.capabilities.join(" ")}`));
      head.append(facts([["Training packages", offers.length], ["Python version", firstRun.python.version]]));
      const grid = el("section", "wo-card-grid");
      for (const offer of offers.slice(0, MAX_ROWS)) {
        const card = panel("OPTIONAL COMPONENT", offer.display_name, offer.description);
        card.append(status(offer.installed_status, offer.installed_status === "installed" ? "ready" : offer.installability.status === "blocked" ? "warning" : "info"), facts([["Environment", human(offer.compatibility.environment)], ["Needs compiling", offer.requires_build ? "Yes" : "No"], ["Large installation", offer.expensive ? "Yes" : "No"], ["Starts automatically", offer.starts_automatically ? "Yes" : "No"], ["Installation", human(offer.installability.status)]])); grid.append(card);
      }
      root.append(offers.length ? grid : empty("No training software available", "No training package is listed for this installation. Check Models › Install for available optional software."));
      return root;
    },
    (state, lanes, draw, poll) => {
      state.status = "loading"; state.error = null; draw();
      return lanes.run("training", "Training component catalog", async (signal) => {
        const [firstRun, componentState] = await Promise.all([
          deps.componentsClient.firstRun({ signal, poll }), deps.componentsClient.state({ signal })
        ]);
        return { firstRun, state: componentState };
      }, (value) => { state.value = value; state.status = "ready"; draw(); });
    }
  );
}

function respondRenderer(deps) {
  return mountRenderer(
    deps,
    () => ({ status: "loading", value: null, error: null }),
    (state, load) => {
      const root = el("section", "wo-stack");
      const head = panel("TROUBLESHOOT", "Respond", "Check memory pressure, background work and recent errors. Open the affected job or software page for recovery controls.");
      head.append(button(state.status === "loading" ? "Refreshing…" : "Refresh status", load, { secondary: true, disabled: state.status === "loading" }), button("Open investigation", () => deps.navigate?.("operations", "investigate"), { secondary: true })); root.append(head);
      const host = state.value?.host;
      const resources = state.value?.resources?.section;
      const failures = state.value?.failures;
      if (!state.value) { root.append(state.status === "loading"?loadingState("Loading recent problems…",{element:el}):errorState(new Error(state.error||"Recent problems could not be read"),{element:el,fallback:"Recent problems could not be read. Try Refresh status.",onRetry:load})); return root; }
      // lf1 (slice 4): the failures of the last 24 hours counted by the log search, the newest with their reasons.
      const dangerLogs = newestFirst(failures?.records ?? []);
      head.append(facts([["Host state", host?.state], ["RAM available", host?.state === "available" ? bytes(host.ram_available_bytes) : "Unavailable"], ["Observed processes", host?.state === "available" ? host.process_count : "Unavailable"], ["Resource reservations", resources?.items?.length], ["Failures in the last 24 hours", countWords(failures, failures?.failures?.total) ?? "Unavailable"]]));
      for (const warning of describeSearched(failures).warnings) head.append(el("p", "operations-inline-warning", `Failure count: ${warning}`));
      const grid = el("section", "wo-card-grid");
      for (const record of dangerLogs) { const cells = logRowCells(record); const card = panel(cells.kind ? `FAILURE: ${cells.kind.toUpperCase()}` : "FAILURE", record.event_type, `${cells.component} · ${cells.time}`);const ms=record.duration_ms ?? null;
        const duration=ms===null?"Unavailable":ms<1000?`${ms} ms`:ms<60000?`${(ms/1000).toFixed(1)} s`:ms<3600000?`${(ms/60000).toFixed(1)} min`:`${(ms/3600000).toFixed(1)} h`;
        card.append(facts([["Code", cells.code], ["Reason", [cells.reason, cells.facts].filter(Boolean).join(" · ") || "No words given"], ["Outcome", cells.outcome || "Not given"], ["Duration", duration]])); grid.append(card); }
      root.append(dangerLogs.length ? grid : failures?.counted === false ? empty("Not counted", "The search was cut short before it counted; see the warning above.") : failures?.lower_bound === true ? empty("None found in the files read", "Older files were not read: the search was cut short. See the warning above.") : empty("No failures in the last 24 hours", "Use Investigate to look further back."));
      return root;
    },
    (state, lanes, draw, poll) => {
      state.status = "loading"; state.error = null; draw();
      return lanes.run("respond", "Respond incident picture", async (signal) => {
        const [host, resources, failures] = await Promise.all([
          deps.operationsClient.readHostResources({ signal, poll }),
          deps.operationsClient.readSupplemental("global-resources", { limit: OPERATIONS_VIEW_LIMITS.maxSupplementalItems, signal, poll }),
          deps.operationsClient.searchLogs({ span: "24h", store: "main" }, { action: "failures", limit: 24, signal, poll })
        ]);
        return { host, resources, failures };
      }, (value) => { state.value = value; state.status = "ready"; draw(); });
    }
  );
}

function governRenderer(deps) {
  return () => {
    const checkpoints = createWorkspaceCheckpointPanel({ applicationClient: deps.applicationClient, openFileInCanvas: deps.openFileInCanvas });
    const render = mountRenderer(
    deps,
    () => ({ status: "loading", value: null, awareness: null, error: null,toolsLoading:true,toolsError:null }),
    (state, load) => {
      const root = el("section", "wo-stack");
      const head = panel("TOOLS & CHANGES", "Tools, permissions & recovery", "See which tools Rocko can use, review permissions and inspect source changes. Build and recovery actions below require their own review.");
      head.append(button(state.toolsLoading ? "Refreshing…" : "Refresh tools", load, { secondary: true, disabled: state.toolsLoading }), button("Open API routes", () => deps.navigate?.("api", "routes"), { secondary: true }), button("Open settings", () => deps.navigate?.("settings", "system"), { secondary: true })); root.append(head);
      const catalog = state.value;
      if (!catalog) {
        root.append(checkpoints.element,state.toolsLoading
          ? loadingState("Loading Rocko's tools…",{element:el})
          : errorState(state.toolsError||new Error("Tools list could not be read"),{element:el,
              fallback:"Rocko's tools list could not be read. Try Refresh tools.",onRetry:load}));
        return root;
      }
      if(state.toolsError)root.append(errorState(state.toolsError,{element:el,
        fallback:"The tools list could not be refreshed. The last loaded list is still shown.",onRetry:load}));
      const available = catalog.capabilities.filter((item) => item.status.availability === "available").length;
      const effectful = catalog.capabilities.filter((item) => item.supports_idempotency || item.supports_cancellation || item.supports_dry_run).length;
      head.append(facts([["Tools", catalog.capabilities.length], ["Available", available], ["Unavailable or limited", catalog.capabilities.length - available]]));
      const grid = el("section", "wo-govern-list");
      for (const capability of catalog.capabilities.slice(0, MAX_ROWS)) {
        const card = panel(capability.remote_policy.toUpperCase(), capability.capability_id, capability.summary);
        card.append(status(capability.status.availability, capability.status.availability === "available" ? "ready" : capability.status.availability === "unavailable" ? "danger" : "warning"), facts([["Scopes", capability.required_scopes.join(", ") || "none"], ["Routes", capability.routes.length], ["Dry-run", capability.supports_dry_run ? "yes" : "no"], ["Idempotency", capability.supports_idempotency ? "yes" : "no"], ["Cancellation", capability.supports_cancellation ? "yes" : "no"], ["Reason", capability.status.reason]])); grid.append(card);
      }
      const directory = el("details", "inbox-payload");
      directory.append(el("summary", "", `Tool details (${catalog.capabilities.length})`), grid);
      root.append(checkpoints.element, directory);
      if (!state.awareness) {
        root.append(empty(state.error ? "Self-awareness unavailable" : "Checking self-awareness",
          state.error || "Source inspection is still running. Workspace checkpoints are ready independently."));
        return root;
      }
      root.append(buildSelfAwarenessWorkbench({
        governanceClient: deps.governanceClient,
        initialSelfModel: state.awareness.selfModel,
        initialImplementationStatus: state.awareness.implementationStatus,
        initialSelfBuildStatus: state.awareness.selfBuildStatus,
        makeIdentity: deps.makeIdentity,
        notify: deps.notify,
        reportError: deps.reportError
      })); return root;
    },
    (state, lanes, draw) => {
      state.status = "loading"; state.error = null; state.awareness = null; state.toolsLoading=true;state.toolsError=null;draw();
      // The self-model already verifies implementation and reports self-build
      // authority. Full source hashing belongs to explicit candidate actions.
      lanes.run("govern-awareness", "Govern self-awareness", async (signal) => {
        const selfModel = await deps.governanceClient.selfModel({ signal });
        return {
          selfModel,
          implementationStatus: selfModel.durable_state?.implementation,
          selfBuildStatus: selfModel.durable_state?.self_build
        };
      }, (value) => { state.awareness = value; draw(); });
      return lanes.run("govern", "Govern capabilities", async(signal) => {
        try {return {catalog:await deps.apiClient.discover({includeUnavailable:true,signal}),error:null};}
        catch(error){if(signal.aborted)throw error;return {catalog:null,error};}
      }, (value) => {
        state.toolsLoading=false;state.toolsError=value.error;
        if(value.error){state.status=state.value?"partial":"unavailable";deps.reportError("Govern capabilities",value.error);}
        else {state.value=value.catalog;state.status="ready";}
        draw();
      });
    },
    { reloadOnProductState: false }
  );
    const lifecycle = render();
    return {
      ...lifecycle,
      dispose() { checkpoints.dispose(); lifecycle.dispose(); },
      suspend() { checkpoints.suspend(); lifecycle.suspend(); },
      resume() { checkpoints.resume(); lifecycle.resume(); }
    };
  };
}

// lf1 (Step 1 slice 4): the log dashboard on Operations > Investigate. It is built once and its parts are painted in
// place: a quiet refresh changes counts where they stand and offers newer rows; it never moves the list or the scroll.
const LOG_LEVEL_CHOICES = ["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"];
const LOG_COLUMNS = Object.freeze({
  failures: ["Time", "Component", "Event type", "Kind", "Code", "Reason"],
  records: ["Time", "Level", "Component", "Event type", "Outcome", "Message or reason"]
});

function logsRenderer(deps) {
  return () => {
    const target = deps.panel();
    const state = { view: "failures", applied: null, answer: null, rows: [], cursor: null, tie: null, newer: [],
                    gap: false, groups: null, status: "loading", error: null, quietError: false, updatedAt: null,
                    listSpan: null, listReadAt: null, countsSpan: null, exactEvent: null };
    let mounted = true;
    let suspended = false;
    let epoch = 0;
    let olderEpoch = -1;
    const lanes = createRequestLanes((context, error) => {
      state.error = errorCopy(error);
      state.status = "error";
      paintStatus();
      paintCounts(false);
      paintRows();
      deps.reportError(context, error);
    });
    // Older pages have their own lane: a new search ends it, and its late error never touches the new view.
    const olderLanes = createRequestLanes((context, error) => {
      if (olderEpoch !== epoch) return;
      olderButton.disabled = false;
      olderError.textContent = `Older rows could not be read: ${errorCopy(error)}`;
      olderError.hidden = false;
      deps.reportError(context, error);
    });
    const endOlderRead = () => { olderLanes.suspend(); olderLanes.resume(); }; // Aborts a running older read.
    const quietLanes = createRequestLanes(() => { state.quietError = true; paintStatus(); });

    const root = el("section", "wo-stack operations-log-dashboard");
    const head = panel("LOGS", "Logs and failures", "Review what happened across the app. Each failure shows its reason on its own row. Reading here changes nothing.");
    const chip = el("span", "status-chip info", "Reading…");
    const updated = el("p", "creator-field-help", "");
    const form = el("form", "operations-log-dashboard-controls");
    form.setAttribute("aria-label", "Log filters");
    const field = (label, control) => {
      const node = el("label", "operations-log-filter");
      node.append(el("span", "", label), control);
      form.append(node);
      return node;
    };
    const select = (options, value) => {
      const node = el("select", "creator-input");
      for (const [id, label] of options) {
        const option = el("option", "", label);
        option.value = id;
        node.append(option);
      }
      node.value = value;
      return node;
    };
    const text = (placeholder, maxLength) => {
      const node = el("input", "settings-input");
      Object.assign(node, { type: "text", placeholder, maxLength, autocomplete: "off", spellcheck: false });
      return node;
    };
    const view = select([["failures", "Failures and counts"], ["records", "Every log row"]], "failures");
    const span = select(LOG_SPANS.map((choice) => [choice.id, choice.label]), "60m");
    const from = el("input", "settings-input");
    from.type = "datetime-local";
    const to = el("input", "settings-input");
    to.type = "datetime-local";
    const store = select(LOG_STORE_CHOICES.map((choice) => [choice.id, choice.label]), "main");
    const words = text("words to look for", LOG_DASHBOARD_LIMITS.maxWords);
    const level = select([["", "Any level"], ...LOG_LEVEL_CHOICES.map((name) => [name, name])], "");
    const component = text("for example cli", 192);
    const eventType = text("cli_job.run_ended", 192);
    const kind = select([["", "Any kind"], ...LOG_FAILURE_KINDS.map((item) => [item.id, item.label])], "");
    const code = text("for example http_429", 192);
    const task = text("a task or job ID", 512);
    const failedOnly = el("input", "creator-checkbox");
    failedOnly.type = "checkbox";
    field("Show", view);
    field("Time span", span);
    const fromField = field("Start time", from);
    const toField = field("End time", to);
    field("Log", store);
    field("Words", words);
    field("Level", level);
    field("Component", component);
    field("Event type (end with . or * for every type starting with it)", eventType);
    field("Failure kind", kind);
    field("Failure code", code);
    field("Task ID (also finds its linked jobs and requests)", task);
    const failedField = el("label", "creator-check");
    failedField.append(failedOnly, el("span", "", "Failures only"));
    form.append(failedField);
    const actions = el("div", "creator-actions");
    const refresh = el("button", "button primary", "Refresh");
    refresh.type = "submit";
    const autoField = el("label", "creator-check");
    const auto = el("input", "creator-checkbox");
    auto.type = "checkbox";
    auto.checked = true;
    autoField.append(auto, el("span", "", `Refresh by itself every ${LOG_DASHBOARD_LIMITS.refreshMs / 1000} seconds`));
    // The report filters by request ID only: the Task ID is passed when the rows read show it is one.
    const debugContext = () => ({ requestId: requestIdIn(task.value, state.rows), includeArchives: true });
    actions.append(refresh, button("Clear filters", clearFilters, { secondary: true }), autoField,
                   debugReportButton(deps.applicationClient, debugContext),
                   debugReportButton(deps.applicationClient, debugContext, { download: true }));
    form.append(actions);
    const formError = el("p", "inline-error");
    formError.hidden = true;
    head.append(chip, updated, form, formError);

    const countsHead = panel("FAILURES", "Failures in this span", "Choose a name to show only its failures.");
    const total = el("p", "", "Counting…");
    const indexLine = el("p", "operations-inline-warning"); // page8 (P1): shown while the index is not complete.
    indexLine.hidden = true;
    countsHead.append(total, indexLine);
    const countsGrid = el("section", "wo-card-grid");
    const groupParts = new Map();
    for (const group of LOG_FAILURE_GROUPS) {
      const card = panel("COUNT", group.label);
      const list = el("ul", "operations-log-count-list");
      const more = el("p", "creator-field-help", "More names than fit here: the least counted are left out.");
      more.hidden = true;
      const none = el("p", "creator-field-help", "None in this span.");
      card.append(list, none, more);
      countsGrid.append(card);
      groupParts.set(group.key, { list, more, none, nodes: new Map() });
    }

    const rowsPanel = panel("ROWS", "Newest failures");
    const rowsTitle = rowsPanel.querySelector("h2");
    const searchedDetails = el("details", "wo-details");
    const searchedFacts = el("div");
    searchedDetails.append(el("summary", "", "What was searched"), searchedFacts);
    const warnings = el("div");
    const newer = el("div", "creator-actions");
    newer.hidden = true;
    const list = el("ol", "operations-log-table");
    list.setAttribute("aria-label", "Log rows, newest first");
    const emptyNode = el("div");
    const olderButton = button("Load older rows", loadOlder, { secondary: true });
    olderButton.hidden = true;
    const olderError = el("p", "inline-error");
    olderError.hidden = true;
    const spans = el("p", "creator-field-help");
    rowsPanel.append(spans, searchedDetails, warnings, newer, list, emptyNode, olderButton, olderError);
    root.append(head, countsHead, countsGrid, rowsPanel);
    target.replaceChildren(root);

    const fixedSpan = () => span.value === "range";
    const paintSpan = () => { fromField.hidden = toField.hidden = !fixedSpan(); };
    const paintView = () => {
      failedField.hidden = view.value === "failures";
      countsHead.hidden = countsGrid.hidden = state.view !== "failures";
    };

    function paintStatus() {
      const partial = state.answer?.state === "partial";
      chip.className = `status-chip ${state.status === "error" ? "danger" : state.status === "ready" && !partial ? "ready" : "info"}`;
      chip.textContent = { loading: "Reading…", error: "Could not read the logs", paused: "Paused while hidden" }[state.status]
        ?? (partial ? "Partial answer: see What was searched" : "Read");
      refresh.disabled = state.status === "loading";
      const parts = [];
      if (state.updatedAt !== null) parts.push(`Last read ${new Date(state.updatedAt).toLocaleTimeString()}.`);
      if (state.status === "error" && state.error) parts.push(state.error);
      if (state.quietError) parts.push("The last refresh by itself did not answer; it tries again.");
      if (fixedSpan() && auto.checked) parts.push("A picked start and end time is not refreshed by itself.");
      updated.textContent = parts.join(" ");
    }

    function countNode(group) {
      const item = el("li");
      const control = el("button", "button secondary");
      control.type = "button";
      item.append(control);
      let current = null;
      control.addEventListener("click", () => { if (current?.filterable) setFilter(group.filter, current.name); });
      return {
        item,
        update(entry) {
          current = entry;
          const name = group.key === "by_kind" ? failureKindLabel(entry.name) : entry.name;
          control.textContent = `${name} · ${entry.count}`;
          control.disabled = !entry.filterable;
          control.title = entry.filterable ? `Show only these failures` : "Rows without this field";
          control.setAttribute("aria-label", `${name}: ${entry.count} ${entry.count === 1 ? "failure" : "failures"}${entry.filterable ? ". Show only these" : ""}`);
        }
      };
    }

    function paintCounts(keepPlaces) {
      paintView();
      const counts = state.view === "failures" ? state.answer?.failures : null;
      if (!counts) {
        total.textContent = state.status === "loading" ? "Counting…" : "No counts.";
        for (const part of groupParts.values()) {
          part.list.replaceChildren();
          part.nodes.clear();
          part.more.hidden = part.none.hidden = true;
        }
        state.groups = null;
        return;
      }
      // row1: an early answer (a carried index still reading its newest rows) is no cut: its own words, no cut words.
      const early = state.answer.lower_bound === true && earlyAnswer(state.answer);
      const cut = !early && (state.answer.state === "partial" || state.answer.searched?.cut_by_time === true);
      total.textContent = (early ? (counts.total === 0 ? "None found so far: the newest rows are still being read."
          : `At least ${counts.total} ${counts.total === 1 ? "failure" : "failures"}: the newest rows are still being read.`)
        : state.answer.lower_bound === true ? (counts.total === 0 ? "None found in the files read; older files were not read." // cut1 (C1, K1)
          : `At least ${counts.total} ${counts.total === 1 ? "failure" : "failures"}: older files were not read.`)
        : counts.total === 0 ? "No failures in this span."
        : `${counts.total} ${counts.total === 1 ? "failure" : "failures"}, from ${timestamp(counts.first_ns)} to ${timestamp(counts.last_ns)}.`)
        + (cut ? " Not complete: the search was cut short, so the true counts may be higher. See the warnings below." : "");
      state.groups = failureCountGroups(counts, keepPlaces ? state.groups : null);
      for (const group of state.groups) {
        const part = groupParts.get(group.key);
        if (!keepPlaces) {
          part.list.replaceChildren();
          part.nodes.clear();
        }
        const present = new Set();
        for (const entry of group.entries) {
          present.add(entry.name);
          let node = part.nodes.get(entry.name);
          if (!node) {
            node = countNode(group);
            part.nodes.set(entry.name, node);
            part.list.append(node.item);
          }
          node.update(entry);
        }
        for (const [name, node] of part.nodes) {
          if (!present.has(name)) { node.item.remove(); part.nodes.delete(name); }
        }
        part.more.hidden = !group.more;
        part.none.hidden = group.entries.length > 0;
      }
    }

    function headRow() {
      const item = el("li", "operations-log-table-row operations-log-table-head");
      item.setAttribute("aria-hidden", "true");
      for (const name of LOG_COLUMNS[state.view]) item.append(el("span", "operations-log-cell", name));
      return item;
    }

    function rowNode(record) {
      const cells = logRowCells(record);
      const item = el("li", "operations-log-table-row");
      const reason = [cells.reason, cells.facts].filter(Boolean).join(" · ");
      const values = state.view === "failures"
        ? [cells.time, cells.component, cells.eventType, cells.kindLabel, cells.code, reason || "No words given"]
        : [cells.time, cells.level, cells.component, cells.eventType,
           cells.passedOn ? cells.passedOn.outcome // page8 (P-b): a passed-on row says so.
             : cells.kind ? `${cells.outcome || "failure"} (${cells.kindLabel})` : cells.outcome,
           cells.passedOn ? cells.passedOn.reason : reason || cells.message];
      LOG_COLUMNS[state.view].forEach((label, index) => {
        const cell = el("span", "operations-log-cell", values[index]);
        cell.setAttribute("aria-label", `${label}: ${values[index] || "none"}`);
        if (index === 2 || index === 3 || (state.view === "failures" && index === 4)) cell.dataset.uiTechnical = "";
        item.append(cell);
      });
      if (cells.tooLarge) item.append(el("span", "operations-log-cell operations-log-wide", "This row was too large to show whole: its main fields are shown."));
      const details = el("details", "operations-log-details operations-log-wide");
      details.append(el("summary", "", "Row details"));
      details.addEventListener("toggle", () => {
        if (!details.open || details.childElementCount > 1) return;
        const detail = el("pre", "activity-diagnostic", JSON.stringify(record, null, 2));
        detail.dataset.uiTechnical = "";
        details.append(detail);
      });
      item.append(details);
      return item;
    }

    function paintSearched() {
      const described = describeSearched(state.answer ?? {});
      indexLine.textContent = described.indexLine ?? "";
      indexLine.hidden = described.indexLine === null;
      searchedFacts.replaceChildren(facts(described.facts));
      warnings.replaceChildren(...described.warnings.map((warning) => el("p", "operations-inline-warning", warning)));
    }

    function paintSpans() {
      if (state.listReadAt === null) return spans.replaceChildren();
      const parts = [`This list was read at ${new Date(state.listReadAt).toLocaleTimeString()} for ${spanText(state.listSpan)}; older pages keep that start.`];
      const same = state.countsSpan?.since === state.listSpan?.since;
      if (state.view === "failures" && state.countsSpan && !same) {
        parts.push(`The counts above were refreshed for ${spanText(state.countsSpan)}. Refresh reads the list for the same span.`);
      }
      spans.textContent = parts.join(" ");
    }

    function paintNewer() {
      if (state.gap) {
        newer.hidden = false;
        return newer.replaceChildren(el("span", "", "More rows arrived than one refresh holds. Read the newest rows again to see them all."),
                                     button("Refresh", search, { secondary: true }));
      }
      newer.hidden = state.newer.length === 0;
      if (newer.hidden) return newer.replaceChildren();
      const count = state.newer.length;
      newer.replaceChildren(el("span", "", `${count} newer ${count === 1 ? "row has" : "rows have"} arrived.`),
                            button("Show them", showNewer, { secondary: true }));
    }

    function paintRows() {
      rowsTitle.textContent = state.view === "failures" ? "Newest failures" : "Log rows";
      list.replaceChildren(headRow(), ...state.rows.map(rowNode));
      emptyNode.replaceChildren();
      if (state.rows.length === 0) {
        emptyNode.append(state.status === "loading"
          ? empty("Reading the logs", "The newest rows load first.")
          : state.status === "error" ? empty("The logs could not be read", "Press Refresh to try again.")
          : empty("No rows match", "Nothing matched in this span. Open What was searched to see what was read, or widen the span."));
      }
      olderButton.hidden = state.cursor === null && state.tie === null;
      olderButton.disabled = false;
      olderError.hidden = true;
      paintSearched();
      paintNewer();
      paintSpans();
    }

    function readFilters() {
      const time = (input) => (input.value ? new Date(input.value).getTime() : null);
      return { span: span.value, store: store.value, words: words.value, level: level.value, component: component.value,
               eventType: eventType.value, eventTypeExact: state.exactEvent !== null && eventType.value.trim() === state.exactEvent,
               failedOnly: failedOnly.checked, failureKind: kind.value,
               failureCode: code.value, taskId: task.value, fromMs: time(from), toMs: time(to) };
    }

    function search() {
      const action = view.value === "failures" ? "failures" : "records";
      let filters;
      try {
        filters = readFilters();
        buildLogsQuery(filters, { action });
      } catch (error) {
        if (!(error instanceof LogQueryError)) throw error;
        formError.textContent = error.message;
        formError.hidden = false;
        return;
      }
      formError.hidden = true;
      const mine = ++epoch;
      endOlderRead();
      Object.assign(state, { view: view.value, applied: filters, newer: [], gap: false, cursor: null, tie: null, rows: [],
                             answer: null, status: "loading", error: null, quietError: false, listSpan: null,
                             listReadAt: null, countsSpan: null });
      paintStatus();
      paintCounts(false);
      paintRows();
      lanes.run("rows", "Read the logs", (signal) => deps.operationsClient.searchLogs(filters, {
        action, limit: LOG_DASHBOARD_LIMITS.rows, signal
      }), (answer) => {
        if (mine !== epoch) return;
        const span = searchedSpan(answer);
        Object.assign(state, { answer, rows: newestFirst(answer.records), cursor: olderPageCursor(answer),
                               tie: action === "records" ? sameTimeRows(answer) : null, status: "ready",
                               updatedAt: Date.now(), listSpan: span, listReadAt: Date.now(), countsSpan: span });
        paintStatus();
        paintCounts(false);
        paintRows();
      });
    }

    function loadOlder() {
      if ((state.cursor === null && state.tie === null) || state.applied === null) return;
      const mine = olderEpoch = epoch;
      const filters = state.view === "failures" ? { ...state.applied, failedOnly: true } : state.applied;
      // Rows of one time the last page could not hold are read first, whole; then the page behind them. Every older
      // page keeps the start the list was read with (never "the last hour" again, which moves with the clock).
      const tie = state.tie;
      const options = tie ? { limit: LOG_DASHBOARD_LIMITS.maxRows, sinceNs: tie.sinceNs, untilNs: tie.untilNs }
        : { limit: LOG_DASHBOARD_LIMITS.rows, sinceNs: state.listSpan?.since ?? null, untilNs: state.cursor };
      olderButton.disabled = true;
      olderError.hidden = true;
      olderLanes.run("older", "Read older log rows", (signal) => deps.operationsClient.searchLogs(filters, {
        action: "records", ...options, signal
      }), (answer) => {
        if (mine !== epoch) return;
        const before = state.rows.length;
        state.rows = mergeOlderRows(state.rows, newestFirst(answer.records));
        list.append(...state.rows.slice(before).map(rowNode)); // Added below: the rows above stay where they are.
        if (tie) {
          state.tie = null;
        } else {
          state.cursor = olderPageCursor(answer);
          state.tie = sameTimeRows(answer);
        }
        olderButton.hidden = state.cursor === null && state.tie === null;
        olderButton.disabled = false;
        const described = describeSearched(answer);
        warnings.replaceChildren(...described.warnings.map((warning) => el("p", "operations-inline-warning", warning)));
      });
    }

    function showNewer() {
      state.rows = [...state.newer, ...state.rows];
      list.children[0].after(...state.newer.map(rowNode));
      state.newer = [];
      paintNewer();
    }

    async function quietRefresh() {
      // A view that never loaded is not painted over: Refresh reads it.
      if (!mounted || suspended || !auto.checked || state.applied === null || state.applied.span === "range"
          || state.status !== "ready" || state.answer === null) return;
      const mine = epoch;
      const action = state.view === "failures" ? "failures" : "records";
      await quietLanes.run("quiet", "Refresh the logs by itself", (signal) => deps.operationsClient.searchLogs(
        state.applied, { action, limit: LOG_DASHBOARD_LIMITS.rows, signal, poll: true }), (answer) => {  // poll1
        if (mine !== epoch) return;
        // A whole answer: its counts, its state and what it searched (its warnings), shown together.
        Object.assign(state, { answer, quietError: false, updatedAt: Date.now(), countsSpan: searchedSpan(answer) });
        if (action === "failures") paintCounts(true); // Counts change where they stand; new names go last.
        paintSearched();
        const offer = newerOffer(state.rows, state.newer, answer);
        state.newer = offer.rows;
        state.gap = offer.gap;
        paintNewer();
        paintSpans();
        paintStatus();
      });
    }
    const scheduler = new RecursivePollScheduler(quietRefresh, {
      intervalMs: LOG_DASHBOARD_LIMITS.refreshMs, maximumBackoffMs: 4 * LOG_DASHBOARD_LIMITS.refreshMs
    });

    function setFilter(name, value) {
      ({ failureKind: kind, failureCode: code, eventType, component })[name].value = value;
      if (name === "eventType") state.exactEvent = value; // A counted event type is that type exactly, never a prefix.
      search();
    }

    function clearFilters() {
      state.exactEvent = null;
      for (const input of [words, component, eventType, code, task]) input.value = "";
      level.value = "";
      kind.value = "";
      failedOnly.checked = false;
      search();
    }

    form.addEventListener("submit", (event) => { event.preventDefault(); search(); });
    view.addEventListener("change", search);
    span.addEventListener("change", () => { paintSpan(); paintStatus(); if (!fixedSpan()) search(); });
    store.addEventListener("change", search);
    auto.addEventListener("change", paintStatus);
    paintSpan();
    paintView();
    search();
    scheduler.start({ immediate: false });
    return {
      dispose() {
        mounted = false;
        epoch += 1;
        scheduler.dispose();
        lanes.dispose();
        olderLanes.dispose();
        quietLanes.dispose();
      },
      suspend() {
        if (!mounted || suspended) return;
        suspended = true;
        scheduler.suspend();
        lanes.suspend();
        olderLanes.suspend();
        quietLanes.suspend();
        olderButton.disabled = false; // An older read ended by hiding the page can be asked again.
        if (state.status === "loading") state.status = "paused";
        paintStatus();
      },
      resume() {
        if (!mounted || !suspended) return;
        suspended = false;
        lanes.resume();
        olderLanes.resume();
        quietLanes.resume();
        if (state.status === "paused") search();
        scheduler.resume({ immediate: state.status !== "loading" });
      },
      onProductState() {
        // The dashboard keeps its own clock: a shared state change never repaints the rows under the person's hand.
      }
    };
  };
}

function method(value, name, owner) {
  if (!value || typeof value[name] !== "function") throw new TypeError(`${owner} must expose ${name}()`);
}

export function createWorkOperationsWorkspaceRenderers(dependencies) {
  const deps = object(dependencies, "dependencies");
  if (typeof deps.panel !== "function") throw new TypeError("panel must be a function");
  if (deps.navigate !== undefined && deps.navigate !== null && typeof deps.navigate !== "function") throw new TypeError("navigate must be a function");
  if (deps.selectCapsule !== undefined && deps.selectCapsule !== null && typeof deps.selectCapsule !== "function") throw new TypeError("selectCapsule must be a function");
  if (deps.reportError !== undefined && typeof deps.reportError !== "function") throw new TypeError("reportError must be a function");
  method(deps.applicationClient, "invoke", "applicationClient");
  for (const name of ["readSupplemental", "readHostResources", "readLogs", "searchLogs"]) method(deps.operationsClient, name, "operationsClient");
  for (const name of ["firstRun", "state", "updates"]) method(deps.componentsClient, name, "componentsClient");
  method(deps.apiClient, "discover", "apiClient");
  for (const name of ["selfModel", "implementationStatus", "selfBuildStatus", "searchImplementation", "qualifiedSkills", "donorFeatureDispositions", "selfBuild"]) method(deps.governanceClient, name, "governanceClient");
  if (typeof deps.makeIdentity !== "function") throw new TypeError("makeIdentity must be a function");
  if (deps.notify !== undefined && typeof deps.notify !== "function") throw new TypeError("notify must be a function");
  const normalized = Object.freeze({ ...deps, navigate: deps.navigate ?? null, selectCapsule: deps.selectCapsule ?? null, reportError: deps.reportError ?? (() => {}), notify: deps.notify ?? (() => {}) });
  return Object.freeze({
    workers: workersRenderer(normalized),
    schedules: schedulesRenderer(normalized),
    history: historyRenderer(normalized),
    evaluate: evaluateRenderer(normalized),
    training: trainingRenderer(normalized),
    respond: respondRenderer(normalized),
    govern: governRenderer(normalized),
    logs: logsRenderer(normalized)
  });
}
