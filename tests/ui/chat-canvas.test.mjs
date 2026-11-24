import assert from "node:assert/strict";
import test from "node:test";
import { chatCanvasGeometry } from "../../src/agent_rocko/ui/chat-canvas.js";

test("the split always reserves a readable chat and Canvas at every eligible width", () => {
  for (let available = 0; available < 4000; available += 13) {
    for (const preference of [-100, 340, 440, 2000, NaN]) {
      const view = chatCanvasGeometry(available, preference);
      if (view.split) {
        assert.ok(view.width >= 340 && view.width <= 800);
        assert.ok(available - view.width - 10 >= 480);
      } else assert.ok(available < 850);
    }
  }
});

test("resize boundaries recover from invalid stored widths and narrow windows", () => {
  assert.equal(chatCanvasGeometry(1200, "invalid").width, 440);
  assert.equal(chatCanvasGeometry(1200, 99999).width, 710);
  assert.equal(chatCanvasGeometry(850, 700).width, 360);
  assert.equal(chatCanvasGeometry(849, 700).split, false);
  assert.equal(chatCanvasGeometry(1600, 700).width, 700);
});
