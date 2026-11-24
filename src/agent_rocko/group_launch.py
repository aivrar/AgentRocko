"""Baby step 8 (W5): start a Python program in one assembled environment. Standard library only; started by path:

    python3.14 -I -S group_launch.py <environment folder> [python flags] (-m module | -c code | script.py) [args...]

or through the environment's bin/python, which runs exactly that. Inside, sys.executable names bin/python, so a child
started with sys.executable (with or without copied flags such as -I -S), and multiprocessing's spawn and forkserver
children, come back in through this wrapper the same way (W5 fix round C6).

-I -S: nothing of the image's site-packages, of PYTHONPATH or of the user's site is seen. The wrapper then:
  1. takes the environment's claim first (a shared flock on <env>/claim, kept for the life of the process and
     inherited by descendants) and confirms the path still names the file it holds, so a removal that won the race
     is seen instead of running on a removed folder (C1);
  2. checks the identity: the completion receipt against the folder (stat calls and one listing of lib; it proves no
     bytes, a full rehash does that at build, on request and in recovery);
  3. puts the view (AR's own packages, linked) and lib after the standard library, lib through site.addsitedir so its
     .pth files run; a site-running child gets the same order from the environment's sitecustomize (M5);
  4. sets sys.executable to bin/python, PYTHONPATH to view:lib (for children started by an interpreter's path, which
     load the environment's sitecustomize) and AR_PYTHON_ENVIRONMENT;
  5. runs the program as python would: -m as __main__ with argv[0] the module's file; -c with argv[0] "-c"; a script
     with argv[0] as given and its folder (links resolved) first on sys.path unless -P or -I was given. Python flags
     before the program are taken as python's own: -W adds a warning filter, -X sets sys._xoptions (start-up-only
     options have no effect), -B stops bytecode writes, -u unbuffers stdout and stderr; -I -S -E -s -P -O -q -b -d -v
     -R are accepted and have no further effect here; -X faulthandler turns the fault handler on. Neither the working
     directory nor '' is put on sys.path.
Environment variables (F1). The wrapper runs under -I, so Python itself reads none of them; the wrapper honours, as
Python would for the program (not when -I or -E is among the program's flags):
  PYTHONUNBUFFERED      as -u: stdout and stderr unbuffered at the binary layer, not only written through as text;
  PYTHONDONTWRITEBYTECODE  as -B, set before anything is imported from the environment.
PYTHONNOUSERSITE needs nothing: -I already leaves the user's site out. PYTHONPATH is not honoured: the view (AR's own
packages) and lib replace it, and it is set to them for children. Any other PYTHON* variable is not honoured; those that
act only while the interpreter starts (PYTHONHASHSEED, PYTHONMALLOC, PYTHONUTF8, PYTHONIOENCODING, PYTHONOPTIMIZE,
PYTHONDEVMODE, PYTHONHOME) could not be honoured here at all. A child through bin/python inherits the same variables and
gets the same treatment.
Exit 70 with one plain line when the environment is not usable; 2 for a usage error."""

import hashlib
import io
import json
import os
import sys

RECEIPT = "receipt.json"
SELECTED = "selected.json"  # Beside the environments: which one is in use and its receipt's sha256.
CLAIM = "claim"
EXIT_UNUSABLE = 70
RECEIPT_SCHEMA = 2
_PLAIN_FLAGS = set("bBdEIOPqRsSuv")
_IGNORED_IN_ENTRIES = "__pycache__"  # Python writes here on a normal run; it is never part of the identity (C4).


class Unusable(Exception):
    pass


def identity(environment):
    """The folder facts a receipt binds (C4: nothing a normal run writes changes them): the environment folder's and its
    lib folder's device and inode (check compares the inodes only: same_folder), and a digest of the names directly in
    lib other than __pycache__ (a module or package added, removed or renamed at the top changes it; a .pyc written on
    first import does not)."""
    folder = os.stat(environment, follow_symlinks=False)
    lib_path = os.path.join(environment, "lib")
    lib = os.stat(lib_path, follow_symlinks=False)
    names = sorted(name for name in os.listdir(lib_path) if name != _IGNORED_IN_ENTRIES)
    return {"folder": [folder.st_dev, folder.st_ino], "lib": [lib.st_dev, lib.st_ino],
            "entries": hashlib.sha256("\0".join(names).encode("utf-8", "surrogateescape")).hexdigest()}


