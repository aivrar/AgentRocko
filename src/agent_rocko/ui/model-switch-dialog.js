"use strict";

import { isAccountModelProvider, loadedChatModel, modelLabel, reasoningLabel } from "./saved-chat-activity.js";

const BUDGET_SOURCES = {harness_setting: "harness setting", cli_setting: "CLI setting",
  endpoint_setting: "saved endpoint setting", loaded_per_sequence: "loaded per sequence",
  configured_per_sequence: "configured per sequence", lmstudio_per_prediction: "LM Studio per prediction", on_demand_setup: "saved on-demand setup"};

function accountLabel(provider, model, effort, suffix = "", displayName = "") {
  return `${displayName || modelLabel(model, provider)} · ${reasoningLabel(effort) || "Reasoning: Default"}${suffix}`;
}

// Select an existing route. Loading and SDK/credential setup keep their owners.
export function createModelSwitchDialog({ invoke, makeIdentity, reportError, onSelected=null }) {
  const el = (tag, text = "", css = "") => {
    const node = document.createElement(tag); node.textContent = text;
    if (css) node.className = css;
    return node;
  };
  let dialog = null, generation = 0, abort = null;
  const close = () => { generation++; abort?.abort(); abort = null; dialog?.remove(); dialog = null; };

  return {
    async open(capsuleId, name) {
      close();
      const version = generation;
      dialog = el("dialog", "", "model-switch-dialog");
      const title = el("h2", `Change ${name || capsuleId}’s model`);
      title.id = makeIdentity("model-switch-title"); dialog.setAttribute("aria-labelledby", title.id);
      const dismiss = el("button", "Close", "button secondary"); dismiss.type = "button";
      dismiss.setAttribute("aria-label", "Close model selection"); dismiss.addEventListener("click", close);
      const header = el("div", "", "creator-actions"); header.append(title, dismiss);
      const copy = el("p", "Choose a configured model for future work. Chat requests already started and workflow rounds already running keep their model. Later workflow rounds, including repairs, use the new selection. Keep reviewers independent of authors. No restart is needed. Token budgets come from the loaded instance or saved route; a provider may not report its limit. Budgets labelled as settings are Agent Rocko limits, not verified model maxima.");
      const label = el("label", "Model for next request", "creator-field");
      const signIns = el("p");
      signIns.hidden = true;
      const select = el("select", "", "creator-input"); select.setAttribute("aria-label", "Model for next request");
      label.append(select);
      const feedback = el("p", "Reading available connections…", "inline-notice"); feedback.setAttribute("role", "status");
      const refresh = el("button", "Refresh models", "button secondary"); refresh.type = "button";
      const save = el("button", "Use for next request", "button primary"); save.type = "button";
      const controls = el("div", "", "creator-actions"); controls.append(refresh, save);
      dialog.append(header, copy, signIns, label, feedback, controls,
        el("p", "Local models need a loaded connection or an enabled on-demand setup. Save one under Models > Load local or LM Studio > Load when needed. Provider access and capacity are checked when work starts."));
      dialog.addEventListener("cancel", event => { event.preventDefault(); close(); });
      document.body.append(dialog); dialog.showModal();
      let snapshot = null, pending = null, busy = false;
      const alive = () => version === generation && dialog?.isConnected;
      const selected = () => select.value || null;
      const tooSmall = () => (selected() ? snapshot?.routes.find(row => row.route_ref === selected())
        : snapshot?.default_chat_window)?.chat_window_message;
      function drawBusy() {
        select.disabled = busy || !snapshot;
        refresh.disabled = busy;
        save.disabled = busy || !snapshot || Boolean(tooSmall()) || selected() === snapshot.selected_route_ref;
        select.title = select.selectedOptions?.[0]?.title || "";
      }
      async function load() {
        if (busy) return;
        busy = true; drawBusy(); feedback.textContent = "Reading available connections…";
        abort = new AbortController();
        try {
          const query = new URLSearchParams({ action: "model_selection", capsule_id: capsuleId });
          const result = await invoke(`/orchestrators?${query}`, { method: "GET", signal: abort.signal });
          if (!alive()) return;
          if (result.capsule_id !== capsuleId || !Array.isArray(result.routes) ||
              !Number.isSafeInteger(result.graph_revision) || !Number.isSafeInteger(result.capsule_revision) ||
              typeof result.observed_at_ns !== "string" || !/^\d+$/.test(result.observed_at_ns)) {
            throw new Error("The model-selection response did not identify this agent and revision.");
          }
          snapshot = result; pending = null; select.replaceChildren();
          signIns.textContent = [...new Set(result.routes.map(row => row.shared_sign_in).filter(Boolean))].join(" ");
          signIns.hidden = !signIns.textContent;
          const chatRef = result.selected_route_ref || result.default_route_ref || "model-route:worker";
          const inheritedIsCurrent = capsuleId === "rocko" && !result.selected_route_ref
            && !result.routes.some(row => row.route_ref === chatRef);
          const loaded = loadedChatModel(result);
          const defaultAccount = loaded && isAccountModelProvider(loaded.providerId);
          const defaultInPool = defaultAccount && result.routes.some(row => row.route_ref === result.default_route_ref);
          const inherited = el("option", defaultInPool ? "Follow chat default" : defaultAccount
            ? accountLabel(loaded.providerId, loaded.observedModel, loaded.reasoningEffort,
              inheritedIsCurrent ? " (your chat model)" : capsuleId === "rocko" ? " (follow chat default)" : " (configured default)")
            : `Use configured default${result.default_model ? ` · ${result.default_model}` : ""}`);
          if (defaultAccount) inherited.title = `${loaded.providerId} · ${loaded.observedModel}`;
          const defaultHint = result.default_chat_window?.chat_window_message || result.default_chat_window?.chat_window_caution;
          if (defaultHint) inherited.textContent += " · " + defaultHint;
          inherited.value = ""; inherited.disabled = result.default_available === false; select.append(inherited);
          for (const row of result.routes) {
            if (typeof row.route_ref !== "string" || typeof row.model !== "string") throw new Error("Invalid configured model entry");
            const source = BUDGET_SOURCES[row.context_budget_source];
            const tokens = Number.isSafeInteger(row.context_tokens)
              ? ` · ${row.context_tokens.toLocaleString()} token budget${source ? ` (${source})` : ""}` : "";
            const effort = reasoningLabel(row.reasoning_effort);
            const account = isAccountModelProvider(row.provider_id);
            const suffix = capsuleId === "rocko" && row.route_ref === chatRef ? " (your chat model)" : "";
            const name = row.display_name || (row.model === "configured-default" ? "CLI default model" : row.model);
            const option = el("option", account ? accountLabel(row.provider_id, row.model, row.reasoning_effort, suffix, row.display_name)
              : `${name}${effort ? ` · ${effort}` : ""} · ${row.provider_id || row.transport || "connection"}${tokens}`);
            if (account) option.title = `${row.provider_id} · ${row.model} · ${row.route_ref}${tokens}`;
            if (account && row.account_access && row.account_access_at_ns > 0) {
              option.title += ` · ${row.account_access} · ${new Date(row.account_access_at_ns / 1e6).toLocaleString()}`;
            }
            if (row.last_call) option.textContent += " · " + row.last_call;
            if (row.list_note) option.textContent += " · " + row.list_note;
            if (row.recommended) option.textContent += " · Recommended for master";
            if (row.account_access) option.textContent += " · " + row.account_access;
            if (row.chat_window_message) { option.textContent += " · " + row.chat_window_message; option.disabled = true; }
            if (row.chat_window_caution) option.textContent += " · " + row.chat_window_caution;
            option.value = row.route_ref; select.append(option);
          }
          select.value = result.selected_route_ref || "";
          if (result.selected_route_ref && select.value !== result.selected_route_ref) {
            const missing = el("option", `Selected route unavailable · ${result.selected_route_ref}`);
            missing.value = result.selected_route_ref; missing.disabled = true; select.append(missing); select.value = missing.value;
          }
          feedback.textContent = result.existing_requests?.length
            ? `Existing work stays on ${result.existing_requests.map(row => row.model || "its original model").join(", ")}. This selection applies to future requests.`
            : "Ready. Changing the model preserves this agent’s saved work.";
        } catch (error) {
          if (!alive() || error?.name === "AbortError") return;
          snapshot = null; feedback.textContent = error.message || "Could not read model connections.";
          reportError("Read model selection", error);
        } finally { if (alive()) { busy = false; drawBusy(); } }
      }
      select.addEventListener("change", () => { pending = null; drawBusy(); });
      refresh.addEventListener("click", load);
      save.addEventListener("click", async () => {
        if (busy || !snapshot || tooSmall() || selected() === snapshot.selected_route_ref) return;
        pending ||= { action: "model_select", capsule_id: capsuleId, model_route_ref: selected(),
          expected_graph_revision: snapshot.graph_revision, expected_capsule_revision: snapshot.capsule_revision,
          observed_at_ns: snapshot.observed_at_ns, command_id: makeIdentity("model-select") };
        const request = pending;
        busy = true; drawBusy(); feedback.textContent = "Saving the model for future requests…";
        try {
          // A lost response retries this exact command, never a new effect ID.
          const result = await invoke("/orchestrators/actions", { method: "POST", body: request });
          if (!alive()) return;
          if (result.capsule_id !== capsuleId || result.requested_route_ref !== request.model_route_ref || result.restart_required !== false) {
            throw new Error("The model-selection receipt did not match this request. Refresh to check the saved selection.");
          }
          snapshot = { ...snapshot, selected_route_ref: result.selected_route_ref,
            graph_revision: result.graph_revision, capsule_revision: result.capsule_revision };
          pending = null;
          feedback.textContent = "Model selected for future work. Running requests and rounds keep their model; later rounds and new work use this selection. You can close this panel.";
          try { onSelected?.(result); } catch(error) { reportError("Refresh model selection",error); }
        } catch (error) {
          if (!alive()) return;
          feedback.textContent = `${error.message || "The selection could not be confirmed."} Refresh to check, or retry the same selection.`;
          reportError("Change agent model", error);
        } finally { if (alive()) { busy = false; drawBusy(); } }
      });
      await load();
    },
    dispose: close
  };
}
