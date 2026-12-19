"""Shared modification dates for the active Stash instance."""

from array import array
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from itertools import batched
from pathlib import Path
from threading import Lock
from time import time

from PySide6.QtCore import QObject, QThreadPool, Signal

from . import api, windows_files
from .paths import (
    AGE_UNITS,
    folder_path,
    folder_stats,
    mapped_path,
    normalized_mappings,
)

TTL = 600
NS = 1_000_000_000
UNITS = tuple(AGE_UNITS)


@dataclass(slots=True)
class LocalFolder:
    count: int
    children: list
    times: array
    expires: float

    def in_range(self, first, stop):
        index = bisect_left(self.times, first)
        return index < len(self.times) and self.times[index] < stop

    def matches(self, unit, now):
        # Ages are half-open buckets. A file exactly an hour old is in Hours.
        now_ns = int(now.timestamp() * NS)
        i = UNITS.index(unit)
        stop = (
            len(self.times)
            if not i
            else bisect_right(self.times, now_ns - AGE_UNITS[unit] * NS)
        )
        if i == len(UNITS) - 1:
            return bool(stop)
        return stop > 0 and self.times[stop - 1] > now_ns - AGE_UNITS[UNITS[i + 1]] * NS

    def latest(self):
        if self.times:
            return datetime.fromtimestamp(self.times[-1] / NS, UTC)


class DateJob(QObject):
    finished = Signal(object, object)

    def __init__(self, context, work, receive):
        super().__init__()
        self.context = context
        self.work = work
        self.finished.connect(receive)

    def start(self):
        QThreadPool.globalInstance().start(self.run)

    def run(self):
        self.finished.emit(self.context, self.work())


class ModificationDates:
    def __init__(self, mappings, store=None):
        self.mappings = normalized_mappings(mappings)
        self.store = store
        self.details = {}
        self.server_times = None
        self.directories = {}
        self.pending = {}
        self.loaded = set()
        self.lock = Lock()

    def expires(self):
        return time() + TTL

    def expired(self, expiration):
        return time() >= expiration

    def restore(self, kind):
        if self.store is None or kind in self.loaded:
            return
        for path, expires, value, times in self.store.read(kind):
            if kind == "local":
                folder = None
                if value is not None:
                    count, children = value
                    folder = LocalFolder(count, children, array("q", times), expires)
                self.directories[Path(path)] = expires, folder
            elif kind == "details":
                if value is not None:
                    files, subfolders, modified = value
                    value = (
                        files,
                        subfolders,
                        datetime.fromisoformat(modified) if modified else None,
                    )
                self.details[path] = expires, value
            else:
                since, folders = value
                self.server_times = expires, datetime.fromisoformat(since), folders
        self.loaded.add(kind)

    def flush(self):
        with self.lock:
            if self.pending:
                self.store.write("local", self.pending.values())
                self.pending.clear()

    def load_details(self, browser, paths):
        self.restore("details")
        generation = browser.date_generation
        missing = []
        cached = {}
        for path in paths:
            if path in self.details and not self.expired(self.details[path][0]):
                browser.expiration = min(browser.expiration, self.details[path][0])
                cached[path] = self.details[path][1]
            else:
                missing.append(path)

        def deliver(stats):
            context = generation, stats
            if self.mappings:
                DateJob(
                    context, lambda: self.direct(stats), browser.receive_details
                ).start()
            else:
                browser.receive_details(context, {})

        def store(batch, data):
            stats = {path: folder_stats(data, i) for i, path in enumerate(batch)}
            expires = self.expires()
            rows = []
            for path, value in stats.items():
                self.details[path] = expires, value
                if value is not None:
                    files, subfolders, modified = value
                    value = (
                        files,
                        subfolders,
                        modified.isoformat() if modified else None,
                    )
                rows.append((path, expires, value, None))
            if self.store:
                self.store.write("details", rows)
            deliver(stats)

        if cached:
            deliver(cached)
        for batch in batched(missing, 25):
            query, variables = api.folder_details(batch)
            browser.request(
                query, variables, lambda data, paths=batch: store(paths, data)
            )

    def load_filter(self, page, roots, cancelled):
        since = datetime.now(UTC) - timedelta(seconds=AGE_UNITS["month"])
        generation = page.date_generation

        def receive(folders):
            page.expiration = min(page.expiration, self.server_times[0])

            def collect():
                dates = {}
                for folder in folders:
                    modified = datetime.fromisoformat(folder["mod_time"])
                    if modified > since:
                        dates[folder_path(folder["path"])] = modified
                dates.update(self.tree(roots, cancelled))
                return dates

            DateJob(generation, collect, page.receive_times).start()

        self.request_times(page.request, since, receive)

    def request_times(self, request, since, receive):
        self.restore("server")
        if self.server_times:
            expires, earliest, folders = self.server_times
            if not self.expired(expires) and earliest <= since:
                receive(folders)
                return

        def store(data):
            folders = data["findFolders"]["folders"]
            self.server_times = self.expires(), since, folders
            if self.store:
                self.store.write(
                    "server",
                    [("", self.server_times[0], [since.isoformat(), folders], None)],
                )
            receive(folders)

        # Cover the Paths age filters as well as the requested smart range.
        since = min(since, datetime.now(UTC) - timedelta(seconds=AGE_UNITS["month"]))
        request(api.FOLDER_TIMES, {"since": since.isoformat()}, store)

    def directory(self, local):
        # Concurrent searches can meet at the same directory.
        with self.lock:
            self.restore("local")
            cached = self.directories.get(local)
            if cached and not self.expired(cached[0]):
                return cached[1]
            if local.is_dir():
                children = []
                times = []
                count = 0
                for record in windows_files.iter_directory(local):
                    count += 1
                    if record.can_descend:
                        children.append(Path(record.path).name)
                    elif not record.is_directory:
                        times.append(record.modified_ns)
                times.sort()
                expires = self.expires()
                folder = LocalFolder(count, children, array("q", times), expires)
            else:
                expires = self.expires()
                folder = None
            self.directories[local] = expires, folder
            if self.store:
                self.pending[local] = (
                    str(local),
                    expires,
                    [folder.count, folder.children] if folder else None,
                    folder.times if folder else None,
                )
            return folder

    def direct(self, paths):
        folders = {
            path: self.directory(Path(local))
            for path in paths
            if (local := mapped_path(folder_path(path), self.mappings))
        }
        self.flush()
        return folders

    def tree(self, roots, cancelled, checking=None):
        mounts = {
            path: Path(local)
            for path, local in self.mappings.items()
            if any(path.is_relative_to(root) for root in roots)
        }
        for root in roots:
            if local := mapped_path(root, self.mappings):
                mounts[root] = Path(local)
        pending = list(mounts.items())
        while pending and not cancelled.is_set():
            server, local = pending.pop()
            if checking:
                checking(server)
                if cancelled.is_set():
                    break
            folder = self.directory(local)
            if folder is not None:
                yield server, folder
                for name in folder.children:
                    child = server / name
                    if child not in mounts:
                        pending.append((child, local / name))
        self.flush()
