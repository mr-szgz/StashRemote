import os
import shutil
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from stashremote.windows_files import (
    directory_summary,
    inspect_path,
    iter_directory,
    iter_files,
    thumbnail,
)


def test_file_times_are_independent_of_folder_times(tmp_path):
    folder = tmp_path / "Nested folder"
    folder.mkdir()
    file = folder / "日本語.mp4"
    file.write_bytes(b"sample")
    modified = 1_700_000_000_123_456_700
    os.utime(file, ns=(modified, modified))
    os.utime(folder, ns=(modified - 10_000_000_000,) * 2)
    (directory,) = iter_directory(tmp_path)
    assert directory.is_directory
    assert directory.modified_ns == folder.stat().st_mtime_ns
    (record,) = iter_files(tmp_path)
    assert record.path == str(file)
    assert not record.is_directory
    assert record.size == 6
    assert record.created_ns == file.stat().st_birthtime_ns
    assert record.modified_ns == modified
    assert inspect_path(str(file)) == record
    assert directory_summary(str(folder)) == (1, modified)
    assert directory_summary(str(tmp_path)) == (1, None)


def test_shell_thumbnail_survives_worker_and_bitmap_release(tmp_path, monkeypatch):
    source = Path(__file__).parents[1] / "assets" / "stashremote-clean.png"
    path = shutil.copyfile(source, tmp_path / "画像.png")
    with ThreadPoolExecutor(max_workers=1) as worker:
        first = worker.submit(thumbnail, path, 256).result()
        # WTS_INCACHEONLY forbids extraction on the second request.
        monkeypatch.setattr("stashremote.windows_files._WTS_EXTRACT", 1)
        second = worker.submit(thumbnail, path, 256).result()
    assert not first.isNull()
    assert first == second
