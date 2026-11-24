# Retired Windows development venv

Date retired: 2026-08-27

The former top-level `E:\AgentRocko\.venv` was a Windows development and test
environment. It was never part of the Agent Rocko Linux runtime, was excluded
from every portable build, and was not active when the fresh distro was built
or qualified.

## Recorded environment

- Python: 3.13.11
- Former executable: `E:\AgentRocko\.venv\Scripts\python.exe`
- Base Python:
  `C:\Users\chris\AppData\Local\Programs\Python\Python313\python.exe`
- Approximate size: 59,210,341 bytes (56.47 MiB)
- Agent Rocko was installed editable from `E:\AgentRocko`.

Recorded packages:

```text
agent-rocko==0.1.0 (editable E:\AgentRocko)
attrs==26.1.0
colorama==0.4.6
iniconfig==2.3.0
jsonschema==4.26.0
jsonschema-specifications==2025.9.1
packaging==26.3
pip==25.3
pluggy==1.6.0
pytest==8.3.5
referencing==0.37.0
rpds-py==2026.6.3
ruff==0.15.21
setuptools==80.9.0
```

The directory was first moved intact to
`.recovery/retired-environments/windows-dev-venv-py313-20260827`. After this
package inventory was preserved and the user explicitly requested a clean
project directory, that retired copy was permanently deleted on 2026-08-27.
No `.venv` remains anywhere in the active or recovery project layout.

The environment is also reproducible from the system Python if needed:

```text
python -m venv .venv
.venv\Scripts\python -m pip install -e ".[test]"
```

The active development shell and closing test gate used the system Python, not
this retired environment. The portable Linux distro uses only its direct
`/usr/local/bin/python3.14` installation.
