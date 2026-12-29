import assert from "node:assert/strict";
import test from "node:test";

import {
  DEFAULT_DASHBOARD_PREFS,
  dashboardPreferencesFromSnapshot,
  resolveEffectiveDashboardLevel,
  resolveDashboardLayout,
  dashboardLevelBadgeLabel,
  applyDashboardLayoutToDocument
} from "../../src/agent_rocko/ui/dashboard-layout.js";
import { chatCanvasGeometry, clampStackedPercent } from "../../src/agent_rocko/ui/chat-canvas.js";

test("auto dashboard level adapts cleanly from narrow focus window to full desktop workbench", () => {
  assert.equal(resolveEffectiveDashboardLevel("auto", 860), "focus");
  assert.equal(resolveEffectiveDashboardLevel("auto", 1119), "focus");
  assert.equal(resolveEffectiveDashboardLevel("auto", 1200), "standard");
  assert.equal(resolveEffectiveDashboardLevel("auto", 1439), "standard");
  assert.equal(resolveEffectiveDashboardLevel("auto", 1440), "full");
  assert.equal(resolveEffectiveDashboardLevel("auto", 2560), "full");

  // Manual override wins at any width
  assert.equal(resolveEffectiveDashboardLevel("focus", 2560), "focus");
  assert.equal(resolveEffectiveDashboardLevel("full", 800), "full");
});

test("resolveDashboardLayout honors per-element visibility overrides on top of resolved level", () => {
  const focus = resolveDashboardLayout(DEFAULT_DASHBOARD_PREFS, 980);
  assert.equal(focus.effectiveLevel, "focus");
  assert.equal(focus.sidebarMode, "hidden");
  assert.equal(focus.workspaceHeaderMode, "hide");
  assert.equal(focus.secondaryTabsMode, "hide");
  assert.equal(focus.composerBarMode, "compact");
  assert.equal(dashboardLevelBadgeLabel(focus), "Auto \u00b7 Focus");

  // Explicit overrides keep secondary tabs visible & composer expanded even in Focus
  const custom = resolveDashboardLayout({
    dashboardLevel: "focus",
    showSidebar: "show",
    showWorkspaceHeader: "hide",
    showSecondaryTabs: "show",
    compactComposer: "expanded",
    canvasLayout: "stacked"
  }, 980);
  assert.equal(custom.sidebarMode, "shown");
  assert.equal(custom.workspaceHeaderMode, "hide");
  assert.equal(custom.secondaryTabsMode, "show");
  assert.equal(custom.composerBarMode, "expanded");
  assert.equal(custom.canvasLayout, "stacked");
  assert.equal(dashboardLevelBadgeLabel(custom), "Focus");

  const fakeDoc = { documentElement: { dataset: {} } };
  applyDashboardLayoutToDocument(fakeDoc, focus);
  assert.equal(fakeDoc.documentElement.dataset.dashboardLevel, "focus");
  assert.equal(fakeDoc.documentElement.dataset.hideSidebar, "true");
  assert.equal(fakeDoc.documentElement.dataset.composerBar, "compact");
});

test("dashboardPreferencesFromSnapshot hydrates canonical SettingsAuthority snapshots and flat fallbacks", () => {
  // Real SettingsAuthority snapshot shape: { definition: { key }, effective_value }
  const authorityPrefs = dashboardPreferencesFromSnapshot({
    items: [
      { definition: { key: "appearance.dashboard_level", value_type: "string" }, effective_value: "focus" },
      { definition: { key: "appearance.show_sidebar", value_type: "string" }, effective_value: "hide" },
      { definition: { key: "appearance.show_workspace_header", value_type: "string" }, effective_value: "hide" },
      { definition: { key: "appearance.show_secondary_tabs", value_type: "string" }, effective_value: "show" },
      { definition: { key: "appearance.compact_composer", value_type: "string" }, effective_value: "compact" },
      { definition: { key: "appearance.canvas_layout", value_type: "string" }, effective_value: "stacked" }
    ]
  });
  assert.equal(authorityPrefs.dashboardLevel, "focus");
  assert.equal(authorityPrefs.showSidebar, "hide");
  assert.equal(authorityPrefs.showWorkspaceHeader, "hide");
  assert.equal(authorityPrefs.showSecondaryTabs, "show");
  assert.equal(authorityPrefs.compactComposer, "compact");
  assert.equal(authorityPrefs.canvasLayout, "stacked");

  // Backward-compatible flat item fallback
  const flatPrefs = dashboardPreferencesFromSnapshot({
    items: [
      { key: "appearance.dashboard_level", effective_value: "full" },
      { key: "appearance.canvas_layout", effective_value: "balanced" }
    ]
  });
  assert.equal(flatPrefs.dashboardLevel, "full");
  assert.equal(flatPrefs.canvasLayout, "balanced");

  // Invalid values fail closed to defaults
  const safe = dashboardPreferencesFromSnapshot({
    items: [{ definition: { key: "appearance.dashboard_level" }, effective_value: "bogus" }]
  });
  assert.deepEqual(safe, DEFAULT_DASHBOARD_PREFS);
});

test("chatCanvasGeometry supports Canvas-first 70/30, Stacked top/bottom, and Full pane without breaking Balanced", () => {
  // Canvas-first 70/30 removes the 800px cap and slims Chat to a 280px rail
  const wide = chatCanvasGeometry(1600, null, "canvas_focus");
  assert.equal(wide.split, true);
  assert.equal(wide.minChat, 280);
  assert.ok(wide.width > 1000 && wide.maximum === 1310);

  // Even a medium 800px window splits cleanly in Canvas-first mode
  const med = chatCanvasGeometry(800, null, "canvas_focus");
  assert.equal(med.split, true);
  assert.ok(med.width >= 480 && 800 - med.width - 10 >= 280);

  // Stacked top/bottom works at narrow widths
  const stacked = chatCanvasGeometry(600, null, "stacked");
  assert.equal(stacked.stacked, true);
  assert.equal(stacked.split, false);
  assert.equal(clampStackedPercent(95), 75);
  assert.equal(clampStackedPercent(10), 32);

  // Full pane mode
  const full = chatCanvasGeometry(1200, null, "full");
  assert.equal(full.full, true);
  assert.equal(full.split, false);
});
