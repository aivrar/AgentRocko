// Pure dashboard exposure levels (Auto / Focus / Standard / Full) and granular visibility overrides.
// Shared by app.js, Appearance settings, and Master Rocko settings parity (appearance.*).

export const DASHBOARD_LEVELS = Object.freeze([
  Object.freeze({ id: "auto", label: "Auto", note: "Focus in small windows, Full Workbench on wide monitors" }),
  Object.freeze({ id: "focus", label: "Focus", note: "Chat + Canvas/Browser only with compact permission pill" }),
  Object.freeze({ id: "standard", label: "Standard", note: "Slim header and icon rail with core tabs" }),
  Object.freeze({ id: "full", label: "Full Workbench", note: "All navigation, headers, tabs, and manual controls exposed" })
]);

export const VISIBILITY_CHOICES = Object.freeze([
  Object.freeze({ id: "auto", label: "Auto" }),
  Object.freeze({ id: "show", label: "Show" }),
  Object.freeze({ id: "hide", label: "Hide" })
]);

export const COMPOSER_BAR_CHOICES = Object.freeze([
  Object.freeze({ id: "auto", label: "Auto" }),
  Object.freeze({ id: "compact", label: "Compact pill" }),
  Object.freeze({ id: "expanded", label: "Always expanded" })
]);

export const CANVAS_LAYOUT_CHOICES = Object.freeze([
  Object.freeze({ id: "canvas_focus", label: "Canvas 70/30", shortLabel: "70/30" }),
  Object.freeze({ id: "balanced", label: "Balanced 50/50", shortLabel: "50/50" }),
  Object.freeze({ id: "stacked", label: "Stacked (Top/Bottom)", shortLabel: "Stack" }),
  Object.freeze({ id: "full", label: "Full Canvas", shortLabel: "Full" })
]);

export const DEFAULT_DASHBOARD_PREFS = Object.freeze({
  dashboardLevel: "auto",
  showSidebar: "auto",
  showWorkspaceHeader: "auto",
  showSecondaryTabs: "auto",
  compactComposer: "auto",
  canvasLayout: "canvas_focus"
});

export const BREAKPOINTS = Object.freeze({
  focusMaxWidth: 1119,
  standardMaxWidth: 1439
});

const VALID_LEVELS = new Set(["auto", "focus", "standard", "full"]);
const VALID_VISIBILITY = new Set(["auto", "show", "hide"]);
const VALID_COMPOSER = new Set(["auto", "compact", "expanded"]);
const VALID_CANVAS_LAYOUT = new Set(["canvas_focus", "balanced", "stacked", "full"]);

function pick(value, allowed, fallback) {
  return typeof value === "string" && allowed.has(value) ? value : fallback;
}

export function normalizeDashboardPrefs(raw = {}) {
  const src = raw && typeof raw === "object" ? raw : {};
  return Object.freeze({
    dashboardLevel: pick(src.dashboardLevel, VALID_LEVELS, DEFAULT_DASHBOARD_PREFS.dashboardLevel),
    showSidebar: pick(src.showSidebar, VALID_VISIBILITY, DEFAULT_DASHBOARD_PREFS.showSidebar),
    showWorkspaceHeader: pick(src.showWorkspaceHeader, VALID_VISIBILITY, DEFAULT_DASHBOARD_PREFS.showWorkspaceHeader),
    showSecondaryTabs: pick(src.showSecondaryTabs, VALID_VISIBILITY, DEFAULT_DASHBOARD_PREFS.showSecondaryTabs),
    compactComposer: pick(src.compactComposer, VALID_COMPOSER, DEFAULT_DASHBOARD_PREFS.compactComposer),
    canvasLayout: pick(src.canvasLayout, VALID_CANVAS_LAYOUT, DEFAULT_DASHBOARD_PREFS.canvasLayout)
  });
}

