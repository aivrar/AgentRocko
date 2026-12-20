// Explicit, bounded support reports. Never copy prompts, tool arguments,
// raw provider responses, arbitrary exception prose or console objects.
const ID = /^[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}$/;
const incidents = [];
const INCIDENT_KEY = "agent-rocko.debug-incidents.v1";
function identity(value) { return typeof value === "string" && ID.test(value) ? value : null; }
function count(value) { return Number.isSafeInteger(value) && value >= 0 ? value : null; }
function instant(value) {
  return typeof value === "number" && Number.isFinite(value) ? new Date(value).toJSON()
    : typeof value === "string" && value.length <= 64 && Number.isFinite(Date.parse(value)) ? new Date(value).toJSON() : null;
}
export function errorIdentity(error) {
  return { code: identity(error?.code), request_id: identity(error?.requestId),
    http_status: Number.isInteger(error?.status) && error.status >= 0 && error.status <= 599 ? error.status : null,
    type: identity(error?.name) };
}
export function formatDebugError(error, fallback) {
  const message = typeof error?.message === "string" && error.message ? error.message : fallback;
  const info = errorIdentity(error);
  const details = [info.code, info.http_status ? `HTTP ${info.http_status}` : null,
    info.request_id ? `Request ${info.request_id}` : null].filter(Boolean);
  return `${message}${details.length ? ` (${details.join("; ")})` : ""}`;
}
function browserLocation(value) {
  let path = null;
  try { path = new URL(value?.filename).pathname; } catch { /* Unknown source. */ }
  return { file: /^\/ui\/[a-z0-9._-]+\.js$/.test(path ?? "") ? path : null,
    line: count(value?.lineno), column: count(value?.colno) };
}
export function rememberBrowserIncident(context, error, location = null) {
  if (error?.name === "AbortError") return;
  incidents.push({ observed_at: new Date().toISOString(), context: identity(context),
    ...errorIdentity(error), location: browserLocation(location) });
  if (incidents.length > 20) incidents.shift();
  try { globalThis.localStorage?.setItem(INCIDENT_KEY, JSON.stringify(incidents)); } catch { /* Storage can be disabled. */ }
}
try {
  const raw = globalThis.localStorage?.getItem(INCIDENT_KEY);
  const stored = raw && raw.length <= 32768 ? JSON.parse(raw) : [];
  if (Array.isArray(stored)) for (const value of stored.slice(-20)) incidents.push({
    observed_at: instant(value?.observed_at), context: identity(value?.context),
    ...errorIdentity({ name: value?.type, code: value?.code, status: value?.http_status, requestId: value?.request_id }),
    location: browserLocation({ filename: value?.location?.file ? `http://localhost${value.location.file}` : null,
      lineno: value?.location?.line, colno: value?.location?.column }),
  });
} catch { /* Invalid or unavailable local metadata does not prevent startup. */ }
if (typeof window !== "undefined") {
  window.addEventListener("error", (event) => rememberBrowserIncident("window.error", event.error, event));
  window.addEventListener("unhandledrejection", (event) => rememberBrowserIncident("window.rejection", event.reason));
}
function logMetadata(row) {
  const correlation = {};
  for (const key of ["request_id", "operation_id", "session_id", "capsule_id", "job_id", "capability_id"]) {
    if (identity(row?.correlation?.[key])) correlation[key] = row.correlation[key];
  }
  const exception = row?.details?.exception;
  return { event_id: identity(row?.event_id), occurred_at: instant(row?.occurred_at),
    event_type: identity(row?.event_type), component: identity(row?.component), level: identity(row?.level),
    outcome: identity(row?.outcome), correlation, error_code: identity(row?.details?.error_code),
    ended_code: identity(row?.details?.ended_code),
    exception: exception ? { type: identity(exception.type), cause_type: identity(exception.cause_type),
      frames: Array.isArray(exception.frames) ? exception.frames.slice(-24).map((frame) => ({
        file: typeof frame.file === "string" ? frame.file.replaceAll("\\", "/").split("/").slice(-3).join("/").slice(-512) : null,
        function: typeof frame.function === "string" && /^[A-Za-z_<>][A-Za-z0-9_.<>-]{0,127}$/.test(frame.function) ? frame.function : null,
        line: count(frame.line) })) : [],
      message_omitted: true } : null };
}
export async function buildDebugReport(client, { requestId = null, capsuleId = null, sessionId = null,
  status = null, steps = [], omittedCount = 0, savedPage = null, includeArchives = false } = {}) {
  const scope = { request_id: identity(requestId), capsule_id: identity(capsuleId), session_id: identity(sessionId) };
  const query = new URLSearchParams({ limit: "100", maximum_bytes: "262144", allow_partial: "true",
    include_archives: includeArchives ? "true" : "false" });
  if (scope.request_id) query.set("correlation", JSON.stringify({ request_id: scope.request_id }));
  const results = await Promise.allSettled([client.invoke("/system/health"), client.invoke(`/logs?${query}`)]);
  const health = results[0].status === "fulfilled" ? results[0].value : null;
  const logs = results[1].status === "fulfilled" ? results[1].value : null;
  const report = { schema_version: 1, kind: "agent-rocko-debug-summary", observed_at: new Date().toISOString(),
    timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
    scope, turn_status: identity(status),
    runtime: { build_id: identity(health?.identity?.build_id ?? health?.build_id),
      source_revision: identity(client.diagnosticSourceRevision), unavailable: health === null },
    steps: steps.slice(-96).map((row) => ({ sequence: count(row.sequence), kind: identity(row.kind),
      occurred_at: instant(row.observedAtMs ?? row.startedAtMs ?? (row.occurred_at_ns / 1e6)),
      name: identity(row.toolName ?? row.tool_name ?? row.label),
      status: identity(row.status), event_type: identity(row.event_type), event_hash: identity(row.event_hash) })),
    saved_page: savedPage ? { after_sequence: count(savedPage.after_sequence), next_sequence: count(savedPage.next_sequence),
      stream_sequence: count(savedPage.stream_sequence), has_more: typeof savedPage.has_more === "boolean" ? savedPage.has_more : null } : null,
    omitted_live_steps: Number.isSafeInteger(omittedCount) && omittedCount >= 0 ? omittedCount : 0,
    logs: Array.isArray(logs?.records) ? logs.records.slice(-100).map(logMetadata) : [],
    coverage: { log_limit: 100, log_retention_limited: true,
      operational_archives_requested: includeArchives === true,
      operational_archives_included: logs !== null && includeArchives === true,
      log_state: identity(logs?.state),
      log_cut_by_time: typeof logs?.searched?.cut_by_time === "boolean" ? logs.searched.cut_by_time : null,
      skipped_log_records: count(logs?.skipped_records),
      omitted_for_size: count(logs?.omitted_for_size), log_read_failed: logs === null,
      errors: results.map((r) => r.status === "rejected" ? errorIdentity(r.reason) : null),
      raw_content_included: false, cli_internal_steps_may_be_unavailable: true },
    browser_incidents: incidents.slice(),
  };
  return JSON.stringify(report, null, 2);
}
export function debugReportButton(client, context, { download = false } = {}) {
  const button = document.createElement("button");
  button.type = "button"; button.className = "button secondary";
  const label = download ? "Download debug report" : "Copy debug report";
  button.textContent = label;
  button.addEventListener("click", async () => {
    button.disabled = true; button.textContent = "Collecting report...";
    let url;
    try {
      const text = await buildDebugReport(client, context());
      if (download || !navigator.clipboard?.writeText) {
        url = URL.createObjectURL(new Blob([text], { type: "application/json" }));
        const link = document.createElement("a"); link.href = url;
        link.download = `agent-rocko-debug-${Date.now()}.json`; link.click();
        button.textContent = "Report downloaded";
      } else { await navigator.clipboard.writeText(text); button.textContent = "Report copied"; }
    } catch (error) { button.textContent = "Could not copy; use Download debug report"; rememberBrowserIncident("debug-report", error); }
    finally { if (url) setTimeout(() => URL.revokeObjectURL(url), 1000); button.disabled = false; }
  });
  return button;
}
