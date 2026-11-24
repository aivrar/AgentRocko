"""Build-time evidence, bound to the archive by artifact-manifest.json."""
import json
import importlib.util
from pathlib import Path
import sys

spec = importlib.util.spec_from_file_location('import_completeness', Path(__file__).with_name('import_completeness.py'))
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

if __name__ == '__main__':
    print(json.dumps(module.archive_tail(Path(sys.argv[1])), separators=(',', ':')))
