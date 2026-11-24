"""Refuse to publish a runtime image containing mutable downloaded model stores."""
from pathlib import Path
import argparse
import json

ROOTS = (
    'var/lib/agent-rocko/models',
    'var/lib/agent-rocko/content',
    'var/cache/agent-rocko/inference/vllm/huggingface',
    'var/cache/agent-rocko/component-packs',
    'var/lib/agent-rocko/component-pack-views',
)


def verify(root=Path('/')):
    populated = []
    for relative in ROOTS:
        path = root / relative
        if path.is_symlink():
            populated.append(relative + ' (link)')
        elif path.exists():
            # Empty directory scaffolding is harmless; any file/link is payload.
            for entry in path.rglob('*'):
                if entry.is_symlink() or not entry.is_dir():
                    populated.append(relative)
                    break
    if (root / 'var/lib/agent-rocko/model-storage.json').exists():
        populated.append('installed model-volume binding')
    if populated:
        raise ValueError('Runtime build contains model storage: ' + ', '.join(populated))
    return {'model_storage_excluded': True, 'checked_roots': list(ROOTS)}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    print(json.dumps(verify()))
