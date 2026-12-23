import test from "node:test";
import assert from "node:assert/strict";
import {
  DEFAULT_CONSENSUS_PREFS,
  normalizeConsensusPrefs,
  consensusSettingsFromSnapshot,
  validateConsensusOverride,
  consensusRequestOverride,
  formatConsensusReceipt,
  consensusDrawerItems,
  createConsensusReceiptNode,
} from "../../src/agent_rocko/ui/consensus-controls.js";

class FakeNode {
  constructor(tag, className = "", text = "") {
    this.tag = tag;
    this.className = className;
    this.textContent = text;
    this.children = [];
    this.dataset = {};
    this.title = "";
  }
  append(...kids) {
    this.children.push(...kids);
  }
}

function makeEl(tag, className = "", text = "") {
  return new FakeNode(tag, className, text);
}

test("consensusSettingsFromSnapshot parses server snapshot and falls back safely on malformed input", () => {
  assert.deepEqual(consensusSettingsFromSnapshot(null), DEFAULT_CONSENSUS_PREFS);
  assert.deepEqual(consensusSettingsFromSnapshot({ items: "bad" }), DEFAULT_CONSENSUS_PREFS);

  const hydrated = consensusSettingsFromSnapshot({
    items: [
      { definition: { key: "consensus.mode" }, effective_value: "best_of_n" },
      { definition: { key: "consensus.width" }, effective_value: 3 },
      { definition: { key: "consensus.pool_scope" }, effective_value: "diverse_families" },
      { definition: { key: "consensus.tie_breaker" }, effective_value: "always" },
      { definition: { key: "consensus.rejected_retention" }, effective_value: "save_for_review" },
    ],
  });
  assert.deepEqual(hydrated, {
    mode: "best_of_n",
    width: 3,
    poolScope: "diverse_families",
    tieBreaker: "always",
    rejectedRetention: "save_for_review",
  });

  const normalized = normalizeConsensusPrefs({ mode: "bogus", width: 99, poolScope: "invalid" });
  assert.deepEqual(normalized, DEFAULT_CONSENSUS_PREFS);
});

test("validateConsensusOverride and consensusRequestOverride produce exact wire payloads", () => {
  assert.equal(validateConsensusOverride("inherit").ok, true);
  assert.equal(consensusRequestOverride("inherit"), null);
  assert.equal(validateConsensusOverride("evil").ok, false);
  assert.equal(consensusRequestOverride("evil"), null);
  assert.deepEqual(consensusRequestOverride("off"), { mode: "off" });
  assert.deepEqual(consensusRequestOverride("finder_skeptic"), { mode: "finder_skeptic", width: 2 });
  assert.deepEqual(consensusRequestOverride("best_of_3"), { mode: "best_of_n", width: 3 });
  assert.deepEqual(consensusRequestOverride("best_of_4"), { mode: "best_of_n", width: 4 });
});

test("formatConsensusReceipt and createConsensusReceiptNode render plain text and gate rejected drawer", () => {
  assert.equal(formatConsensusReceipt(null), null);
  assert.equal(createConsensusReceiptNode(null, makeEl), null);

  const receiptOnly = {
    schema_version: 1,
    mode: "best_of_n",
    width: 3,
    head_count: 3,
    agreeing_heads: 3,
    winner_head_id: "head-1",
    winner_route_ref: "claude-sonnet-5-6",
    decision: "unanimous",
    rejected_count: 2,
    rejected_retention: "receipt_only",
    models_used: ["claude-sonnet-5-6"],
    rejected_drafts: [{ head_id: "head-2", route_ref: "sonnet", preview: "should not appear" }],
  };
  const nodeClean = createConsensusReceiptNode(receiptOnly, makeEl);
  assert.equal(nodeClean.children.length, 1);
  assert.equal(nodeClean.children[0].dataset.state, "agreed");
  assert.match(nodeClean.children[0].textContent, /Multi-head · Best-of-3 · 3\/3 · Winner: head-1/);
  assert.deepEqual(consensusDrawerItems(receiptOnly), []);

  const withDrawer = {
    ...receiptOnly,
    decision: "tie_breaker",
    agreeing_heads: 1,
    rejected_retention: "save_for_review",
    rejected_drafts: [{ head_id: "head-2", route_ref: "local.muse15", preview: "<script>alert(1)</script>" }],
  };
  const nodeWithDrawer = createConsensusReceiptNode(withDrawer, makeEl);
  assert.equal(nodeWithDrawer.children.length, 2);
  assert.equal(nodeWithDrawer.children[0].dataset.state, "split");
  const details = nodeWithDrawer.children[1];
  assert.equal(details.tag, "details");
  assert.match(details.children[0].textContent, /Rejected drafts \(1\)/);
  assert.equal(details.children[2].textContent, "<script>alert(1)</script>");
});
