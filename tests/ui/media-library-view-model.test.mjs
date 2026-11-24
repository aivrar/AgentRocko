import assert from "node:assert/strict";
import test from "node:test";

import {
  commitMediaSearchQuery
} from "../../src/agent_rocko/ui/media-library-view-model.js";

test("Media Enter followed by unchanged change commits one redraw", () => {
  const mediaState = { query: "" };
  let redraws = 0;
  const commitSearch = (value) => {
    if (!commitMediaSearchQuery(mediaState, value)) return;
    redraws += 1;
  };

  commitSearch("qualifier-local-filter");
  commitSearch("qualifier-local-filter");

  assert.equal(mediaState.query, "qualifier-local-filter");
  assert.equal(redraws, 1);
});
