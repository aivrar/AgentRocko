"""One contained native-runtime assembly; invoked by the component authority."""
# ruff: noqa: E402 -- standalone contained worker establishes its installed import root.

from pathlib import Path
import json
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent_rocko.bounded_json import read_bounded_json
from agent_rocko.component_packs import validate_component_pack_lock
from agent_rocko.native_inference_runtime import assemble


if __name__ == "__main__":
    request = Path(sys.argv[1]).resolve(strict=True)
    lock = validate_component_pack_lock(
        read_bounded_json(request, max_bytes=4 * 1024**2)
    )
    print(json.dumps(assemble(request.parent, lock)), flush=True)
