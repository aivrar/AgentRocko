"use strict";
// Source283: the storage cleanup preview on the System page. Read only: it shows what a cleanup could free and
// changes nothing. The scan runs in the background on the server; this panel reads its status while it runs.
import {artifactSizeLabel} from "./ui-presentation.js";

export const RETENTION_PREVIEW_POLL_MS = 3000;
export const RETENTION_PREVIEW_MAX_POLLS = 400; // 20 minutes; the server's own deadline is 10.

function element(tagName, className = "", text = null) {
  const node = document.createElement(tagName);
  if (className) node.className = className;
  if (text !== null && text !== undefined) node.textContent = String(text);
  return node;
}

function sizeWords(item) {
  if (item.bytes === null || item.bytes === undefined) return "size not measured";
  return `${item.size_complete === false ? "at least " : ""}${artifactSizeLabel(item.bytes)}`;
}

function when(ms) {
  return new Date(ms).toLocaleString();
}

export function createRetentionPreviewPanel({ client, reportError = () => {}, setTimer = setTimeout, clearTimer = clearTimeout }) {
  const root = element("section", "settings-update-list");
  const body = element("div");
  const run = element("button", "button secondary", "Preview cleanup");
  run.type = "button";
  run.dataset.focusKey = "settings.system.retention-preview";
  root.append(element("h4", "", "Storage cleanup preview"),
    element("p", "settings-bounded-note", "Read only: this shows what a cleanup could free, and nothing is moved or deleted. A scan reads about 2 GB and can take several minutes on a slow disk; chats may be slower while it runs. The page stays usable."),
    run, body);
  let status = null, failure = null, timer = null, polls = 0, disposed = false, controller = null;

  function draw() {
    const rows = [];
    const activeRun = status?.running === true && !failure;
    run.disabled = activeRun;
    run.textContent = activeRun ? "Preview running…" : "Preview cleanup";
    if (failure) rows.push(element("p", "settings-bounded-note", failure));
    if (status?.running) rows.push(element("p", "", `Running since ${when(status.started_at_ms)}.`));
    const last = status?.last;
    if (status?.error) rows.push(element("p", "settings-bounded-note", last
      ? `The latest preview failed (${status.error}) at ${when(status.failed_at_ms)}. Nothing was changed. The result below is the previous one, from ${when(last.started_at_ms)}.`
      : `The latest preview failed (${status.error}). Nothing was changed.`));
    if (!last && !status?.running && status) rows.push(element("small", "", "Not run since Agent Rocko started."));
    if (last) {
      // storage1: lists a newer server adds; an older result has none of them.
      const unknown = last.not_recognised ?? [], leftovers = last.leftovers ?? [], loose = last.loose_files ?? [];
      const unread = [...last.not_read.map(item => item.folder), ...unknown.map(item => item.name)];
      rows.push(element("p", "", `${status.error ? "Previous run" : "Last run"} ${when(last.started_at_ms)} · took ${Math.round(last.seconds)} s · ${last.status === "complete" ? "complete" : "incomplete"}`));
      if (last.status === "complete") {
        const o = last.orphans;
        rows.push(element("p", "", `${o.count.toLocaleString()} saved evidence items (${artifactSizeLabel(o.bytes)}) are named by nothing that was read.`),
          element("small", "", o.scope === "partial"
            ? `An upper bound, not a delete list: ${unread.length} folders were not read (${unread.join(", ")}), and they may name some of these.`
            : "Every registered folder was read."));
      } else {
        rows.push(element("p", "settings-bounded-note", `No totals, because the preview did not finish: ${last.incomplete_reasons.join("; ")}.`));
      }
      if (last.copies.length) {
        rows.push(element("p", "", `${last.copies.length} old copies beside the stores · ${artifactSizeLabel(last.copies_bytes)}`));
        const list = element("ul");
        for (const copy of last.copies.slice(0, 40)) {
          list.append(element("li", "", `${copy.path} · ${artifactSizeLabel(copy.bytes)} · modified ${when(copy.modified_at_ms)}${copy.transaction ? ` · made by ${copy.transaction}` : ""}`));
        }
        rows.push(list, element("small", "", last.copies_note));
      }
      if (unknown.length) {
        // storage1: places no code of this version is known to write. Never opened; shown so nobody misses them.
        rows.push(element("p", "", `${unknown.length} not recognised · never opened`));
        const list = element("ul");
        for (const item of unknown) list.append(element("li", "", `${item.name} (${item.kind}) · ${sizeWords(item)} · ${item.what}`));
        rows.push(list);
      }
      if (leftovers.length) {
        rows.push(element("p", "", `${leftovers.length} left by old test runs`));
        const list = element("ul");
        for (const item of leftovers) list.append(element("li", "", `${item.name} · ${sizeWords(item)} · ${item.what}`));
        rows.push(list);
      }
      const skipped = element("details");
      skipped.append(element("summary", "", "What was not read"));
      for (const item of [...last.not_read, ...last.never_read]) skipped.append(element("p", "", `${item.folder}: ${item.reason || "not read"}`));
      rows.push(skipped);
      if ((last.folders ?? []).length || loose.length) {
        const places = element("details");
        places.append(element("summary", "", "What each folder is"));
        for (const item of last.folders ?? []) places.append(element("p", "", `${item.name}: ${item.what} · ${item.read} · trimmed by: ${item.trims}`));
        for (const item of loose) places.append(element("p", "", `${item.name} (file, ${artifactSizeLabel(item.bytes)}): ${item.what}`));
        rows.push(places);
      }
    }
    body.replaceChildren(...rows);
  }

  function read(start) {
    if (disposed) return;
    controller?.abort();
    const active = new AbortController();
    controller = active;
    client.retentionPreview({ start, signal: active.signal }).then((value) => {
      if (disposed || controller !== active) return;
      status = value; failure = null; draw();
      if (value.running && polls < RETENTION_PREVIEW_MAX_POLLS) {
        polls += 1;
        timer = setTimer(() => read(false), RETENTION_PREVIEW_POLL_MS);
      } else if (value.running) {
        failure = "Status is no longer refreshing. The preview may still be running; reopen this page to check.";
        draw();
      }
    }, (error) => {
      if (disposed || controller !== active || error?.name === "AbortError") return;
      failure = "The preview status could not be read. Refresh to try again.";
      reportError("settings.retention-preview", error);
      draw();
    });
  }

  run.addEventListener("click", () => { polls = 0; if (timer) clearTimer(timer); read(true); });
  read(false);
  return {
    element: root,
    dispose() { disposed = true; if (timer) clearTimer(timer); controller?.abort(); }
  };
}