def same_folder(observed, recorded):
    """Baby step 8, step 5 (the swap): the identity's inodes and entries, not its device numbers. A disk attached into
    the WSL machine gets its device number from the order disks are attached (every distro's disk shares it), so a
    restart, a cold start or the swap's new distro can change it with nothing changed; inode numbers and names are kept
    on the disk itself. The receipt keeps its form (an environment is not rebuilt for this); a folder rebuilt or
    replaced on the same disk has other inodes, and a copy's bytes are proved by the full check, as before."""
    try:
        return (observed["folder"][1] == recorded["folder"][1] and observed["lib"][1] == recorded["lib"][1]
                and observed["entries"] == recorded["entries"])
    except (TypeError, KeyError, IndexError):
        return False


def check(environment, use_record=True):
    """The identity check: the receipt is whole, names this folder, matches its identity, and, when this is the selected
    environment, is the receipt the selection record names (use_record=False leaves the record out: the builder, which
    is about to write it). Returns the receipt."""
    environment = os.path.abspath(environment)
    try:
        with open(os.path.join(environment, RECEIPT), "rb") as stream:
            data = stream.read(1 << 20)
        receipt = json.loads(data)
    except (OSError, ValueError) as error:
        raise Unusable(f"its completion receipt is missing or unreadable ({type(error).__name__})") from None
    try:
        if not use_record:
            raise FileNotFoundError
        with open(os.path.join(os.path.dirname(environment), SELECTED), "rb") as stream:
            record = json.loads(stream.read(1 << 16))
    except FileNotFoundError:
        record = None
    except (OSError, ValueError) as error:
        raise Unusable(f"the selection record is unreadable ({type(error).__name__})") from None
    if (isinstance(record, dict) and record.get("environment") == os.path.basename(environment)
            and record.get("receipt_sha256") != hashlib.sha256(data).hexdigest()):
        raise Unusable("its completion receipt differs from the selection record")
    if not isinstance(receipt, dict) or receipt.get("schema") != RECEIPT_SCHEMA or receipt.get("complete") is not True:
        raise Unusable("its completion receipt is not a finished one")
    if receipt.get("environment") != os.path.basename(environment):
        raise Unusable("its completion receipt names another environment")
    try:
        observed = identity(environment)
    except OSError as error:
        raise Unusable(f"its folder can't be read ({type(error).__name__})") from None
    if not same_folder(observed, receipt.get("identity")):
        raise Unusable("its folder changed after it was built (identity differs from the receipt)")
    return receipt


STARTED_WITH = "_agent_rocko_started_with"  # sw21b: on sys, so the package's copy of this module sees what the
# wrapper (this file run as __main__) recorded; a process attribute, never inherited by a child.


def base_interpreter():
    """The interpreter this process was started with (Baby step 8, step 5, sw21). Inside an environment sys.executable
    names the environment's bin/python (step 4), a launcher that needs the environment folder; a helper AR starts in a
    sandbox that binds only /usr and its own program paths runs on this one instead, with the standard library and the
    image's own packages only. Outside an environment it is sys.executable, unchanged. sw21b: it knows, not guesses:
    enter() records the interpreter before it changes sys.executable, and only that record makes it differ (a plain
    venv, whose sys._base_executable also differs, keeps sys.executable)."""
    return getattr(sys, STARTED_WITH, None) or sys.executable


def claim(environment):
    """C1: a shared flock on the claim, then the path must still name the file held (a removal that held the exclusive
    lock first has renamed the folder away by then). Returns the descriptor, inheritable."""
    path = os.path.join(environment, CLAIM)
    try:
        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0))
    except OSError as error:
        raise Unusable(f"its claim file can't be opened ({type(error).__name__})") from None
    try:
        import fcntl
        fcntl.flock(descriptor, fcntl.LOCK_SH)  # Waits while a removal or a repair holds it alone.
        held = os.fstat(descriptor)
        try:
            now = os.stat(path, follow_symlinks=False)
        except OSError:
            raise Unusable("it was removed while this program was starting") from None
        if (held.st_dev, held.st_ino) != (now.st_dev, now.st_ino):
            raise Unusable("it was removed or replaced while this program was starting")
    except BaseException:
        os.close(descriptor)
        raise
    os.set_inheritable(descriptor, True)  # A child started with -I and inherited descriptors holds it too.
    return descriptor


