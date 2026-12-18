"""Bounded cgroup-v1/v2 allocation ceilings, including current ancestor usage."""
from pathlib import Path, PurePosixPath
import os
import re


_MAX_MOUNTINFO_CHARS = 4 * 1024 * 1024


def _read(path, limit=16384, *, optional=False):
    try:
        with path.open(encoding="utf-8", errors="surrogateescape") as stream:
            value = stream.read(limit+1)
    except FileNotFoundError:
        if optional:
            return None
        raise
    if len(value) > limit:
        raise RuntimeError("cgroup observation exceeds its bound")
    return value.strip()


def _membership(proc_root):
    rows = _read(proc_root/'self/cgroup').splitlines()
    unified = [line[3:] for line in rows if line.startswith('0::')]
    if len(unified) > 1:
        raise RuntimeError("Ambiguous cgroup membership")
    if not unified:
        return None
    return _absolute(unified[0])


def _absolute(value):
    if not value.startswith('/') or any(part in {'.', '..'} for part in value.split('/')) or '\x00' in value:
        raise RuntimeError("Invalid cgroup path")
    return PurePosixPath(value)


def _unescape(value):
    return re.sub(r'\\([0-7]{3})', lambda match: chr(int(match[1], 8)), value)


def _integer(value):
    if value is None or not value.isascii() or not value.isdecimal() or len(value) > 19:
        raise RuntimeError("Invalid cgroup memory counter")
    return int(value)


def _legacy_memberships(proc_root):
    result = {}
    for row in _read(proc_root/'self/cgroup').splitlines():
        fields = row.split(':', 2)
        if len(fields) != 3:
            raise RuntimeError("Invalid cgroup membership")
        for controller in {'memory', 'cpu'} & set(fields[1].split(',')):
            if controller in result:
                raise RuntimeError("Ambiguous legacy cgroup membership")
            result[controller] = _absolute(fields[2])
    return result


