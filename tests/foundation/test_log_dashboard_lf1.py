"""lf1 (Step 1 slice 4): the log dashboard's view model on real logs.read answers, under Node.

tests/fixtures/log_dashboard_lf1_answers.json holds answers the slice 3 service gave on a small test-made log (records
pages, failures with and without the guardian log, event types, a task search). What each test holds: the question
the page sends for its filters (and a filter the service would refuse is refused first, in plain words); every real
answer passes the page's check and a broken one does not; the counts become clickable lists that keep their places
on a quiet refresh; a row shows its failure's reason in its own columns; older pages join without a row twice and
without skipping one (a nanosecond time is beyond a JavaScript number: the page sends back the service's exact cursor
text and the span's exact start, and reads rows of one time whole when a page could not hold them); two identical
guardian rows stay two; newer rows are offered, not inserted, and a gap is said, never left silent; and what was
searched is said in words. Plus the page's wiring, by its text, and the dashboard mounted on a stand-in document: it
filters (a counted event type exactly), refreshes quietly with whole answers, pages without moving the list, ends an
older read on a new search, and shows a failed first read as failed.
"""
from pathlib import Path
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[2]
UI = ROOT / "src/agent_rocko/ui"
ANSWERS = ROOT / "tests/fixtures/log_dashboard_lf1_answers.json"

