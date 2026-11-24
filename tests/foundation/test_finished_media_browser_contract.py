"""The real backend capability matrix must open in the browser client."""
import json
from pathlib import Path
import shutil
import subprocess

import pytest

from agent_rocko.finished_media_contracts import finished_media_capability_matrix


def test_current_finish_capabilities_are_accepted_by_browser_client():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required for the actual browser-client contract")
    root = Path(__file__).resolve().parents[2]
    script = """
      import {readFileSync} from 'node:fs';
      import {MediaProcessClient} from './src/agent_rocko/ui/media-process-client.js';
      const response = JSON.parse(readFileSync(0, 'utf8'));
      const client = new MediaProcessClient({invoke:async()=>response, stream:async()=>{throw Error('No stream expected');}});
      const result = await client.finishCapabilities();
      if (result.capability_matrix.loudness_normalization.perceptual_review !== false) throw Error('Truth lost');
      console.log('Current backend matrix accepted');
    """
    response = {
        "capability_matrix": dict(finished_media_capability_matrix()),
        "availability": {"available": False, "blockers": ["fixture_only"],
                         "ffmpeg": None, "ffprobe": None, "resource_governed": True},
    }
    result = subprocess.run(
        [node, "--input-type=module", "-e", script], cwd=root,
        input=json.dumps(response), text=True, capture_output=True, timeout=20,
    )
    assert result.returncode == 0, result.stderr
    assert "Current backend matrix accepted" in result.stdout
