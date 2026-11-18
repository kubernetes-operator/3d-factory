"""Constrain the slicer to its work directory and local X11 sockets."""
import ctypes
import errno
import os
from pathlib import Path
import socket
import sys

from workers.cad.write_scope import confine


class Argument(ctypes.Structure):
    _fields_ = [("arg", ctypes.c_uint), ("op", ctypes.c_int),
                ("datum_a", ctypes.c_uint64), ("datum_b", ctypes.c_uint64)]


def deny_nonlocal_sockets():
    library = ctypes.CDLL("libseccomp.so.2")
    library.seccomp_init.argtypes = [ctypes.c_uint32]
    library.seccomp_init.restype = ctypes.c_void_p
    library.seccomp_syscall_resolve_name.argtypes = [ctypes.c_char_p]
    library.seccomp_rule_add_array.argtypes = [
        ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int, ctypes.c_uint, ctypes.POINTER(Argument),
    ]
    library.seccomp_load.argtypes = [ctypes.c_void_p]
    library.seccomp_release.argtypes = [ctypes.c_void_p]
    context = library.seccomp_init(0x7FFF0000)  # SCMP_ACT_ALLOW
    if not context:
        raise RuntimeError("Cannot initialize the slicer's offline filter")
    try:
        rule = Argument(0, 1, socket.AF_UNIX, 0)  # SCMP_CMP_NE
        deny = 0x00050000 | errno.EAFNOSUPPORT
        for name in (b"socket", b"socketpair"):
            syscall = library.seccomp_syscall_resolve_name(name)
            if syscall < 0 or library.seccomp_rule_add_array(context, deny, syscall, 1, ctypes.byref(rule)) != 0:
                raise RuntimeError(f"Cannot restrict {name.decode()} to UNIX sockets")
        if library.seccomp_load(context) != 0:
            raise RuntimeError("Cannot load the slicer's offline filter")
    finally:
        library.seccomp_release(context)


if __name__ == "__main__":
    confine(Path(sys.argv[1]))
    deny_nonlocal_sockets()
    os.execv(sys.argv[2], sys.argv[2:])
