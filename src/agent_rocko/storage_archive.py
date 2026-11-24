"""Exact external-store exclusions for the guardian's persistent-state archive.

This helper is embedded with its identity/runtime policy by the guardian, so
archive safety does not depend on the version in the installed Linux image.
"""
import json
from pathlib import Path
import subprocess

if 'MODEL_STORAGE_TARGETS' not in globals():
    from .runtime_storage import (MODEL_STORAGE_TARGETS, TARGETS, validate, validate_identity, require)
    from .source_tree_identity import _read


def archive_model_configuration(value):
    require(isinstance(value, dict) and set(value) == {
        'schema', 'volume_id', 'filesystem_uuid', 'roots'}, 'invalid model configuration for backup')
    validate_identity(value)
    roots = value['roots']
    require(isinstance(roots, list) and 1 <= len(roots) <= len(MODEL_STORAGE_TARGETS)
        and all(isinstance(key, str) and key in MODEL_STORAGE_TARGETS for key in roots)
        and len(set(roots)) == len(roots), 'invalid model root list for backup')
    return value


def archive_exclusions(*, model=None, runtime=None):
    excluded = []
    for kind, config, targets, validation in (
            ('model', model, MODEL_STORAGE_TARGETS, archive_model_configuration),
            ('runtime', runtime, TARGETS, validate)):
        if config is None:
            continue
        validation(config)
        for key in config['roots']:
            root = targets[key].lstrip('/')
            excluded.extend(('--exclude=' + root,
                '--exclude=' + root + '.pre-' + kind + '-volume-*'))
    return excluded


def persistent_archive_arguments(state=Path('/var/lib/agent-rocko')):
    configs = {}
    for kind in ('model', 'runtime'):
        pending = state / (kind + '-storage-migration.json')
        require(not pending.exists() and not pending.is_symlink(),
            'complete ' + kind + ' storage migration before replacing Linux')
        path = state / (kind + '-storage.json')
        configs[kind] = json.loads(_read(path, 16384)) if path.exists() or path.is_symlink() else None
    return ['tar', '--numeric-owner', '--one-file-system', *archive_exclusions(**configs),
        '-C', '/', '-cf', '-', 'var/lib/agent-rocko', 'var/cache/agent-rocko', 'var/log/agent-rocko']


def validate_archive_runtime_owner(expected, state=Path('/var/lib/agent-rocko')):
    path = state / 'runtime-storage.json'
    if not path.exists() and not path.is_symlink():
        require(expected == 'unconfigured', 'Windows runtime disk is configured but Linux ownership metadata is missing')
        return
    value = validate(json.loads(_read(path, 16384)))
    require(expected == value['volume_id'] + ':' + value['filesystem_uuid'],
        'Windows runtime disk and Linux backup ownership differ')


def archive_main():
    import os
    import sys
    require(sys.platform == 'linux' and os.geteuid() == 0 and sys.flags.isolated,
        'use the guardian with the installed isolated Linux interpreter')
    os.umask(0o077)
    validate_archive_runtime_owner(os.environ.get('AGENT_ROCKO_RUNTIME_ARCHIVE_IDENTITY'))
    arguments = persistent_archive_arguments()
    for name in ('/var/lib/agent-rocko', '/var/cache/agent-rocko', '/var/log/agent-rocko'):
        Path(name).mkdir(parents=True, exist_ok=True, mode=0o700)
    result = subprocess.run(arguments, check=False)
    raise SystemExit(result.returncode)


if __name__ == '__main__':
    archive_main()
