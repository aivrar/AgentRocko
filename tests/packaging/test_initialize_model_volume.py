import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location('initialize', Path(__file__).resolve().parents[2] /
                                             'packaging/linux/initialize_model_volume.py')
initialize = importlib.util.module_from_spec(spec)
spec.loader.exec_module(initialize)


def disk(path='/dev/sdc', size=1024**3, **overrides):
    return {'path': path, 'size': size, 'type': 'disk', 'fstype': None,
            'mountpoints': [None], 'maj:min': '8:32', **overrides}


def test_only_exact_new_unformatted_unmounted_disk_can_be_selected():
    before = [disk('/dev/sda', fstype='ext4', mountpoints=['/'])]
    assert initialize.new_empty_disk(before, [*before, disk()], 1024**3) == '/dev/sdc'


@pytest.mark.parametrize('altered', [
    disk(size=1024), disk(fstype='ext4'), disk(mountpoints=['/mnt']),
    disk(children=[disk('/dev/sdc1')]), disk(path='/dev/../sdc'), disk(type='part')])
def test_existing_partition_or_unexpected_device_never_formats(altered):
    with pytest.raises(ValueError, match='refusing format'):
        initialize.new_empty_disk([], [altered], 1024**3)


def test_concurrent_attachment_or_changed_old_disk_refuses():
    before = [disk('/dev/sda')]
    for after in ([*before, disk(), disk('/dev/sdd')], [disk('/dev/sda', size=12), disk()]):
        with pytest.raises(ValueError):
            initialize.new_empty_disk(before, after, 1024**3)
