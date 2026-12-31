"""Read-only file opens that refuse final-component links on POSIX and Windows."""

from __future__ import annotations

import os
from pathlib import Path


def open_nofollow(path: Path) -> int:
    """Return an owned read-only fd; callers must check file type before reading."""
    if os.name == "nt":
        return _open_windows_nofollow(path)
    # Nonblocking mode prevents a FIFO from hanging before the caller's fstat.
    return os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)


def _open_windows_nofollow(path: Path) -> int:
    """Inspect the opened handle, avoiding a pathname check/open symlink race."""
    import ctypes
    import msvcrt
    from ctypes import wintypes

    class AttributeTagInfo(ctypes.Structure):
        _fields_ = [("attributes", wintypes.DWORD), ("tag", wintypes.DWORD)]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel32.CreateFileW
    create.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    create.restype = wintypes.HANDLE
    info = kernel32.GetFileInformationByHandleEx
    info.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        wintypes.LPVOID,
        wintypes.DWORD,
    ]
    info.restype = wintypes.BOOL
    file_type = kernel32.GetFileType
    file_type.argtypes = [wintypes.HANDLE]
    file_type.restype = wintypes.DWORD
    close = kernel32.CloseHandle
    close.argtypes = [wintypes.HANDLE]
    close.restype = wintypes.BOOL

    # GENERIC_READ, FILE_SHARE_READ, OPEN_EXISTING, FILE_FLAG_OPEN_REPARSE_POINT.
    # Deny concurrent writers/deletion for the lifetime of this handle.
    handle = create(str(path.absolute()), 0x80000000, 1, None, 3, 0x00200000, None)
    if handle == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        attributes = AttributeTagInfo()
        # FileAttributeTagInfo = 9; FILE_TYPE_DISK = 1.
        if not info(handle, 9, ctypes.byref(attributes), ctypes.sizeof(attributes)):
            raise ctypes.WinError(ctypes.get_last_error())
        # Reject every reparse point (including links/cloud placeholders) and dirs.
        if attributes.attributes & (0x400 | 0x10) or file_type(handle) != 1:
            raise OSError("Manifest is not a regular, non-reparse file")
        # Transfer handle ownership only after validation. Binary mode preserves
        # CRLF and Ctrl-Z bytes, so digests agree across platforms.
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except BaseException:
        close(handle)
        raise
    return fd
