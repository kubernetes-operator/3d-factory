"""Run an engine with Linux Landlock filesystem writes limited to its run directory."""
import ctypes
import os
from pathlib import Path
import platform
import sys


class Ruleset(ctypes.Structure):
    _fields_ = [("handled_access_fs", ctypes.c_uint64)]


class PathRule(ctypes.Structure):
    _pack_ = 1
    _fields_ = [("allowed_access", ctypes.c_uint64), ("parent_fd", ctypes.c_int32)]


def confine(directory):
    if sys.platform != "linux" or platform.machine() not in {"x86_64", "aarch64"}:
        raise RuntimeError("CAD workers require Linux x86_64 or aarch64 with Landlock")
    libc = ctypes.CDLL(None, use_errno=True)
    create_ruleset, add_rule, restrict_self = 444, 445, 446
    abi = libc.syscall(create_ruleset, None, 0, 1)
    if abi < 3:
        raise RuntimeError("CAD workers require Landlock ABI 3 or later to restrict write and truncate")

    # WRITE_FILE, REMOVE_*, MAKE_*, REFER, TRUNCATE. Read and execute stay available.
    rights = (1 << 1) | sum(1 << bit for bit in range(4, 15))
    attr = Ruleset(rights)
    ruleset = libc.syscall(create_ruleset, ctypes.byref(attr), ctypes.sizeof(attr), 0)
    if ruleset < 0:
        raise OSError(ctypes.get_errno(), "Landlock create_ruleset failed")
    try:
        directory_fd = os.open(directory, os.O_PATH | os.O_DIRECTORY)
        try:
            rule = PathRule(rights, directory_fd)
            if libc.syscall(add_rule, ruleset, 1, ctypes.byref(rule), 0) < 0:
                raise OSError(ctypes.get_errno(), "Landlock add_rule failed")
        finally:
            os.close(directory_fd)
        if libc.prctl(38, 1, 0, 0, 0) < 0:
            raise OSError(ctypes.get_errno(), "PR_SET_NO_NEW_PRIVS failed")
        if libc.syscall(restrict_self, ruleset, 0) < 0:
            raise OSError(ctypes.get_errno(), "Landlock restrict_self failed")
    finally:
        os.close(ruleset)


if __name__ == "__main__":
    scope = Path(sys.argv[1]).resolve(strict=True)
    confine(scope)
    os.execvp(sys.argv[2], sys.argv[2:])