SCRIPT = r"""
  import assert from 'node:assert/strict';
  import { readFileSync } from 'node:fs';
  const vm = await import(process.argv[1]);
  const text = readFileSync(process.argv[2], 'utf8');
  const answers = JSON.parse(text);
  const query = (filters, options) => Object.fromEntries(
    [...new URLSearchParams(vm.buildLogsQuery(filters, options)).entries()].reduce((map, [key, value]) =>
      map.set(key, map.has(key) ? [].concat(map.get(key), value) : value), new Map()));

  // 1. The question for the filters.
  assert.deepEqual(query({}), { action: 'records', limit: '50', allow_partial: 'true', stores: 'main', last_minutes: '60' });
  assert.deepEqual(query({ span: '15m', store: 'both', words: ' rate limited ', level: 'ERROR', component: 'cli',
                           eventType: 'cli_job.run_ended', failedOnly: true, failureKind: 'clock',
                           failureCode: 'http_429', taskId: 'wf-9' }), {
    action: 'records', limit: '50', allow_partial: 'true', stores: ['main', 'guardian'], last_minutes: '15',
    contains: 'rate limited', level: 'ERROR', component: 'cli', event_type: 'cli_job.run_ended', failed: 'true',
    failure_kind: 'clock', failure_code: 'http_429', task_id: 'wf-9' });
  assert.equal(query({ eventType: 'cli_job.' }).event_type_prefix, 'cli_job.');
  assert.equal(query({ eventType: 'cli_job*' }).event_type_prefix, 'cli_job');
  const failures = query({ failedOnly: true, store: 'guardian' }, { action: 'failures', limit: 20 });
  assert.equal(failures.failed, undefined);  // The failures action reads failures only: never sent twice.
  assert.equal(failures.stores, 'guardian');
  const range = query({ span: 'range', fromMs: 1795199391002, toMs: 1795199391003 });  // Exact, past 2**53.
  assert.equal(range.since_ns, '1795199391002000000');
  assert.equal(range.until_ns, '1795199391003999999');
  assert.equal(range.last_minutes, undefined);
  assert.equal(query({}, { untilNs: '1795201857360241613' }).until_ns, '1795201857360241613');
  const keptStart = query({}, { sinceNs: '1795117896107682897', untilNs: '1795204294957584588' });
  assert.equal(keptStart.since_ns, '1795117896107682897');  // An older page keeps the list's start...
  assert.equal(keptStart.last_minutes, undefined);          // ...never "the last hour" again, which moves.
  assert.equal(query({ eventType: 'cli_job.', eventTypeExact: true }).event_type, 'cli_job.');  // Review (10).
  assert.equal(query({ eventType: 'cli_job.', eventTypeExact: true }).event_type_prefix, undefined);
  for (const [filters, options, words] of [
    [{ component: 'a b' }, {}, 'Component'], [{ eventType: 'bad type' }, {}, 'Event type'],
    [{ failureKind: 'weather' }, {}, 'failure kind'], [{ words: 'x'.repeat(257) }, {}, 'Words'],
    [{ span: 'range', fromMs: 5, toMs: 4 }, {}, 'start time'], [{ span: 'range', fromMs: null, toMs: 4 }, {}, 'Pick both'],
    [{ level: 'LOUD' }, {}, 'level'], [{ taskId: 'a\nb' }, {}, 'Task ID'], [{}, { untilNs: '12x' }, 'page position'],
    [{ store: 'reads' }, {}, 'which log'], [{}, { limit: 0 }, 'Rows per page'], [{}, { sinceNs: '1.5' }, "list's start"]]) {
    assert.throws(() => vm.buildLogsQuery(filters, options), (error) => error instanceof vm.LogQueryError
      && error.message.includes(words), JSON.stringify(filters));
  }

  // 2. Every real answer passes the check; a broken one is refused.
  for (const [name, answer] of Object.entries(answers)) {
    const action = name.startsWith('failures') ? 'failures' : name.startsWith('event_types') ? 'event_types' : 'records';
    assert.equal(vm.validateLogsAnswer(answer, action), answer, name);
  }
  const broken = structuredClone(answers.failures);
  delete broken.records[0].failure.code;
  assert.throws(() => vm.validateLogsAnswer(broken, 'failures'), /failure.code/);
  assert.throws(() => vm.validateLogsAnswer({ ...answers.records_page1, searched: null }, 'records'), /searched/);
  assert.throws(() => vm.validateLogsAnswer({ ...answers.failures, failures: { ...answers.failures.failures, total: -1 } }, 'failures'));
  assert.throws(() => vm.validateLogsAnswer({ ...answers.records_page1, next_until_ns_text: 1795204294957584588 }, 'records'), /next_until_ns_text/);

  // 3. The counts: one list per group, each name a filter; a quiet refresh keeps the places.
  const counts = answers.failures.failures;
  const groups = vm.failureCountGroups(counts);
  assert.deepEqual(groups.map((group) => [group.key, group.filter]), [['by_kind', 'failureKind'],
    ['by_code', 'failureCode'], ['by_event_type', 'eventType'], ['by_component', 'component']]);
  for (const group of groups) {
    assert.deepEqual(Object.fromEntries(group.entries.map((entry) => [entry.name, entry.count])), counts[group.key]);
    assert.ok(group.entries.every((entry) => entry.filterable));
  }
  const codes = groups[1].entries.map((entry) => entry.name);
  const reordered = { ...counts, by_code: { 'new.code': 9, ...Object.fromEntries(codes.slice(1).map((name) => [name, 5])) } };
  const kept = vm.failureCountGroups(reordered, groups)[1].entries;
  assert.deepEqual(kept.map((entry) => entry.name), [...codes, 'new.code']);  // Same places; the new name last.
  assert.equal(kept[0].count, 0);  // Gone from a list that was not cut: none now.
  const cut = vm.failureCountGroups({ ...reordered, more_by_code: true }, groups)[1].entries;
  assert.ok(!cut.some((entry) => entry.name === codes[0]));  // Not in a cut list: its count is not known.
  const none = vm.failureCountGroups({ ...counts, by_component: { '(none)': 2 } })[3].entries[0];
  assert.equal(none.filterable, false);

  // 4. A row shows its failure's reason in its own columns.
  const rows = vm.newestFirst(answers.failures.records).map(vm.logRowCells);
  assert.ok(rows.every((row) => row.kind && row.code));
  const limited = rows.find((row) => row.code === 'http_429');
  assert.equal(limited.reason, 'rate limited by the provider');
  assert.equal(limited.facts, 'HTTP status 429');
  const exited = answers.records_guardian.records.map(vm.logRowCells).find((row) => row.kind && row.component === 'guardian');
  assert.equal(exited.facts, 'exit code 3');
  assert.notEqual(exited.time, 'Unknown time');
  const plain = vm.logRowCells(answers.records_guardian.records.find((record) => !record.failure));
  assert.equal(plain.kind, '');

  // 5. Older pages (review 8): the cursor is the service's exact text, sent back unchanged; the next page, asked with
  // it and with the list's kept start, follows on with no row twice and none skipped.
  const exact = text.match(/"records_span_page1": \{[^]*?"next_until_ns_text": "(\d+)"/)[1];
  const cursor = vm.olderPageCursor(answers.records_span_page1);
  assert.equal(cursor, exact);
  assert.notEqual(String(answers.records_span_page1.next_until_ns), exact);  // The JSON number has lost digits.
  const span = vm.searchedSpan(answers.records_span_page1);
  assert.equal(span.since, answers.records_span_page1.searched.span_exact.since_ns);
  assert.deepEqual(answers.records_span_page2.searched.span_exact, { since_ns: span.since, until_ns: cursor });
  const first = vm.newestFirst(answers.records_span_page1.records);
  const joined = vm.mergeOlderRows(first, vm.newestFirst(answers.records_span_page2.records));
  assert.equal(new Set(joined.map(vm.logRowKey)).size, 6);
  assert.deepEqual(joined.map(vm.logRowKey), vm.newestFirst([...answers.records_page2.records, ...answers.records_page1.records]).map(vm.logRowKey));
  assert.equal(vm.olderPageCursor(answers.records_page1), answers.records_page1.next_until_ns_text);
  assert.equal(vm.olderPageCursor(answers.failures), null);  // All failures shown: no older page.
  // Older failures: from the oldest failure shown (kept in, so a row repeats once and is dropped), with records.
  assert.equal(vm.olderPageCursor(answers.failures_guardian), answers.failures_guardian.next_until_ns_text);
  const failureRows = vm.mergeOlderRows(vm.newestFirst(answers.failures_guardian.records),
                                        vm.newestFirst(answers.records_failed_page_on.records));
  assert.equal(new Set(failureRows.map(vm.logRowKey)).size, failureRows.length);
  assert.equal(failureRows.length, answers.failures_guardian.failures.total);
  // Rows of one time a page could not hold: read whole at that exact time, then the page behind them.
  assert.equal(answers.records_tie_page.same_time_rows_left, true);
  const tie = vm.sameTimeRows(answers.records_tie_page);
  assert.deepEqual(tie, { sinceNs: answers.records_tie_rows.searched.span_exact.since_ns,
                          untilNs: answers.records_tie_rows.searched.span_exact.until_ns });
  const tieRows = vm.mergeOlderRows(vm.newestFirst(answers.records_tie_page.records), vm.newestFirst(answers.records_tie_rows.records));
  assert.equal(tieRows.length, 4);  // All four rows of that time, none twice.
  assert.equal(vm.sameTimeRows(answers.records_page1), null);

  // Review (9): two real guardian rows alike in every field stay two, and match themselves in a later answer.
  const guardianRows = vm.newestFirst(answers.records_guardian.records).filter((record) => record.event_id === undefined);
  assert.equal(guardianRows.length, 4);
  assert.equal(new Set(guardianRows.map((record) => JSON.stringify(record))).size, 3);
  assert.equal(new Set(guardianRows.map(vm.logRowKey)).size, 4);
  const again = vm.newestFirst(structuredClone(answers.records_guardian.records));
  assert.equal(vm.mergeOlderRows(vm.newestFirst(answers.records_guardian.records), again).length, answers.records_guardian.records.length);
  assert.equal(vm.newerOffer(vm.newestFirst(answers.records_guardian.records), [], structuredClone(answers.records_guardian)).rows.length, 0);

  // 6. Newer rows are offered, never put in by themselves (review 3): bounded, and a gap is said.
  const older = vm.newestFirst(answers.records_page2.records);
  assert.deepEqual(vm.newerRows(older, vm.newestFirst(answers.records_page1.records)).map(vm.logRowKey),
                   vm.newestFirst(answers.records_page1.records).map(vm.logRowKey));
  assert.deepEqual(vm.newerOffer(first, [], answers.records_span_page1), { rows: [], gap: false });
  const gap = vm.newerOffer(older, [], answers.records_page1);  // No row in common, and older rows were left out.
  assert.deepEqual(gap, { rows: [], gap: true });
  const pending = Array.from({ length: 49 }, (_, index) => ({ event_id: `log-p${index}`, occurred_at_ns: 2e18 }));
  assert.equal(vm.newerOffer([], pending, { records: [{ event_id: 'log-x', occurred_at_ns: 3e18 }], has_more: false }).rows.length, 50);
  assert.equal(vm.newerOffer([], [...pending, pending[0]].map((row, index) => ({ ...row, event_id: `log-q${index}` })),
                             { records: [{ event_id: 'log-x', occurred_at_ns: 3e18 }], has_more: false }).gap, true);

  // Review (7): the Task ID goes to the debug report only when the rows show it is a request ID.
  assert.equal(vm.requestIdIn('wf-9', answers.records_task.records), null);
  assert.equal(vm.requestIdIn(' req-1 ', [{ correlation: { request_id: 'req-1' } }]), 'req-1');
  assert.match(vm.spanText(span), / to /);

  // 7. What was searched, in words.
  const told = vm.describeSearched(answers.records_guardian);
  const facts = Object.fromEntries(told.facts);
  assert.equal(facts['Read from'], 'The search index');
  assert.ok(facts['Guardian log covered'] && facts['App log covered']);
  assert.match(facts['Filters applied'], /last minutes: 60/);
  assert.ok(!told.warnings.some((line) => line.includes('Read log')));  // A log the page did not ask for.
  assert.ok(vm.describeSearched(answers.records_page1).facts.some(([label]) => label === 'More rows'));
  const troubled = vm.describeSearched({ ...answers.records_scan, state: 'partial', skipped_records: 2, omitted_for_size: 1,
    searched: { ...answers.records_scan.searched, cut_by_time: true,
                not_searched: { guardian: "the request's time ran out before the guardian log was read" } } });
  assert.equal(troubled.warnings.length, 4);
  assert.match(troubled.warnings.join(' '), /ran out of time.*Guardian log was not searched|Guardian log was not searched.*ran out of time/s);
  assert.equal(Object.fromEntries(troubled.facts)['Read from'], 'The log files, read directly');
  console.log('ok');
"""

