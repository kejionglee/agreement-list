"""Isolated Linux legacy conversion launcher. No credentials or network sockets."""
import ctypes
import ctypes.util
import errno
import os
from pathlib import Path
import resource
import sys


def restrict_network():
    library = ctypes.util.find_library('seccomp')
    if not library:
        raise RuntimeError('Network-isolated conversion requires libseccomp')
    lib = ctypes.CDLL(library, use_errno=True)
    lib.seccomp_init.argtypes = [ctypes.c_uint32]
    lib.seccomp_init.restype = ctypes.c_void_p
    lib.seccomp_syscall_resolve_name.argtypes = [ctypes.c_char_p]
    lib.seccomp_syscall_resolve_name.restype = ctypes.c_int
    class Compare(ctypes.Structure):
        _fields_ = [('arg', ctypes.c_uint), ('op', ctypes.c_int), ('a', ctypes.c_uint64), ('b', ctypes.c_uint64)]
    lib.seccomp_rule_add_array.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int, ctypes.c_uint, ctypes.POINTER(Compare)]
    lib.seccomp_load.argtypes = [ctypes.c_void_p]
    lib.seccomp_release.argtypes = [ctypes.c_void_p]
    ctx = lib.seccomp_init(0x7fff0000)
    if not ctx:
        raise RuntimeError('Cannot initialize conversion sandbox')
    try:
        # Permit Unix-domain sockets for LibreOffice's local IPC only.
        for name in (b'socket', b'socketpair'):
            syscall = lib.seccomp_syscall_resolve_name(name)
            comparison = Compare(0, 1, 1, 0)  # arg0 != AF_UNIX
            if syscall < 0 or lib.seccomp_rule_add_array(ctx, 0x50000 | errno.EPERM, syscall, 1, ctypes.byref(comparison)) != 0:
                raise RuntimeError('Cannot isolate converter network')
        if lib.seccomp_load(ctx) != 0:
            raise RuntimeError('Cannot activate conversion sandbox')
    finally:
        lib.seccomp_release(ctx)


def main():
    executable, folder = sys.argv[1:]
    resource.setrlimit(resource.RLIMIT_CPU, (25, 25))
    resource.setrlimit(resource.RLIMIT_FSIZE, (32 * 1024 * 1024,) * 2)
    resource.setrlimit(resource.RLIMIT_AS, (1536 * 1024 * 1024,) * 2)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    restrict_network()
    profile = (Path(folder) / 'profile').as_uri()
    os.execv(executable, [executable, f'-env:UserInstallation={profile}', '--headless', '--nologo', '--nodefault', '--nofirststartwizard', '--convert-to', 'docx', '--outdir', folder, str(Path(folder) / 'source.doc')])


if __name__ == '__main__':
    try:
        main()
    except RuntimeError:
        sys.exit(78)
