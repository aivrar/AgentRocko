"use strict";

export const CONSENSUS_SETTING_KEYS = Object.freeze({
  mode: "consensus.mode",
  width: "consensus.width",
  poolScope: "consensus.pool_scope",
  tieBreaker: "consensus.tie_breaker",
  rejectedRetention: "consensus.rejected_retention",
});

export const CONSENSUS_MODES = Object.freeze([
  { id: "off", label: "Off (Standard)", note: "1 head runs the turn as usual." },
  { id: "finder_skeptic", label: "Finder + Skeptic", note: "Finder drafts, adversarial Skeptic cross-examines; only the winner commits." },
  { id: "best_of_n", label: "Parallel Best-of-N", note: "N heads answer concurrently across pool slots; verifier/judge picks 1 winner." },
]);

export const CONSENSUS_WIDTHS = Object.freeze([
  { id: 2, label: "2 heads" },
  { id: 3, label: "3 heads" },
  { id: 4, label: "4 heads" },
]);

export const CONSENSUS_POOL_SCOPES = Object.freeze([
  { id: "any_pool", label: "Any pool route", note: "Use any eligible cloud or local route up to its slot capacity." },
  { id: "local_only", label: "Local only ($0)", note: "Stay on local endpoints (multi-slot parallel or single-slot sequential)." },
  { id: "diverse_families", label: "Diverse families", note: "Spread heads across distinct model families to break shared blind spots." },
]);

export const CONSENSUS_TIE_BREAKERS = Object.freeze([
  { id: "on_disagreement", label: "On disagreement" },
  { id: "always", label: "Always arbitrate" },
  { id: "none", label: "Never (majority/first)" },
]);

export const CONSENSUS_RETENTION_CHOICES = Object.freeze([
  { id: "receipt_only", label: "Receipt only (cleanest)", note: "Save only the accepted winner + tiny metadata tag; discard rejected text." },
  { id: "save_for_review", label: "Save rejected previews", note: "Attach bounded rejected previews in a collapsed drawer (never added to memory or archive)." },
]);

export const CONSENSUS_MESSAGE_OVERRIDES = Object.freeze([
  { id: "inherit", label: "Default (from Settings)" },
  { id: "off", label: "Off (1 head)" },
  { id: "finder_skeptic", label: "Finder + Skeptic (2 heads)" },
  { id: "best_of_2", label: "Parallel Best of 2" },
  { id: "best_of_3", label: "Parallel Best of 3" },
  { id: "best_of_4", label: "Parallel Best of 4" },
]);

export const DEFAULT_CONSENSUS_PREFS = Object.freeze({
  mode: "off",
  width: 2,
  poolScope: "any_pool",
  tieBreaker: "on_disagreement",
  rejectedRetention: "receipt_only",
});

const MODE_IDS = new Set(CONSENSUS_MODES.map((m) => m.id));
const WIDTH_IDS = new Set(CONSENSUS_WIDTHS.map((w) => w.id));
const POOL_IDS = new Set(CONSENSUS_POOL_SCOPES.map((p) => p.id));
const TIE_IDS = new Set(CONSENSUS_TIE_BREAKERS.map((t) => t.id));
const RETENTION_IDS = new Set(CONSENSUS_RETENTION_CHOICES.map((r) => r.id));
const OVERRIDE_IDS = new Set(CONSENSUS_MESSAGE_OVERRIDES.map((o) => o.id));

function pickString(value, allowed, fallback) {
  return typeof value === "string" && allowed.has(value) ? value : fallback;
}

function pickWidth(value, fallback) {
  const num = typeof value === "string" && /^\d+$/.test(value) ? Number(value) : value;
  return typeof num === "number" && WIDTH_IDS.has(num) ? num : fallback;
}

export function normalizeConsensusPrefs(raw = {}) {
  const src = raw && typeof raw === "object" ? raw : {};
  return Object.freeze({
    mode: pickString(src.mode, MODE_IDS, DEFAULT_CONSENSUS_PREFS.mode),
    width: pickWidth(src.width, DEFAULT_CONSENSUS_PREFS.width),
    poolScope: pickString(src.poolScope ?? src.pool_scope, POOL_IDS, DEFAULT_CONSENSUS_PREFS.poolScope),
    tieBreaker: pickString(src.tieBreaker ?? src.tie_breaker, TIE_IDS, DEFAULT_CONSENSUS_PREFS.tieBreaker),
    rejectedRetention: pickString(
      src.rejectedRetention ?? src.rejected_retention,
      RETENTION_IDS,
      DEFAULT_CONSENSUS_PREFS.rejectedRetention
    ),
  });
}