def _legacy_limits(proc_root, memberships, cpu):
    memory, checked = [], 0
    mount_rows = _read(proc_root/'self/mountinfo', _MAX_MOUNTINFO_CHARS).splitlines()
    for controller, member in sorted(memberships.items()):
        mounts = []
        for line in mount_rows:
            parts = line.split(' - ', 1)
            if len(parts) != 2:
                continue
            tail, fields = parts[1].split(), parts[0].split()
            if len(tail) < 3 or tail[0] != 'cgroup' or controller not in tail[2].split(','):
                continue
            if len(fields) < 6:
                raise RuntimeError("Invalid legacy cgroup mount record")
            root, mount = (_absolute(_unescape(fields[i])) for i in (3, 4))
            if member.is_relative_to(root):
                mounts.append((root, mount))
        if not mounts:
            raise RuntimeError("Legacy resource cgroup mount is unavailable")
        root, mount = min(mounts, key=lambda row: len(row[0].parts))
        mount = Path(str(mount)); leaf = mount.joinpath(*member.relative_to(root).parts)
        if len(leaf.relative_to(mount).parts) > 63:
            raise RuntimeError("cgroup ancestry exceeds its bound")
        current = leaf
        while True:
            if current.is_symlink() or not current.is_dir():
                raise RuntimeError("Applicable legacy cgroup disappeared")
            if controller == 'memory':
                hierarchy = _read(current/'memory.use_hierarchy')
                if hierarchy not in ('0', '1'):
                    raise RuntimeError("Invalid legacy memory hierarchy")
                for prefix, optional in (('memory', False), ('memory.memsw', True)):
                    limit_path = current/(prefix+'.limit_in_bytes')
                    maximum = _read(limit_path, optional=optional)
                    if maximum is not None:
                        limit = _integer(maximum)
                        # Linux's 64-bit PAGE_COUNTER_MAX, rounded to a page.
                        # Smaller/32-bit sentinels remain conservative finite limits.
                        unlimited = (1 << 63)-65536 <= limit <= (1 << 63)-1
                        if not unlimited and (current == leaf or hierarchy == '1'):
                            used = _integer(_read(current/(prefix+'.usage_in_bytes')))
                            memory.append((limit, max(0, limit-used)))
                    if maximum != _read(limit_path, optional=optional):
                        raise RuntimeError("Legacy memory limit changed during observation")
                if hierarchy != _read(current/'memory.use_hierarchy'):
                    raise RuntimeError("Legacy memory hierarchy changed during observation")
            else:
                quota = _read(current/'cpu.cfs_quota_us')
                period = _read(current/'cpu.cfs_period_us')
                length = _integer(period)
                if not length:
                    raise RuntimeError("Invalid legacy CPU period")
                if quota != '-1':
                    amount = _integer(quota)
                    if not amount:
                        raise RuntimeError("Invalid legacy CPU quota")
                    cpu = min(cpu, amount*1000//length)
                if quota != _read(current/'cpu.cfs_quota_us') or period != _read(current/'cpu.cfs_period_us'):
                    raise RuntimeError("Legacy CPU quota changed during observation")
            checked += 1
            if current == mount:
                break
            current = current.parent
    if _legacy_memberships(proc_root) != memberships:
        raise RuntimeError("Legacy cgroup membership changed during observation")
    return memory, cpu, checked


def effective_allocation_limits(proc_root=Path('/proc')):
    """No recursive scan, cache credit, settings write or process enumeration.

    Paths come from this process's kernel membership/mount records. Finite
    ancestors all constrain the allocation; missing/unreadable finite counters
    fail the observation instead of declaring healthy capacity.
    """
    proc_root = Path(proc_root)
    member = _membership(proc_root)
    legacy = _legacy_memberships(proc_root)
    if member is None and not legacy:
        return {"state": "not_applicable"}
    cpu = max(1, len(os.sched_getaffinity(0))) * 1000
    memory, cpu, checked = _legacy_limits(proc_root, legacy, cpu) if legacy else ([], cpu, 0)
    if member is None:
        return {"state": "available", "source": "cgroup_v1_and_affinity", "ancestors_checked": checked,
                "cpu_capacity_millicores": cpu,
                "memory_limit_bytes": min((row[0] for row in memory), default=None),
                "memory_available_bytes": min((row[1] for row in memory), default=None)}
    mounts = []
    for line in _read(proc_root/'self/mountinfo', _MAX_MOUNTINFO_CHARS).splitlines():
        parts = line.split(' - ', 1)
        if len(parts) != 2 or parts[1].split()[0] != 'cgroup2':
            continue
        fields = parts[0].split()
        if len(fields) < 6:
            raise RuntimeError("Invalid cgroup mount record")
        root, mount = (_absolute(_unescape(fields[index])) for index in (3, 4))
        if member.is_relative_to(root):
            mounts.append((root, mount))
    if not mounts:
        raise RuntimeError("Applicable cgroup mount is unavailable")
    root, mount = min(mounts, key=lambda row: len(row[0].parts))
    mount = Path(str(mount))
    leaf = mount.joinpath(*member.relative_to(root).parts)
    if len(leaf.relative_to(mount).parts) > 63:
        raise RuntimeError("cgroup ancestry exceeds its bound")
    current = leaf
    while True:
        if current.is_symlink() or not current.is_dir():
            raise RuntimeError("Applicable cgroup disappeared")
        maximum = _read(current/'memory.max', optional=True)
        if maximum not in (None, 'max'):
            limit = _integer(maximum)
            used = _integer(_read(current/'memory.current'))
            memory.append((limit, max(0, limit-used)))
        if maximum != _read(current/'memory.max', optional=True):
            raise RuntimeError("cgroup memory limit changed during observation")
        quota = _read(current/'cpu.max', optional=True)
        if quota is not None:
            values = quota.split()
            if len(values) != 2 or _integer(values[1]) < 1:
                raise RuntimeError("Invalid cgroup CPU quota")
            if values[0] != 'max':
                amount = _integer(values[0])
                if amount < 1:
                    raise RuntimeError("Invalid cgroup CPU quota")
                cpu = min(cpu, amount*1000//_integer(values[1]))
        checked += 1
        if current == mount:
            break
        current = current.parent
    if _membership(proc_root) != member or _legacy_memberships(proc_root) != legacy:
        raise RuntimeError("cgroup membership changed during observation")
    return {"state": "available", "source": "cgroup_v1_v2_and_affinity" if legacy else "cgroup_v2_and_affinity", "ancestors_checked": checked,
            "cpu_capacity_millicores": cpu,
            "memory_limit_bytes": min((row[0] for row in memory), default=None),
            "memory_available_bytes": min((row[1] for row in memory), default=None)}
