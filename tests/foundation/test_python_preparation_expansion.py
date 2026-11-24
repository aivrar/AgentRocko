import time
import zipfile

import pytest

from agent_rocko.python_release_preparation import runtime_expansion_metadata


@pytest.mark.parametrize('separate_directories',[False,True])
def test_large_wheel_uses_actual_directory_pressure_without_raising_the_ceiling(tmp_path,separate_directories):
    wheel=tmp_path/'large.whl'
    with zipfile.ZipFile(wheel,'w') as archive:
        for index in range(66000):
            name=f'package/entry{index}/module.py' if separate_directories else f'package/module{index}.py'
            archive.writestr(name,b'')
    if separate_directories:
        with pytest.raises(ValueError,match='file-count ceiling'):
            runtime_expansion_metadata([], [wheel], cancelled=lambda:False, deadline=time.monotonic()+15)
    else:
        size,bound=runtime_expansion_metadata([], [wheel], cancelled=lambda:False, deadline=time.monotonic()+15)
        assert size==0 and 66000<bound<=131072