export function consensusSettingsFromSnapshot(snapshot) {
  if (!snapshot || !Array.isArray(snapshot.items)) {
    return DEFAULT_CONSENSUS_PREFS;
  }
  const byKey = new Map();
  for (const item of snapshot.items) {
    const key = item?.definition?.key ?? item?.key;
    if (typeof key === "string") {
      byKey.set(key, item.effective_value);
    }
  }
  return normalizeConsensusPrefs({
    mode: byKey.get(CONSENSUS_SETTING_KEYS.mode),
    width: byKey.get(CONSENSUS_SETTING_KEYS.width),
    poolScope: byKey.get(CONSENSUS_SETTING_KEYS.poolScope),
    tieBreaker: byKey.get(CONSENSUS_SETTING_KEYS.tieBreaker),
    rejectedRetention: byKey.get(CONSENSUS_SETTING_KEYS.rejectedRetention),
  });
}

export function validateConsensusOverride(value) {
  if (typeof value === "string" && OVERRIDE_IDS.has(value)) {
    return { ok: true, value, error: null };
  }
  return { ok: false, value: "inherit", error: "Unsupported per-message consensus choice." };
}

export function consensusRequestOverride(value) {
  const check = validateConsensusOverride(value);
  if (!check.ok || check.value === "inherit") return null;
  if (check.value === "off") return { mode: "off" };
  if (check.value === "finder_skeptic") return { mode: "finder_skeptic", width: 2 };
  if (check.value === "best_of_2") return { mode: "best_of_n", width: 2 };
  if (check.value === "best_of_3") return { mode: "best_of_n", width: 3 };
  if (check.value === "best_of_4") return { mode: "best_of_n", width: 4 };
  return null;
}

export function formatConsensusReceipt(receipt) {
  if (!receipt || typeof receipt !== "object") return null;
  const mode = receipt.mode === "finder_skeptic" ? "Finder + Skeptic" : "Best-of-" + (receipt.width ?? receipt.head_count ?? 2);
  const headCount = Number.isInteger(receipt.head_count) ? receipt.head_count : (Number(receipt.width) || 2);
  const agreeing = Number.isInteger(receipt.agreeing_heads) ? receipt.agreeing_heads : 1;
  const winner = typeof receipt.winner_head_id === "string" && receipt.winner_head_id ? receipt.winner_head_id : "head-1";
  const decision = typeof receipt.decision === "string" ? receipt.decision : "fallback";
  const agreedState = ["unanimous", "majority", "skeptic_upheld", "verifier"].includes(decision) ? "agreed" : "split";
  const rawLabel = `Multi-head · ${mode} · ${agreeing}/${headCount} · Winner: ${winner}`;
  const label = rawLabel.length > 88 ? rawLabel.slice(0, 87) + "…" : rawLabel;
  const models = Array.isArray(receipt.models_used) ? receipt.models_used.filter((m) => typeof m === "string").join(", ") : "";
  const titleParts = [
    `Mode: ${mode}`,
    `Decision: ${decision.replaceAll("_", " ")}`,
    `Winner: ${winner} (${receipt.winner_route_ref || "default"})`,
    `Rejected: ${Number.isInteger(receipt.rejected_count) ? receipt.rejected_count : 0}`,
  ];
  if (models) titleParts.push(`Models: ${models}`);
  if (receipt.sequential_fallback) titleParts.push("Single-slot local ran sequentially");
  return Object.freeze({
    label,
    title: titleParts.join(" | "),
    state: agreedState,
    winner,
    headCount,
    agreeingHeads: agreeing,
  });
}

export function consensusDrawerItems(receipt) {
  if (!receipt || typeof receipt !== "object") return [];
  if (receipt.rejected_retention !== "save_for_review") return [];
  if (!Array.isArray(receipt.rejected_drafts) || receipt.rejected_drafts.length === 0) return [];
  const items = [];
  for (const draft of receipt.rejected_drafts.slice(0, 4)) {
    if (!draft || typeof draft !== "object") continue;
    const head = typeof draft.head_id === "string" && draft.head_id ? draft.head_id : "head";
    const route = typeof draft.route_ref === "string" && draft.route_ref ? draft.route_ref : "pool";
    const preview = typeof draft.preview === "string" ? draft.preview.slice(0, 4000) : "";
    items.push(Object.freeze({ head, route, preview }));
  }
  return items;
}

export function createConsensusReceiptNode(receipt, createEl) {
  const formatted = formatConsensusReceipt(receipt);
  if (!formatted || typeof createEl !== "function") return null;
  const wrapper = createEl("div", "consensus-receipt-block");
  const pill = createEl("span", "consensus-pill", formatted.label);
  pill.dataset.state = formatted.state;
  pill.title = formatted.title;
  wrapper.append(pill);

  const rejected = consensusDrawerItems(receipt);
  if (rejected.length > 0) {
    const details = createEl("details", "consensus-drawer");
    details.append(createEl("summary", "", `Rejected drafts (${rejected.length}) — not saved to memory or archive`));
    for (const item of rejected) {
      details.append(
        createEl("strong", "consensus-drawer-head", `${item.head} · ${item.route}`),
        createEl("pre", "consensus-drawer-preview", item.preview)
      );
    }
    wrapper.append(details);
  }
  return wrapper;
}