# The dashboard itself on a minimal stand-in for the browser's document (no browser here): it mounts with the real
# answers; a count's button filters; a quiet refresh changes counts where they stand and offers a newer row without
# moving the list; an older page joins below the same row nodes; guardian rows show each; a bad filter makes no call.
MOUNT = r"""
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

class Node_ {
  constructor(tag) {
    Object.assign(this, { tagName: tag.toUpperCase(), children: [], parent: null, className: "", hidden: false,
                          dataset: {}, attributes: {}, listeners: {}, value: "", checked: false, disabled: false,
                          open: false, title: "", _text: "" });
  }
  get textContent() { return this._text + this.children.map((child) => child.textContent).join(""); }
  set textContent(value) { this._text = String(value); this.children = []; }
  get childElementCount() { return this.children.length; }
  get firstElementChild() { return this.children[0] ?? null; }
  append(...nodes) { for (const node of nodes) this._adopt(node, this.children.length); }
  _adopt(node, at) {
    if (typeof node === "string") { const text = new Node_("#text"); text._text = node; node = text; }
    node.remove();
    node.parent = this;
    this.children.splice(at, 0, node);
  }
  replaceChildren(...nodes) { for (const child of this.children) child.parent = null; this.children = []; this._text = ""; this.append(...nodes); }
  remove() { if (this.parent) { this.parent.children.splice(this.parent.children.indexOf(this), 1); this.parent = null; } }
  after(...nodes) { const parent = this.parent; let at = parent.children.indexOf(this) + 1; for (const node of nodes) parent._adopt(node, at++); }
  setAttribute(name, value) { this.attributes[name] = String(value); }
  getAttribute(name) { return this.attributes[name] ?? null; }
  addEventListener(type, handler) { (this.listeners[type] ??= []).push(handler); }
  removeEventListener() {}
  fire(type, event = {}) { for (const handler of this.listeners[type] ?? []) handler({ preventDefault() {}, ...event }); }
  querySelector(selector) { return this.all().find((node) => node.tagName === selector.toUpperCase()) ?? null; }
  all() { return this.children.flatMap((child) => [child, ...child.all()]); }
  find(predicate) { return this.all().filter(predicate); }
}
globalThis.document = { createElement: (tag) => new Node_(tag), hidden: false, addEventListener() {} };
globalThis.window = globalThis;
globalThis.addEventListener ??= () => {};
globalThis.navigator ??= {};

const [workUrl, answersPath] = process.argv.slice(1);
const answers = JSON.parse(readFileSync(answersPath, "utf8"));
const { createWorkOperationsWorkspaceRenderers } = await import(workUrl);
const target = new Node_("main");
const calls = [];
const reported = [];
let nextAnswer = null;
const operationsClient = {
  readSupplemental() {}, readHostResources() {}, readLogs() {},
  async searchLogs(filters, options) {
    calls.push({ filters, options });
    if (nextAnswer) { const answer = nextAnswer; nextAnswer = null; return typeof answer === "function" ? answer() : answer; }
    return options.action === "failures" ? answers.failures : options.untilNs ? answers.records_span_page2 : answers.records_span_page1;
  }
};
const renderers = createWorkOperationsWorkspaceRenderers({
  panel: () => target, operationsClient, applicationClient: { invoke() {} },
  componentsClient: { firstRun() {}, state() {}, updates() {} }, apiClient: { discover() {} },
  governanceClient: Object.fromEntries(["selfModel", "implementationStatus", "selfBuildStatus", "searchImplementation",
    "qualifiedSkills", "donorFeatureDispositions", "selfBuild"].map((name) => [name, () => {}])),
  makeIdentity: () => "id", reportError: (context, error) => reported.push([context, error])
});
const realSetTimeout = globalThis.setTimeout;
const timers = [];  // The dashboard's 30-second clock, run by hand here.
globalThis.setTimeout = (handler, delay, ...rest) => delay >= 20000 ? timers.push(handler) : realSetTimeout(handler, delay, ...rest);
const settle = () => new Promise((resolve) => realSetTimeout(resolve, 20));
const view = renderers.logs();
await settle();
assert.deepEqual(reported, []);
const text = () => target.textContent;
const rows = () => target.find((node) => node.className === "operations-log-table-row");
assert.equal(calls[0].options.action, "failures");
assert.match(text(), /6 failures, from/);
assert.equal(rows().length, answers.failures.records.length);
assert.match(rows()[0].textContent, /connection_reset/);           // Newest first, the reason on the row.
assert.match(text(), /rate limited by the provider · HTTP status 429/);
// A quiet refresh: counts change where they stand, a newer row is offered, the list does not move.
const countNames = () => target.find((node) => node.tagName === "BUTTON" && / · [0-9]+$/.test(node.textContent))
  .map((node) => node.textContent.replace(/ · [0-9]+$/, ""));
const namesBefore = countNames();
const firstFailure = rows()[0];
const fresh = structuredClone(answers.failures);
fresh.records.push({ ...structuredClone(fresh.records.at(-1)), event_id: "log-" + "f".repeat(32),
                     occurred_at_ns: fresh.records.at(-1).occurred_at_ns + 5e6 });
fresh.failures.total += 1;
fresh.failures.by_code = Object.fromEntries(Object.entries(fresh.failures.by_code).reverse());
fresh.failures.by_code.connection_reset += 1;
nextAnswer = fresh;
assert.equal(timers.length, 1);
await timers.shift()();
await settle();
assert.equal(calls.at(-1).options.action, "failures");
assert.equal(rows()[0], firstFailure);
assert.equal(rows().length, answers.failures.records.length);
assert.match(text(), /1 newer row has arrived/);
assert.match(text(), /7 failures, from/);
assert.deepEqual(countNames(), namesBefore);
assert.match(text(), /connection_reset · 2/);
target.find((node) => node.tagName === "BUTTON" && node.textContent === "Show them")[0].fire("click");
assert.equal(rows().length, answers.failures.records.length + 1);
assert.equal(rows()[1], firstFailure);
// Review (2): a quiet refresh is a whole answer: a refresh the time cut shows its lower counts as not complete.
const chip = target.find((node) => node.className.startsWith("status-chip"))[0];
assert.equal(chip.textContent, "Read");
const partial = structuredClone(fresh);
Object.assign(partial, { state: "partial", skipped_records: 0 });
partial.searched.cut_by_time = true;
partial.failures.total = 3;
nextAnswer = partial;
await timers.shift()();
await settle();
assert.match(text(), /3 failures, from .* Not complete: the search was cut short/);
assert.match(chip.textContent, /Partial answer/);
assert.match(text(), /The search ran out of time/);
// Review (10): a counted event type filters that type exactly, never as a prefix.
target.find((node) => node.tagName === "BUTTON" && node.textContent.startsWith("comfy.job_ended · "))[0].fire("click");
await settle();
assert.equal(calls.at(-1).filters.eventType, "comfy.job_ended");
assert.equal(calls.at(-1).filters.eventTypeExact, true);
// A count filters the list: the code's button sends failure_code.
const codeButton = target.find((node) => node.tagName === "BUTTON" && node.textContent.startsWith("http_429 · "))[0];
codeButton.fire("click");
await settle();
assert.equal(calls.at(-1).filters.failureCode, "http_429");
// Every log row, then an older page joined below without moving the rows above.
const show = target.find((node) => node.tagName === "SELECT")[0];
show.value = "records";
show.fire("change");
await settle();
assert.equal(calls.at(-1).options.action, "records");
const firstRow = rows()[0];
const older = target.find((node) => node.tagName === "BUTTON" && node.textContent === "Load older rows")[0];
assert.equal(older.hidden, false);
older.fire("click");
await settle();
assert.equal(calls.at(-1).options.untilNs, answers.records_span_page1.next_until_ns_text);  // Exact (review 8).
assert.equal(calls.at(-1).options.sinceNs, answers.records_span_page1.searched.span_exact.since_ns);  // Kept start.
assert.equal(rows()[0], firstRow);                                    // The same node: not repainted.
assert.equal(rows().length, answers.records_span_page1.records.length + answers.records_span_page2.records.length);
assert.match(text(), /This list was read at .* older pages keep that start/);
// Review (3): a fresh page with no row in common and older rows left out: a gap is said, a full read offered.
const fromAfar = structuredClone(answers.records_span_page1);
fromAfar.records = fromAfar.records.map((record, index) => ({ ...record, event_id: `log-far${index}`,
                                                              occurred_at_ns: record.occurred_at_ns + 6e10 }));
const shownBefore = rows().length;
nextAnswer = fromAfar;
await timers.shift()();
await settle();
assert.match(text(), /More rows arrived than one refresh holds/);
assert.ok(!target.find((node) => node.tagName === "BUTTON" && node.textContent === "Show them").length);
assert.equal(rows().length, shownBefore);
// Review (4): a new search ends an older read; its late error never marks the new view failed.
let failOld;
nextAnswer = () => new Promise((resolve, reject) => { failOld = reject; });
older.fire("click");
await settle();
const olderRead = calls.at(-1).options;
assert.ok(olderRead.untilNs);
const wordsInput = target.find((node) => node.tagName === "INPUT" && node.placeholder === "words to look for")[0];
wordsInput.value = "row";
target.find((node) => node.tagName === "FORM")[0].fire("submit");
await settle();
assert.equal(olderRead.signal.aborted, true);  // The new search ended the older read.
failOld(new Error("late"));
await settle();
assert.equal(chip.textContent, "Read");
assert.doesNotMatch(text(), /Older rows could not be read/);
assert.deepEqual(reported, []);
// Review (5): hiding the page during "Load older rows" leaves the button usable.
nextAnswer = () => new Promise(() => {});
older.fire("click");
await settle();
assert.equal(older.disabled, true);
view.suspend();
assert.equal(older.disabled, false);
view.resume();
await settle();
// The guardian log chosen: rows without an event ID are shown each.
const store = target.find((node) => node.tagName === "SELECT")[2];
store.value = "both";
nextAnswer = answers.records_guardian;
store.fire("change");
await settle();
assert.equal(rows().length, answers.records_guardian.records.length);
// A bad filter is refused on the page, with no call.
const before = calls.length;
const component = target.find((node) => node.tagName === "INPUT" && node.placeholder === "for example cli")[0];
component.value = "a b";
target.find((node) => node.tagName === "FORM")[0].fire("submit");
await settle();
assert.equal(calls.length, before);
assert.match(text(), /Component: use letters/);
view.dispose();
assert.deepEqual(reported, []);
// Review (6): a failed first read shows a failed view, and no quiet refresh paints over it.
timers.length = 0;
nextAnswer = () => Promise.reject(new Error("down"));
const failed = renderers.logs();
await settle();
assert.match(text(), /The logs could not be read/);
assert.doesNotMatch(text(), /Reading the logs/);
assert.equal(reported.length, 1);
const callsBefore = calls.length;
await timers.shift()();
await settle();
assert.equal(calls.length, callsBefore);
failed.dispose();
console.log("ok");
"""


