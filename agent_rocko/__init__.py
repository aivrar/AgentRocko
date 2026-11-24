"""Load the canonical ``src`` package when running from the repository root.

The shim deliberately loads the implementation under the public
``agent_rocko`` name. Importing it as ``src.agent_rocko`` would create two
copies of every contract class and make otherwise valid values fail
``isinstance`` checks depending on import order.
"""

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import sys


# An installed package wins: this checkout may hold code not yet installed, and inside the distro
# it sits across the slow file bridge. `stop.sh` starts here, so this decides what the stop runs.
_INSTALLED = (Path(sys.prefix) / "lib" / f"python{sys.version_info[0]}.{sys.version_info[1]}"
              / "site-packages" / "agent_rocko")
_SOURCE_PACKAGE = (_INSTALLED if (_INSTALLED / "__init__.py").is_file()
                   else Path(__file__).resolve().parents[1] / "src" / "agent_rocko")
_SPEC = spec_from_file_location(
    __name__,
    _SOURCE_PACKAGE / "__init__.py",
    submodule_search_locations=[str(_SOURCE_PACKAGE)],
)
if _SPEC is None or _SPEC.loader is None:  # pragma: no cover - import machinery failure
    raise ImportError("cannot load the canonical agent_rocko package")

_MODULE = module_from_spec(_SPEC)
sys.modules[__name__] = _MODULE
_SPEC.loader.exec_module(_MODULE)