export function dashboardPreferencesFromSnapshot(snapshot) {
  const items = Array.isArray(snapshot?.items) ? snapshot.items : [];
  const byKey = new Map();
  for (const item of items) {
    const key = item?.definition?.key ?? item?.key;
    if (typeof key === "string") byKey.set(key, item.effective_value);
  }
  return normalizeDashboardPrefs({
    dashboardLevel: byKey.get("appearance.dashboard_level"),
    showSidebar: byKey.get("appearance.show_sidebar"),
    showWorkspaceHeader: byKey.get("appearance.show_workspace_header"),
    showSecondaryTabs: byKey.get("appearance.show_secondary_tabs"),
    compactComposer: byKey.get("appearance.compact_composer"),
    canvasLayout: byKey.get("appearance.canvas_layout")
  });
}

export function resolveEffectiveDashboardLevel(dashboardLevel, viewportWidth) {
  const level = pick(dashboardLevel, VALID_LEVELS, "auto");
  if (level !== "auto") return level;
  const width = Number(viewportWidth);
  if (!Number.isFinite(width) || width <= 0) return "full";
  if (width <= BREAKPOINTS.focusMaxWidth) return "focus";
  if (width <= BREAKPOINTS.standardMaxWidth) return "standard";
  return "full";
}

export function resolveDashboardLayout(rawPrefs, viewportWidth) {
  const prefs = normalizeDashboardPrefs(rawPrefs);
  const effectiveLevel = resolveEffectiveDashboardLevel(prefs.dashboardLevel, viewportWidth);

  let sidebarMode;
  if (prefs.showSidebar === "hide") sidebarMode = "hidden";
  else if (prefs.showSidebar === "show") sidebarMode = "shown";
  else sidebarMode = effectiveLevel === "focus" ? "hidden" : effectiveLevel === "standard" ? "collapsed" : "shown";

  let workspaceHeaderMode;
  if (prefs.showWorkspaceHeader === "hide") workspaceHeaderMode = "hide";
  else if (prefs.showWorkspaceHeader === "show") workspaceHeaderMode = "show";
  else workspaceHeaderMode = effectiveLevel === "focus" ? "hide" : effectiveLevel === "standard" ? "compact" : "show";

  let secondaryTabsMode;
  if (prefs.showSecondaryTabs === "hide") secondaryTabsMode = "hide";
  else if (prefs.showSecondaryTabs === "show") secondaryTabsMode = "show";
  else secondaryTabsMode = effectiveLevel === "focus" ? "hide" : "show";

  let composerBarMode;
  if (prefs.compactComposer === "compact") composerBarMode = "compact";
  else if (prefs.compactComposer === "expanded") composerBarMode = "expanded";
  else composerBarMode = effectiveLevel === "full" ? "expanded" : "compact";

  return Object.freeze({
    configuredLevel: prefs.dashboardLevel,
    effectiveLevel,
    sidebarMode,
    workspaceHeaderMode,
    secondaryTabsMode,
    composerBarMode,
    canvasLayout: prefs.canvasLayout
  });
}

export function dashboardLevelBadgeLabel(resolved) {
  const names = { focus: "Focus", standard: "Standard", full: "Full" };
  const active = names[resolved.effectiveLevel] || "Full";
  return resolved.configuredLevel === "auto" ? `Auto · ${active}` : active;
}

export function applyDashboardLayoutToDocument(documentRef, resolved) {
  const root = documentRef?.documentElement;
  if (!root || !root.dataset) return;
  root.dataset.dashboardMode = resolved.configuredLevel;
  root.dataset.dashboardLevel = resolved.effectiveLevel;
  root.dataset.hideSidebar = resolved.sidebarMode === "hidden" ? "true" : "false";
  root.dataset.workspaceHeader = resolved.workspaceHeaderMode;
  root.dataset.secondaryTabs = resolved.secondaryTabsMode;
  root.dataset.composerBar = resolved.composerBarMode;
}
