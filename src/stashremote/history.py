import json
import re
import sqlite3
import subprocess
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path, PureWindowsPath

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QMenu,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .paths import folder_path, mapped_path, normalized_mappings
from .performers import performer_label
from .profiles import SessionSettings, recent_performers

TASK_LOG_LIMIT = 1000
IMAGES = [
    "jpg",
    "jpeg",
    "jpe",
    "jfif",
    "png",
    "gif",
    "webp",
    "avif",
    "bmp",
    "tiff",
    "tif",
    "heic",
    "heif",
    "jxl",
]
VIDEOS = [
    "mp4",
    "m4v",
    "mkv",
    "avi",
    "mov",
    "wmv",
    "mpg",
    "mpeg",
    "webm",
    "flv",
    "ts",
    "mts",
    "m2ts",
    "3gp",
    "ogv",
    "vob",
    "asf",
    "divx",
    "mxf",
    "f4v",
]
MEDIA = {ext: "Image" for ext in IMAGES} | {ext: "Video" for ext in VIDEOS}
ROOT = r"(?:[a-z]:[\\/]|\\\\|/(?!\s))"
HTTP = re.compile(r"\b(?:GET|HEAD|PUT|POST|PATCH|DELETE|OPTIONS)\s+$")
# Stash prints both raw paths (%s) and Go-quoted paths (%q).
PATH = re.compile(
    rf"""(?<![\w/\\])(?:
        "(?P<double>{ROOT}(?:\\.|[^"\\\r\n])*)" |
        '(?P<single>{ROOT}[^'\r\n]*)' |
        \[(?P<bracket>{ROOT}[^\]\r\n]+)\] |
        (?P<plain>(?<!:){ROOT}[^\r\n"]*?
        (?: \.(?:{"|".join(MEDIA)})(?=$|[\s,;:)\]']|\.$)
            | (?=
              \s+(?:moved\sto|doesn't\sexist|as\sit|due\sto|for\sscanning|has\sbeen\supdated|\.\.\.)
            | \.\s+Updating\spath | :\s | [,;]?\s+{ROOT} | $ )
        ))
    )""",
    re.IGNORECASE | re.VERBOSE | re.MULTILINE,
)
FOLDER = re.compile(r"\b(?:folders?|director(?:y|ies))\b", re.IGNORECASE)


def log_paths(message, *, include_parents=True):
    for match in PATH.finditer(message):
        raw = match[match.lastgroup]
        if HTTP.search(message[: match.start()]):
            continue
        if match["double"] and (raw.startswith("\\\\\\\\") or raw[1:4] == ":\\\\"):
            raw = raw.replace("\\\\", "\\")
        if match["plain"]:
            raw = raw.rstrip(". ")
            if message[: match.start()].endswith("("):
                raw = raw.removesuffix(")")
        path = folder_path(raw)
        if not path.is_absolute() or ".." in path.parts:
            continue
        kind = MEDIA.get(path.suffix[1:].lower())
        if raw.endswith(("/", "\\")) or message[match.end() :].startswith(
            " doesn't exist. Creating new folder entry"
        ):
            yield "Folder", path
        elif kind:
            yield kind, path
            if include_parents:
                yield "Folder", path.parent
        elif FOLDER.search(message[: match.start()]) or not path.suffix:
            yield "Folder", path


def path_digest(path):
    name = str(path).lower() if isinstance(path, PureWindowsPath) else str(path)
    return sha256(name.encode()).digest()


def performer_names(performer):
    return [name.casefold() for name in (performer["name"], *performer["alias_list"])]


def matches_performer(paths, names):
    return any(name in path.casefold() for path in paths for name in names)


class HistoryItem(QTreeWidgetItem):
    def set_seen(self, seen):
        self.seen = seen
        self.setText(3, seen.astimezone().strftime("%x %X"))

    def __lt__(self, other):
        if self.treeWidget().sortColumn() == 3:
            return self.seen < other.seen
        return super().__lt__(other)


