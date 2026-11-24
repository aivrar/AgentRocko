"""Load the canonical transferred VME core from ``src`` in source checkouts."""

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import sys


_SOURCE_PACKAGE = Path(__file__).resolve().parents[1] / "src" / "vme_core"
_SPEC = spec_from_file_location(
    __name__,
    _SOURCE_PACKAGE / "__init__.py",
    submodule_search_locations=[str(_SOURCE_PACKAGE)],
)
if _SPEC is None or _SPEC.loader is None:  # pragma: no cover
    raise ImportError("cannot load the canonical vme_core package")
_MODULE = module_from_spec(_SPEC)
sys.modules[__name__] = _MODULE
_SPEC.loader.exec_module(_MODULE)