def enter(environment):
    """Steps 1 to 4 for this process. Returns the receipt."""
    environment = os.path.abspath(environment)
    claim(environment)
    receipt = check(environment)
    view, lib = os.path.join(environment, "view"), os.path.join(environment, "lib")
    setattr(sys, STARTED_WITH, sys.executable)  # sw21b: what base_interpreter() returns from here on.
    sys.executable = os.path.join(environment, "bin", "python")
    import site
    sys.path.append(view)
    site.addsitedir(lib)
    os.environ["PYTHONPATH"] = os.pathsep.join((view, lib))
    os.environ["AR_PYTHON_ENVIRONMENT"] = environment
    return receipt


def _flags(argv):
    """Python's own flags before the program: (flags, rest). -W and -X take a value, joined or next."""
    flags, index = [], 0
    while index < len(argv) and argv[index].startswith("-") and argv[index] not in ("-m", "-c", "-", "--"):
        word = argv[index][1:]
        index += 1
        while word:
            letter, word = word[0], word[1:]
            if letter in "WX":
                if not word:
                    if index >= len(argv):
                        raise ValueError(f"-{letter} needs a value")
                    word, index = argv[index], index + 1
                flags.append((letter, word))
                word = ""
            elif letter in _PLAIN_FLAGS:
                flags.append((letter, None))
            else:
                raise ValueError(f"python flag -{letter} is not supported here")
    return flags, argv[index:]


def _unbuffered():
    """What -u does: stdout and stderr on unbuffered binary files, with a text layer that writes through."""
    for name in ("stdout", "stderr"):
        old = getattr(sys, name)
        if old is None:
            continue
        old.flush()
        raw = io.FileIO(old.fileno(), "w", closefd=False)
        new = io.TextIOWrapper(raw, encoding=old.encoding, errors=old.errors, newline="\n",
                               line_buffering=old.line_buffering, write_through=True)
        setattr(sys, name, new)
        setattr(sys, f"__{name}__", new)


def _apply(flags):
    """The program's flags, and the two variables Python would honour for it (F1)."""
    honour_variables = not any(letter in ("I", "E") for letter, _ in flags)
    if honour_variables and os.environ.get("PYTHONDONTWRITEBYTECODE"):
        sys.dont_write_bytecode = True
    if any(letter == "u" for letter, _ in flags) or (honour_variables and os.environ.get("PYTHONUNBUFFERED")):
        _unbuffered()
    for letter, value in flags:
        if letter == "W":
            sys.warnoptions.append(value)
            import warnings
            getattr(warnings, "_processoptions", lambda options: None)([value])
        elif letter == "X":
            key, _, setting = value.partition("=")
            sys._xoptions[key] = setting or True
            if key == "faulthandler":
                import faulthandler
                faulthandler.enable()
        elif letter == "B":
            sys.dont_write_bytecode = True


def main(argv):
    try:
        if not argv:
            raise ValueError("no environment folder")
        flags, program = _flags(argv[1:])
        if not program or program[0] in ("-", "--") or (program[0] in ("-m", "-c") and len(program) < 2):
            raise ValueError("no program")
    except ValueError as problem:
        print(f"usage: group_launch.py <environment folder> [python flags] (-m module | -c code | script.py) "
              f"[args...] ({problem})", file=sys.stderr)
        return 2
    _apply(flags)  # Before entering: no bytecode is written for what the environment imports when -B or the variable says.
    try:
        enter(argv[0])
    except Unusable as problem:
        print(f"This Python environment can't be used: {problem}. Rebuild it from the component page, or install "
              "the component again.", file=sys.stderr)
        return EXIT_UNUSABLE
    safe_path = any(letter in ("P", "I") for letter, _ in flags)
    import runpy
    if program[0] == "-m":
        sys.argv = [program[1], *program[2:]]
        runpy._run_module_as_main(program[1], alter_argv=True)  # What -m does: argv[0] becomes the module's file.
    elif program[0] == "-c":
        sys.argv = ["-c", *program[2:]]
        import types
        module = types.ModuleType("__main__")  # A fresh __main__, as python -c has; this wrapper's stays intact.
        module.__builtins__ = __builtins__
        sys.modules["__main__"] = module
        exec(compile(program[1], "<string>", "exec"), module.__dict__)
    else:
        sys.argv = list(program)  # argv[0] as given (C8).
        if not safe_path:
            sys.path.insert(0, os.path.dirname(os.path.realpath(program[0])))
        runpy.run_path(program[0], run_name="__main__")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
