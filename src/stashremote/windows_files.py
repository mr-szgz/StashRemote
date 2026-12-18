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
_SIIGBF_THUMBNAILONLY = 0x08
_IMAGE_FACTORY_IID = UUID("bcc18b79-ba16-442f-80c4-8a59c30c463b").bytes_le

_initialize = ct.OleDLL("ole32").CoInitializeEx
_initialize.argtypes = [ct.c_void_p, win.DWORD]
_uninitialize = ct.WinDLL("ole32").CoUninitialize
_uninitialize.argtypes = []
_uninitialize.restype = None
_create_item = ct.OleDLL("shell32").SHCreateItemFromParsingName
_create_item.argtypes = [win.LPCWSTR, ct.c_void_p, ct.c_char_p, ct.POINTER(ct.c_void_p)]

# IUnknown occupies slots 0–2. GetImage is IShellItemImageFactory's first method.
_release = ct.WINFUNCTYPE(win.ULONG)(2, "Release")
_get_image = ct.WINFUNCTYPE(ct.HRESULT, win.SIZE, win.UINT, ct.POINTER(win.HBITMAP))(
    3, "GetImage"
)
_delete_object = ct.WinDLL("gdi32").DeleteObject
_delete_object.argtypes = [win.HBITMAP]
_delete_object.restype = win.BOOL


def thumbnail(path: str | os.PathLike[str], width: int, height: int) -> QImage:
    """Get a cached or newly extracted Shell thumbnail on an MTA worker thread."""
    with ExitStack() as resources:
        _initialize(None, _COINIT_MULTITHREADED)
        resources.callback(_uninitialize)
        factory = ct.c_void_p()
        _create_item(os.path.abspath(path), None, _IMAGE_FACTORY_IID, ct.byref(factory))
        resources.callback(_release, factory)
        bitmap = win.HBITMAP()
        _get_image(
            factory, win.SIZE(width, height), _SIIGBF_THUMBNAILONLY, ct.byref(bitmap)
        )
        resources.callback(_delete_object, bitmap)
        return QImage.fromHBITMAP(bitmap.value)