def _node():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is needed to run the shipped UI view model")
    return node


def test_the_view_model_on_real_logs_read_answers():
    result = subprocess.run([_node(), "--input-type=module", "--eval", SCRIPT,
                             (UI / "operations-view-model.js").as_uri(), str(ANSWERS)],
                            capture_output=True, text=True, timeout=60)
    assert result.returncode == 0 and result.stdout.strip() == "ok", result.stderr[-4000:]


def test_the_page_mounts_the_dashboard_and_counts_recent_failures_from_the_failures_action():
    page = (UI / "app.js").read_text(encoding="utf-8")
    assert '["operations.investigate", workOperationsWorkspaceRenderers.logs],' in page
    assert '"govern", "logs"]);' in page
    assert "renderOperationsInvestigate" not in page  # The newest-50-rows view is gone.
    work = (UI / "work-operations-workspaces.js").read_text(encoding="utf-8")
    assert "logs: logsRenderer(normalized)" in work
    # poll2: Evaluate's and Respond's reload pass the timer's mark on (poll is true only for a timed snapshot's reload).
    assert 'searchLogs({ span: "24h", store: "main" }, { action: "failures", limit: 1, signal, poll })' in work
    assert 'searchLogs({ span: "24h", store: "main" }, { action: "failures", limit: 24, signal, poll })' in work  # Incidents.
    assert "readLogs({ limit: 50" not in work  # No count from the newest 50 rows any more.
    client = (UI / "operations-client.js").read_text(encoding="utf-8")
    assert "invoke(`/logs?${query}`" in client and "validateLogsAnswer(result, action)" in client


def test_the_dashboard_mounts_filters_refreshes_quietly_and_pages():
    result = subprocess.run([_node(), "--input-type=module", "--eval", MOUNT,
                             (UI / "work-operations-workspaces.js").as_uri(), str(ANSWERS)],
                            capture_output=True, text=True, timeout=60)
    assert result.returncode == 0 and result.stdout.strip() == "ok", result.stderr[-4000:]
