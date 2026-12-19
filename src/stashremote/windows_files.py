"""Windows directory metadata and Shell thumbnails for background workers."""

import ctypes as ct
import os
import stat
from collections.abc import Iterator
from contextlib import ExitStack
from ctypes import wintypes as win
from dataclasses import dataclass
from uuid import UUID

from PySide6.QtGui import QImage


@dataclass(frozen=True, slots=True)
class FileRecord:
    path: str
    size: int
    created_ns: int
    modified_ns: int
    attributes: int

    @classmethod
    def from_stat(cls, path, info):
        return cls(
            path,
            info.st_size,
            info.st_birthtime_ns,
            info.st_mtime_ns,
            info.st_file_attributes,
        )

    @property
    def is_directory(self) -> bool:
        return bool(self.attributes & stat.FILE_ATTRIBUTE_DIRECTORY)

    @property
    def can_descend(self) -> bool:
        return (
            self.is_directory
            and not self.attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
        )


def iter_directory(folder: str | os.PathLike[str]) -> Iterator[FileRecord]:
    """Stream Windows directory records, with UTC Unix timestamps in nanoseconds."""
    with os.scandir(folder) as entries:
        for entry in entries:
            # On Windows DirEntry already holds the FindFirstFile/FindNextFile data.
            yield FileRecord.from_stat(entry.path, entry.stat(follow_symlinks=False))


def inspect_path(path: str) -> FileRecord:
    return FileRecord.from_stat(path, os.stat(path))


def directory_summary(path: str) -> tuple[int, int | None]:
    """Return direct item count and most recent direct file modification."""
    count = 0
    latest = None
    for entry in iter_directory(path):
        count += 1
        if not entry.is_directory and (latest is None or entry.modified_ns > latest):
            latest = entry.modified_ns
    return count, latest


def iter_files(root: str | os.PathLike[str]) -> Iterator[FileRecord]:
    """Walk files without following directory junctions or symbolic links."""
    pending = [root]
    while pending:
        for record in iter_directory(pending.pop()):
            if record.can_descend:
                pending.append(record.path)
            elif not record.is_directory:
                yield record


_COINIT_MULTITHREADED = 0
_CLSCTX_INPROC_SERVER = 1
_WTS_EXTRACT = 0  # Windows checks its cache before extracting a missing thumbnail.
_SHELL_ITEM_IID = UUID("43826d1e-e718-42ee-bc55-a1e261c37bfe").bytes_le
_LOCAL_THUMBNAIL_CACHE = UUID("50ef4544-ac9f-4a8e-b21b-8a26180db13f").bytes_le
_THUMBNAIL_CACHE_IID = UUID("f676c15d-596a-4ce2-8234-33996f445db1").bytes_le

_initialize = ct.OleDLL("ole32").CoInitializeEx
_initialize.argtypes = [ct.c_void_p, win.DWORD]
_uninitialize = ct.WinDLL("ole32").CoUninitialize
_uninitialize.argtypes = []
_uninitialize.restype = None
_create_item = ct.OleDLL("shell32").SHCreateItemFromParsingName
_create_item.argtypes = [win.LPCWSTR, ct.c_void_p, ct.c_char_p, ct.POINTER(ct.c_void_p)]

_create_instance = ct.OleDLL("ole32").CoCreateInstance
_create_instance.argtypes = [
    ct.c_char_p,
    ct.c_void_p,
    win.DWORD,
    ct.c_char_p,
    ct.POINTER(ct.c_void_p),
]

# IUnknown occupies slots 0–2 on both IThumbnailCache and ISharedBitmap.
_release = ct.WINFUNCTYPE(win.ULONG)(2, "Release")
_get_thumbnail = ct.WINFUNCTYPE(
    ct.HRESULT,
    ct.c_void_p,
    win.UINT,
    win.UINT,
    ct.POINTER(ct.c_void_p),
    ct.POINTER(win.DWORD),
    ct.c_void_p,
)(3, "GetThumbnail")
_get_shared_bitmap = ct.WINFUNCTYPE(ct.HRESULT, ct.POINTER(win.HBITMAP))(
    3, "GetSharedBitmap"
)


def thumbnail(path: str | os.PathLike[str], size: int) -> QImage:
    """Read Explorer's shared thumbnail cache on an MTA worker thread."""
    with ExitStack() as resources:
        _initialize(None, _COINIT_MULTITHREADED)
        resources.callback(_uninitialize)
        item = ct.c_void_p()
        _create_item(os.path.abspath(path), None, _SHELL_ITEM_IID, ct.byref(item))
        resources.callback(_release, item)
        cache = ct.c_void_p()
        _create_instance(
            _LOCAL_THUMBNAIL_CACHE,
            None,
            _CLSCTX_INPROC_SERVER,
            _THUMBNAIL_CACHE_IID,
            ct.byref(cache),
        )
        resources.callback(_release, cache)
        shared = ct.c_void_p()
        _get_thumbnail(cache, item, size, _WTS_EXTRACT, ct.byref(shared), None, None)
        resources.callback(_release, shared)
        # ISharedBitmap owns the handle. Qt copies the pixels before Release.
        bitmap = win.HBITMAP()
        _get_shared_bitmap(shared, ct.byref(bitmap))
        return QImage.fromHBITMAP(bitmap.value)