class HistoryStore:
    def __init__(self, settings):
        if isinstance(settings, SessionSettings):
            self.db = sqlite3.connect(":memory:")
        else:
            path = Path(settings.fileName()).with_name("history.sqlite3")
            path.parent.mkdir(parents=True, exist_ok=True)
            self.db = sqlite3.connect(path)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS task_logs (
                instance TEXT, server BLOB, time TEXT, job TEXT, task TEXT, message TEXT
            );
            CREATE INDEX IF NOT EXISTS task_scope ON task_logs(instance, server);
            CREATE TABLE IF NOT EXISTS task_state (
                instance TEXT, server BLOB, snapshot TEXT,
                PRIMARY KEY (instance, server)
            );
            CREATE TABLE IF NOT EXISTS history (
                instance TEXT, server BLOB, path TEXT, kind TEXT, seen TEXT,
                PRIMARY KEY (instance, server, path)
            );
            CREATE TABLE IF NOT EXISTS cleared (
                instance TEXT, server BLOB, through TEXT,
                PRIMARY KEY (instance, server)
            );
            CREATE TABLE IF NOT EXISTS cleared_types (
                instance TEXT, server BLOB, kind TEXT, through TEXT,
                PRIMARY KEY (instance, server, kind)
            );
            CREATE TABLE IF NOT EXISTS cleared_paths (
                instance TEXT, server BLOB, digest BLOB, through TEXT,
                PRIMARY KEY (instance, server, digest)
            );
        """)

    def load(self, uid, url):
        self.scope = (uid, sha256(url.encode()).digest())
        cutoffs = self.db.execute(
            """SELECT NULL, through FROM cleared WHERE instance=? AND server=?
               UNION ALL
               SELECT kind, through FROM cleared_types WHERE instance=? AND server=?
               UNION ALL
               SELECT digest, through FROM cleared_paths WHERE instance=? AND server=?""",
            self.scope * 3,
        )
        rows = self.db.execute(
            "SELECT path, kind, seen FROM history WHERE instance=? AND server=?",
            self.scope,
        )
        return {key: datetime.fromisoformat(t) for key, t in cutoffs}, rows

    def task_snapshot(self):
        rows = self.db.execute(
            "SELECT snapshot FROM task_state WHERE instance=? AND server=?", self.scope
        )
        return {
            (job, added): messages
            for (snapshot,) in rows
            for job, added, messages in json.loads(snapshot)
        }

    def task_logs(self):
        return self.db.execute(
            """SELECT time, job, task, message FROM task_logs
               WHERE instance=? AND server=? ORDER BY rowid DESC""",
            self.scope,
        )

    def save_tasks(self, snapshot, entries):
        self.db.execute(
            "INSERT OR REPLACE INTO task_state VALUES (?, ?, ?)",
            (
                *self.scope,
                json.dumps([(*key, value) for key, value in snapshot.items()]),
            ),
        )
        self.db.executemany(
            "INSERT INTO task_logs VALUES (?, ?, ?, ?, ?, ?)",
            ((*self.scope, *entry) for entry in entries),
        )
        self.db.execute(
            """DELETE FROM task_logs WHERE rowid IN (
               SELECT rowid FROM task_logs WHERE instance=? AND server=?
               ORDER BY rowid DESC LIMIT -1 OFFSET ?)""",
            (*self.scope, TASK_LOG_LIMIT),
        )
        self.db.commit()

    def save(self, rows):
        self.db.executemany(
            """INSERT INTO history VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(instance, server, path) DO UPDATE SET seen=excluded.seen
               WHERE excluded.seen > history.seen""",
            (
                (*self.scope, path, kind, seen.astimezone(UTC).isoformat())
                for path, kind, seen in rows
            ),
        )
        self.db.commit()

    def clear(self, kind, through):
        self.db.execute(
            "DELETE FROM history WHERE instance=? AND server=? AND (? IS NULL OR kind=?)",
            (*self.scope, kind, kind),
        )
        if kind is None:
            self.db.execute(
                "INSERT OR REPLACE INTO cleared VALUES (?, ?, ?)",
                (*self.scope, through.isoformat()),
            )
        else:
            self.db.execute(
                "INSERT OR REPLACE INTO cleared_types VALUES (?, ?, ?, ?)",
                (*self.scope, kind, through.isoformat()),
            )
        self.db.commit()

    def clear_paths(self, paths, cutoffs):
        self.db.executemany(
            "DELETE FROM history WHERE instance=? AND server=? AND path=?",
            ((*self.scope, str(path)) for path in paths),
        )
        self.db.executemany(
            "INSERT OR REPLACE INTO cleared_paths VALUES (?, ?, ?, ?)",
            ((*self.scope, key, seen.isoformat()) for key, seen in cutoffs.items()),
        )
        self.db.commit()

    def remove(self, uid):
        self.db.execute("DELETE FROM task_logs WHERE instance=?", (uid,))
        self.db.execute("DELETE FROM task_state WHERE instance=?", (uid,))
        self.db.execute("DELETE FROM history WHERE instance=?", (uid,))
        self.db.execute("DELETE FROM cleared WHERE instance=?", (uid,))
        self.db.execute("DELETE FROM cleared_types WHERE instance=?", (uid,))
        self.db.execute("DELETE FROM cleared_paths WHERE instance=?", (uid,))
        self.db.commit()


class PerformerFilter(QComboBox):
    changed = Signal()

    def __init__(self):
        super().__init__()
        self.setAccessibleName("Recent Performers")
        self.names = []
        self.refresh([])
        self.currentIndexChanged.connect(self.update_names)

    def refresh(self, performers):
        selected = self.currentData()
        with QSignalBlocker(self):
            self.clear()
            self.addItem("All Performers")
            for performer in performers:
                self.addItem(performer_label(performer), performer)
                if selected and selected["id"] == performer["id"]:
                    self.setCurrentIndex(self.count() - 1)
        if selected != self.currentData():
            self.update_names()

    def update_names(self):
        performer = self.currentData()
        self.names = performer_names(performer) if performer else []
        self.changed.emit()

    def matches(self, item, column):
        return not self.names or matches_performer(
            (item.text(column), item.text(column + 1)), self.names
        )


class History(QWidget):
    performers_changed = Signal(list)
    mappings_changed = Signal()
    quick_tag_requested = Signal(dict)

    def __init__(self, settings):
        super().__init__()
        self.store = HistoryStore(settings)
        self.settings = settings
        self.uid = None
        self.destroyed.connect(self.store.db.close)
        self.pending = {}
        self.cleared_through = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.filter = QComboBox()
        self.filter.setAccessibleName("Filter history by type")
        self.filter.addItem("All types")
        for kind in ("Folder", "Image", "Video"):
            self.filter.addItem(kind + "s", kind)
        controls = QHBoxLayout()
        controls.addWidget(self.filter, 1)
        self.performer_filter = PerformerFilter()
        self.performers_changed.connect(self.performer_filter.refresh)
        controls.addWidget(self.performer_filter, 1)
        self.clear_button = QPushButton("Clear History")
        self.clear_button.setEnabled(False)
        self.clear_button.clicked.connect(self.clear_history)
        controls.addWidget(self.clear_button)
        layout.addLayout(controls)
        self.table = QTreeWidget()
        self.table.setRootIsDecorated(False)
        self.table.setUniformRowHeights(True)
        self.table.setHeaderLabels(["Type", "Server Path", "Mapped Path", "Last Seen"])
        header = self.table.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        for column in (1, 2):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Stretch)
        self.table.sortByColumn(3, Qt.SortOrder.DescendingOrder)
        self.table.setSortingEnabled(True)
        layout.addWidget(self.table)
        self.rows = {}
        self.mappings = {}
        self.filter.currentIndexChanged.connect(self.apply_filter)
        self.performer_filter.changed.connect(self.apply_filter)
        self.menu = QMenu(self)
        self.reveal = self.menu.addAction(
            "Reveal in File Explorer", lambda: self.reveal_path(self.reveal.data())
        )
        self.reveal_menu = QMenu(self)
        self.reveal_menu.triggered.connect(
            lambda action: self.reveal_path(action.data())
        )
        self.quick_tag_menu = self.menu.addMenu("Quick Tag")
        self.quick_tag_menu.triggered.connect(
            lambda action: self.quick_tag_requested.emit(action.data())
        )
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self.context_menu)

    def reset(self):
        self.table.clear()
        self.rows.clear()
        self.pending.clear()
        self.cleared_through.clear()
        self.clear_button.setEnabled(False)
        self.mappings.clear()
        self.filter.setCurrentIndex(0)
        self.uid = None
        self.refresh_performers()

    def load(self, uid, url):
        self.uid = uid
        self.refresh_performers()
        self.cleared_through, rows = self.store.load(uid, url)
        self.table.setSortingEnabled(False)
        for path, kind, seen in rows:
            self.add_row(kind, folder_path(path), datetime.fromisoformat(seen))
        self.table.setSortingEnabled(True)

    def refresh_performers(self):
        self.performers_changed.emit(
            recent_performers(self.settings, self.uid) if self.uid is not None else []
        )

    def clear_history(self):
        # Stash replays recent log entries on each poll, including after a restart.
        kind = self.filter.currentData()
        visible = [path for path, item in self.rows.items() if not item.isHidden()]
        if self.performer_filter.names:
            cutoffs = {path_digest(path): self.rows[path].seen for path in visible}
            self.store.clear_paths(visible, cutoffs)
            self.cleared_through.update(cutoffs)
        else:
            through = max(self.rows[path].seen for path in visible)
            self.store.clear(kind, through)
            self.cleared_through[kind] = through
        if kind is None and not self.performer_filter.names:
            self.pending.clear()
            self.table.clear()
            self.rows.clear()
        else:
            for path in visible:
                self.pending.pop(path, None)
                item = self.rows.pop(path)
                self.table.takeTopLevelItem(self.table.indexOfTopLevelItem(item))
        self.clear_button.setEnabled(False)

    def set_mappings(self, mappings):
        self.mappings = normalized_mappings(mappings)
        for path, item in self.rows.items():
            self.update_mapping(path, item)
        self.mappings_changed.emit()
        if self.performer_filter.names:
            self.apply_filter()

    def update_mapping(self, path, item):
        local = mapped_path(path, self.mappings)
        item.setText(2, local)
        item.setToolTip(2, local)

    def add_row(self, kind, path, seen):
        item = HistoryItem([kind, str(path)])
        item.set_seen(seen)
        item.setToolTip(1, str(path))
        self.update_mapping(path, item)
        self.rows[path] = item
        self.table.addTopLevelItem(item)
        item.setHidden(not self.matches(item))
        if not item.isHidden():
            self.clear_button.setEnabled(True)
        return item

    def observe(self, time, message):
        seen = datetime.fromisoformat(time)
        if None in self.cleared_through and seen <= self.cleared_through[None]:
            return
        for kind, path in log_paths(message):
            if kind in self.cleared_through and seen <= self.cleared_through[kind]:
                continue
            item = self.rows.get(path)
            if item is None:
                digest = path_digest(path)
                if (
                    digest in self.cleared_through
                    and seen <= self.cleared_through[digest]
                ):
                    continue
                item = self.add_row(kind, path, seen)
            elif seen > item.seen:
                item.set_seen(seen)
            else:
                continue
            self.pending[path] = (item.text(1), item.text(0), seen)

    def flush(self):
        if self.pending:
            self.store.save(self.pending.values())
            self.pending.clear()

    def matches(self, item):
        if self.filter.currentData() not in (None, item.text(0)):
            return False
        return self.performer_filter.matches(item, 1)

    def apply_filter(self):
        for item in self.rows.values():
            hidden = not self.matches(item)
            if hidden and item.isSelected():
                item.setSelected(False)
            item.setHidden(hidden)
        self.clear_button.setEnabled(
            any(not item.isHidden() for item in self.rows.values())
        )

    def context_menu(self, point):
        item = self.table.itemAt(point)
        if item is not None:
            self.table.setCurrentItem(item)
            self.prepare_path_actions([folder_path(item.text(1))])
            self.menu.popup(self.table.viewport().mapToGlobal(point))

    def prepare_path_actions(self, paths):
        local = list(
            dict.fromkeys(
                filter(None, (mapped_path(path, self.mappings) for path in paths))
            )
        )
        self.reveal.setEnabled(bool(local))
        self.reveal_menu.clear()
        self.reveal.setMenu(None)
        if len(local) == 1:
            self.reveal.setData(local[0])
        elif len(local) > 1:
            for path in local:
                self.reveal_menu.addAction(path.replace("&", "&&")).setData(path)
            self.reveal.setMenu(self.reveal_menu)

        names = [str(path) for path in paths] + local
        menu = self.quick_tag_menu
        menu.clear()
        for index in range(1, self.performer_filter.count()):
            performer = self.performer_filter.itemData(index)
            if matches_performer(names, performer_names(performer)):
                label = performer_label(performer).replace("&", "&&")
                menu.addAction(label).setData(performer)
        menu.menuAction().setVisible(not menu.isEmpty())

    def reveal_path(self, path):
        subprocess.Popen(["explorer.exe", "/select,", path])
