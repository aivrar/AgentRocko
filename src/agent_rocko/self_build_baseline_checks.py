"""Host-owned unittest entry point for the isolated original-code comparison."""
from __future__ import annotations

import importlib
import inspect
import json
from pathlib import Path
import sys
import traceback
import unittest


def _plain_test_functions(module_name, file_name):
    """Module-level no-argument test_ functions, as unittest cases (Source143). Propose accepts this pytest style."""
    module = sys.modules.get(module_name)
    cases = []
    for name, value in sorted(vars(module).items()) if module is not None else ():
        if (inspect.isclass(value) and name.startswith("Test") and value.__module__ == module_name
                and not issubclass(value, unittest.TestCase)):
            methods = sorted(key for key in vars(value) if key.startswith("test_"))
            if methods:  # A plain pytest-style class: unittest never collects it.
                raise ValueError(f"{file_name}: {name}.{methods[0]} is in a class that is not a unittest.TestCase; "
                                 "qualification runs tests with unittest, so subclass unittest.TestCase")
            continue
        if not name.startswith("test_") or not inspect.isfunction(value) or value.__module__ != module_name:
            continue
        if inspect.iscoroutinefunction(value) or inspect.isgeneratorfunction(value):
            # Called by unittest, either one returns without running its body: it would pass untested.
            raise ValueError(f"{file_name}: {name} is "
                             + ("async" if inspect.iscoroutinefunction(value) else "a generator")
                             + "; qualification runs tests with unittest, so write a plain test_ function or a "
                             "unittest.TestCase method")
        required = [parameter.name for parameter in inspect.signature(value).parameters.values()
                    if parameter.default is parameter.empty
                    and parameter.kind not in (parameter.VAR_POSITIONAL, parameter.VAR_KEYWORD)]
        if required:
            raise ValueError(f"{file_name}: {name} takes arguments ({', '.join(required)[:200]}); qualification runs "
                             "tests with unittest, so pytest fixtures are not available. Write a no-argument test_ "
                             "function or a unittest.TestCase method")
        cases.append(unittest.FunctionTestCase(value, description=f"{module_name}.{name}"))
    return cases


def _is_missing_base_symbol(exc: BaseException) -> bool:
    """OW9: true only when a newly added candidate test fails to import a candidate-added
    agent_rocko module or symbol on the unmodified base tree (not syntax/third-party bugs)."""
    if isinstance(exc, ModuleNotFoundError):
        name = getattr(exc, 'name', None) or ''
        return name == 'agent_rocko' or name.startswith('agent_rocko.')
    if isinstance(exc, ImportError):
        name = getattr(exc, 'name', None) or ''
        message = str(exc)
        if (
            (name == 'agent_rocko' or name.startswith('agent_rocko.'))
            and 'cannot import name' in message
            and 'partially initialized module' not in message
        ):
            return True
    if isinstance(exc, AttributeError):
        tb = traceback.extract_tb(exc.__traceback__)
        if tb and 'self_build_tests' in tb[-1].filename:
            msg = str(exc)
            if "module 'agent_rocko" in msg and 'has no attribute' in msg:
                return True
    return False


def _suite(root, names):
    suite = unittest.TestSuite()
    missing_symbol_failures = 0
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    for name in names:
        if (Path(name).name != name or not name.startswith('test_')
                or not name.endswith('.py') or not Path(name).stem.isidentifier()):
            raise ValueError('baseline requires direct test_*.py module names')
        loader = unittest.TestLoader()
        tests = loader.discover(str(root), pattern=name, top_level_dir=str(root))
        if not loader.errors:
            tests.addTests(_plain_test_functions(Path(name).stem, name))
        if loader.errors:
            try:
                importlib.import_module(Path(name).stem)
            except (ImportError, AttributeError) as exc:
                if _is_missing_base_symbol(exc):
                    print(
                        f"OW9 baseline: {name} imports candidate-added symbol on unmodified base ({exc}); "
                        "counting as baseline reproduction failure.",
                        file=sys.stderr,
                        flush=True,
                    )
                    missing_symbol_failures += 1
                    continue
            except Exception:
                pass
            raise ValueError('baseline regression could not be loaded: ' + name)
        if tests.countTestCases() < 1:
            raise ValueError('baseline regression could not be loaded: ' + name)
        suite.addTests(tests)
    return suite, missing_symbol_failures


def main(names):
    source = Path('/candidate/src')
    sys.path.insert(0, str(source))
    import agent_rocko
    if not list(agent_rocko.__path__) or any(
        not Path(path).resolve(strict=True).is_relative_to(source)
        for path in agent_rocko.__path__
    ):
        raise ValueError('baseline package resolved outside the original-code tree')
    suite, missing_symbol_failures = _suite(source / 'agent_rocko/self_build_tests', names)
    result = unittest.TextTestRunner(stream=sys.stderr, verbosity=2).run(suite)
    counts = dict(tests=result.testsRun + missing_symbol_failures,
                  failures=len(result.failures) + missing_symbol_failures,
                  errors=len(result.errors),
                  skipped=len(result.skipped), unexpected_successes=len(result.unexpectedSuccesses),
                  expected_failures=len(result.expectedFailures))
    valid = counts['tests'] > 0 and all(counts[k] == 0 for k in counts if k not in {'tests', 'failures'})
    outcome = ('regression_reproduced' if counts['failures'] else 'not_reproduced') if valid else 'invalid'
    print('ROCKO_BASELINE_RESULT=' + json.dumps(dict(schema_version=1, baseline=counts, outcome=outcome)), flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
