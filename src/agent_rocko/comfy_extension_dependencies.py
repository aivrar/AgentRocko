"""Inspect declared extension requirements without importing extension code.

The running shared Python environment is observed, never repaired with pip.
Passing declared requirements is not an extension execution qualification.
"""
from __future__ import annotations

from collections import deque
import hashlib
from importlib import metadata
import json
import os
from pathlib import Path
import re
import shlex
import stat
import tomllib

from .comfy_extensions import ComfyExtensionError, _real

MAX_DECLARATION_BYTES = 128 * 1024
MAX_DECLARATION_FILES = 16
MAX_REQUIREMENTS = 2048
MAX_DISTRIBUTIONS = 512


def inspect_dependencies(root, *, extras=(), lookup=metadata.distribution,
                         environment=None, check_active=lambda: None):
    # packaging is already in AR's qualified foundation. Keep this optional
    # Comfy path lazy for minimal source-only installations.
    try:
        from packaging.markers import default_environment
        from packaging.requirements import InvalidRequirement, Requirement
        from packaging.specifiers import InvalidSpecifier, SpecifierSet
        from packaging.utils import canonicalize_name
        from packaging.version import InvalidVersion
    except ImportError as exc:
        raise ComfyExtensionError('The qualified Python requirements inspector is unavailable') from exc
    root = Path(root).absolute()
    if not stat.S_ISDIR(_real(root).st_mode):
        raise ComfyExtensionError('Select a directory extension to inspect its declarations')
    if not isinstance(extras, (list, tuple)) or len(extras) > 32 or any(
            not isinstance(value, str) or re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,63}', value) is None for value in extras):
        raise ComfyExtensionError('Choose up to 32 declared optional dependency groups')
    selected = tuple(sorted({canonicalize_name(value) for value in extras}))
    env = default_environment() if environment is None else dict(environment)
    declarations, raw_files, visiting, visited = {}, {}, set(), set()
    requirements, constraints, blockers, warnings = [], [], [], []
    available_extras = {}

    def problem(code, source, detail):
        if len(blockers) >= MAX_REQUIREMENTS:
            raise ComfyExtensionError('Extension declarations exceed their requirement limit')
        blockers.append({'code': code, 'source': source, 'detail': detail[:512]})

    def read(path):
        check_active()
        if not path.is_relative_to(root) or path == root:
            raise ComfyExtensionError('Requirement includes must stay inside the extension')
        relative = path.relative_to(root).as_posix()
        if relative in raw_files:
            return raw_files[relative]
        if len(raw_files) >= MAX_DECLARATION_FILES:
            raise ComfyExtensionError('Extension has too many declaration files')
        info = _real(path)
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_DECLARATION_BYTES:
            raise ComfyExtensionError('Requirement declaration must be a bounded regular file')
        flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_BINARY', 0)
        with os.fdopen(os.open(path, flags), 'rb') as stream:
            opened = os.fstat(stream.fileno())
            if (opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino):
                raise ComfyExtensionError('Requirement declaration changed while opening')
            raw = stream.read(MAX_DECLARATION_BYTES + 1)
        current = _real(path)
        if len(raw) > MAX_DECLARATION_BYTES or (info.st_ino, info.st_size, info.st_mtime_ns) != (current.st_ino, current.st_size, current.st_mtime_ns):
            raise ComfyExtensionError('Requirement declaration changed during review')
        try:
            text = raw.decode('utf-8-sig')
        except UnicodeError as exc:
            raise ComfyExtensionError('Requirement declarations must use UTF-8') from exc
        raw_files[relative] = text
        declarations[relative] = hashlib.sha256(raw).hexdigest()
        return text

    def append(text, source, constraint=False):
        if not isinstance(text, str) or not text or len(text) > 2048:
            problem('invalid_requirement', source, 'Requirement is not bounded text')
            return
        try:
            requirement = Requirement(text)
        except InvalidRequirement:
            problem('invalid_requirement', source, text)
            return
        if len(requirements) + len(constraints) >= MAX_REQUIREMENTS:
            raise ComfyExtensionError('Extension declarations exceed their requirement limit')
        (constraints if constraint else requirements).append((requirement, source))

    def read_requirements(path, constraint=False):
        key = (path, constraint)
        if key in visiting:
            raise ComfyExtensionError('Requirement files contain an include cycle')
        if key in visited:
            return
        visiting.add(key)
        try:
            text = read(path)
            source = path.relative_to(root).as_posix()
            # pip's basic continuation and trailing-comment form. Other pip
            # options are blockers, never silently executed or ignored.
            text = re.sub(r'\\\r?\n', '', text)
            for index, line in enumerate(text.splitlines(), 1):
                check_active()
                line = re.sub(r'\s+#.*$', '', line).strip()
                if not line or line.startswith('#'):
                    continue
                where = f'{source}:{index}'
                include = re.match(r'^(--requirement(?:=|\s+)|--constraint(?:=|\s+)|-r\s*|-c\s*)(.+)$', line)
                if include:
                    try:
                        names = shlex.split(include.group(2))
                    except ValueError:
                        names = []
                    if len(names) != 1:
                        problem('unsupported_include', where, line)
                        continue
                    name = names[0]
                    relative = Path(name)
                    if relative.is_absolute() or '\\' in name or ':' in name or any(part in {'', '.', '..'} for part in name.split('/')):
                        raise ComfyExtensionError('Requirement includes must stay inside the extension')
                    read_requirements(path.parent / relative,
                        constraint=constraint or include.group(1).startswith(('-c', '--constraint')))
                elif line.startswith('-'):
                    problem('unsupported_pip_option', where, line)
                else:
                    append(line, where, constraint)
            visited.add(key)
        finally:
            visiting.remove(key)

    requirement_file = root / 'requirements.txt'
    if requirement_file.exists() or requirement_file.is_symlink():
        read_requirements(requirement_file)
    project_file = root / 'pyproject.toml'
    if project_file.exists() or project_file.is_symlink():
        try:
            pyproject = tomllib.loads(read(project_file))
        except tomllib.TOMLDecodeError as exc:
            raise ComfyExtensionError('Extension pyproject.toml is invalid') from exc
        project = pyproject.get('project', {})
        if 'project' not in pyproject:
            tool = pyproject.get('tool')
            poetry = tool.get('poetry') if isinstance(tool, dict) else None
            if isinstance(poetry, dict) and poetry.get('dependencies'):
                problem('unsupported_poetry_dependencies', 'pyproject.toml:tool.poetry.dependencies',
                        'Poetry dependency declarations require qualification')
        if not isinstance(project, dict):
            raise ComfyExtensionError('Extension project declarations are invalid')
        dynamic = project.get('dynamic', [])
        if not isinstance(dynamic, list) or any(name in dynamic for name in ('dependencies', 'optional-dependencies')):
            problem('dynamic_dependencies', 'pyproject.toml', 'Dynamic dependency declarations require qualification')
        dependencies = project.get('dependencies', [])
        if not isinstance(dependencies, list):
            raise ComfyExtensionError('Project dependencies must be a list')
        for text in dependencies:
            append(text, 'pyproject.toml:project.dependencies')
        optional = project.get('optional-dependencies', {})
        if not isinstance(optional, dict) or len(optional) > 64:
            raise ComfyExtensionError('Project optional dependencies are invalid')
        for name, items in optional.items():
            if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,63}', name) or not isinstance(items, list):
                raise ComfyExtensionError('Project optional dependency group is invalid')
            normalized = canonicalize_name(name)
            if normalized in available_extras:
                raise ComfyExtensionError('Project optional dependency names collide')
            available_extras[normalized] = len(items)
            if normalized in selected:
                for text in items:
                    append(text, f'pyproject.toml:extra.{name}')
        python_requirement = project.get('requires-python')
        if python_requirement is not None:
            try:
                if not isinstance(python_requirement, str) or len(python_requirement) > 256:
                    raise InvalidSpecifier('invalid')
                compatible = SpecifierSet(python_requirement).contains(env['python_full_version'], prereleases=True)
            except (InvalidSpecifier, InvalidVersion, KeyError):
                compatible = False
            if not compatible:
                problem('python_version', 'pyproject.toml', str(python_requirement))
    for extra in selected:
        if extra not in available_extras:
            problem('unknown_extra', 'optional dependencies', extra)
    for script in ('install.py', 'setup.py', 'setup.cfg'):
        path = root / script
        if path.exists() or path.is_symlink():
            read(path)  # Only data, never imported or executed.
            warnings.append(f'{script} is present and will not be executed')
            if script == 'install.py' or not requirements:
                problem('installation_hook', script, 'Installation behavior needs qualification; no hook is executed')

    def applies(requirement, contexts):
        if requirement.marker is None:
            return True
        return any(requirement.marker.evaluate(environment={**env, 'extra': extra}) for extra in ('', *contexts))

    active_constraints = {}
    for requirement, source in constraints:
        if not applies(requirement, selected):
            continue
        if requirement.url or requirement.extras:
            problem('unsupported_constraint', source, str(requirement))
        else:
            active_constraints.setdefault(canonicalize_name(requirement.name), []).append((requirement, source))
    pending = deque((requirement, source, selected) for requirement, source in requirements)
    distributions, expanded, rows = {}, set(), []
    while pending:
        check_active()
        if len(rows) + len(pending) > MAX_REQUIREMENTS:
            raise ComfyExtensionError('Extension dependency graph exceeds its requirement limit')
        requirement, source, contexts = pending.popleft()
        if not applies(requirement, contexts):
            rows.append({'requirement': str(requirement), 'source': source, 'status': 'not_applicable'})
            continue
        name = canonicalize_name(requirement.name)
        if requirement.url:
            problem('direct_source', source, str(requirement))
            rows.append({'requirement': str(requirement), 'source': source, 'status': 'requires_qualification'})
            continue
        if name not in distributions:
            if len(distributions) >= MAX_DISTRIBUTIONS:
                raise ComfyExtensionError('Extension dependency graph has too many packages')
            try:
                distribution = lookup(name)
                version = distribution.version
                children = distribution.requires or []
                declared_python = distribution.metadata.get('Requires-Python')
                provided_extras = distribution.metadata.get_all('Provides-Extra') or []
                if not isinstance(version, str) or len(version) > 128 or not isinstance(children, list) or len(children) > MAX_REQUIREMENTS:
                    raise ValueError('invalid metadata')
                if any(not isinstance(child, str) or len(child) > 2048 for child in children):
                    raise ValueError('invalid dependency metadata')
                if declared_python is not None and (not isinstance(declared_python, str) or len(declared_python) > 256):
                    raise ValueError('invalid Python metadata')
                if len(provided_extras) > 64 or any(not isinstance(extra, str) or len(extra) > 64 for extra in provided_extras):
                    raise ValueError('invalid extra metadata')
                distributions[name] = (version, children, declared_python, sorted({canonicalize_name(extra) for extra in provided_extras}))
            except metadata.PackageNotFoundError:
                distributions[name] = (None, [], None, [])
            except (OSError, ValueError):
                problem('metadata_unavailable', name, 'Installed distribution metadata cannot be verified')
                distributions[name] = (None, [], None, [])
        version, children, declared_python, provided_extras = distributions[name]
        status = 'satisfied'
        if version is None:
            status = 'missing'
        else:
            try:
                if not requirement.specifier.contains(version, prereleases=True):
                    status = 'version_conflict'
                if declared_python is not None and not SpecifierSet(declared_python).contains(env['python_full_version'], prereleases=True):
                    status = 'python_version_conflict'
                if any(canonicalize_name(extra) not in provided_extras for extra in requirement.extras):
                    status = 'unknown_package_extra'
                for constraint, constraint_source in active_constraints.get(name, []):
                    if not constraint.specifier.contains(version, prereleases=True):
                        problem('constraint_conflict', constraint_source, f'{constraint}; installed {version}')
                        status = 'version_conflict'
            except (InvalidVersion, InvalidSpecifier):
                status = 'invalid_version'
        rows.append({'requirement': str(requirement), 'source': source, 'package': name,
                     'installed_version': version, 'status': status})
        if status != 'satisfied':
            problem(status, source, str(requirement))
        if version is None:
            continue
        key = (name, tuple(sorted(requirement.extras)))
        if key in expanded:
            continue
        expanded.add(key)
        for text in children:
            try:
                child = Requirement(text)
            except InvalidRequirement:
                problem('invalid_metadata_requirement', name, text)
            else:
                pending.append((child, name, tuple(requirement.extras)))
    identities = {name: {'version': version, 'requires_python': declared_python, 'provided_extras': provided_extras,
        'requires_sha256': hashlib.sha256(json.dumps(children, sort_keys=True).encode()).hexdigest()}
        for name, (version, children, declared_python, provided_extras) in sorted(distributions.items())}
    report = {'declarations': declarations, 'environment': env, 'selected_extras': list(selected),
              'available_extras': available_extras, 'requirements': rows, 'blockers': blockers,
              'warnings': warnings, 'distributions': identities,
              'declared_requirements_satisfied': not blockers, 'execution_qualified': False,
              'effects': {'installs_packages': False, 'runs_extension_code': False}}
    report['review_sha256'] = hashlib.sha256(json.dumps(report, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    return report
