import json
import re
import sqlite3
from datetime import UTC, datetime
from hashlib import sha256
from itertools import batched
from pathlib import Path, PureWindowsPath

from PySide6.QtCore import QSignalBlocker, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QMenu,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .paths import PathActions, folder_path, mapped_path, normalized_mappings
from .performers import performer_label
from .profiles import SessionSettings, recent_performers

TASK_LOG_LIMIT = 1000
HISTORY_WINDOW = 256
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
            yield "Folder", raw
        elif kind:
            yield kind, raw
            if include_parents:
                yield "Folder", str(path.parent)
        elif FOLDER.search(message[: match.start()]) or not path.suffix:
            yield "Folder", raw


def path_digest(path):
    name = str(path).lower() if isinstance(path, PureWindowsPath) else str(path)
    return sha256(name.encode()).digest()


def performer_names(performer):
    return [name.casefold() for name in (performer["name"], *performer["alias_list"])]


def matches_performer(paths, names):
    return any(name in path.casefold() for path in paths for name in names)


class Follow(QPushButton):
    refreshed = Signal()

    def __init__(self, tree, menu, refresh=None):
        super().__init__("Follow")
        self.tree = tree
        self.moving = False
        self.setCheckable(True)
        self.action = menu.addAction(self.text())
        self.action.setCheckable(True)
        self.action.toggled.connect(self.setChecked)
        self.toggled.connect(self.action.setChecked)
        self.refresh = self.reveal if refresh is None else refresh
        self.toggled.connect(self.start)
        tree.verticalScrollBar().valueChanged.connect(self.scrolled)

    def start(self, checked):
        if checked:
            self.refresh()

    def scrolled(self):
        if self.isChecked() and not self.moving and self.tree.selectedItems():
            self.setChecked(False)

    def reveal(self):
        if not self.isChecked():
            return
        self.moving = True
        tree = self.tree
        tree.doItemsLayout()
        items = (tree.topLevelItem(i) for i in range(tree.topLevelItemCount()))
        newest = max(
            (item for item in items if not item.isHidden()),
            key=lambda item: (
                item.seen,
                item.text(1) if isinstance(item, HistoryItem) else "",
            ),
            default=None,
        )
        if newest is None:
            tree.setCurrentItem(None)
        else:
            selected = newest.isSelected()
            tree.setCurrentItem(newest)
            tree.scrollToItem(newest)
            if selected:
                self.refreshed.emit()
        self.moving = False


class HistoryItem(QTreeWidgetItem):
    def set_seen(self, seen):
        self.seen = seen
        self.setText(3, seen.astimezone().strftime("%x %X"))

    def __lt__(self, other):
        column = self.treeWidget().sortColumn()
        left = self.seen if column == 3 else self.text(column)
        right = other.seen if column == 3 else other.text(column)
        return (left, self.text(1)) < (right, other.text(1))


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
            CREATE INDEX IF NOT EXISTS history_seen ON history(instance, server, seen, path);
            CREATE INDEX IF NOT EXISTS history_kind ON history(instance, server, kind, path);
            CREATE INDEX IF NOT EXISTS history_kind_seen ON history(instance, server, kind, seen, path);
            CREATE INDEX IF NOT EXISTS history_path ON history(
                instance, server, lower(rtrim(replace(path, char(92), '/'), '/'))
            );
            CREATE TEMP TABLE mapped_paths (server_path TEXT PRIMARY KEY, local TEXT);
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

        if "added" not in {
            column[1] for column in self.db.execute("PRAGMA table_info(task_logs)")
        }:
            self.db.execute("ALTER TABLE task_logs ADD COLUMN added TEXT")

        self.mapped_through = ""
        self.indexed = False
        self.has_cleared_paths = False
        self.db.create_function(
            "digest", 1, lambda path: path_digest(folder_path(path))
        )

    def reset_index(self):
        self.db.execute("DELETE FROM mapped_paths")
        self.db.commit()
        self.mapped_through = ""
        self.indexed = False

    def index_batch(self):
        paths = self.db.execute(
            """SELECT path FROM history WHERE instance=? AND server=? AND path>?
               ORDER BY path LIMIT ?""",
            (*self.scope, self.mapped_through, HISTORY_WINDOW),
        ).fetchall()
        self.index_paths(paths)
        self.db.commit()
        if paths:
            self.mapped_through = paths[-1][0]
        self.indexed = len(paths) < HISTORY_WINDOW

    def index_paths(self, paths):
        self.db.executemany(
            "INSERT OR REPLACE INTO mapped_paths VALUES (?1, mapped(?1))", paths
        )

    def local_expression(self):
        if self.indexed:
            return "(SELECT local FROM mapped_paths WHERE server_path=history.path)"
        return "mapped(path)"

    def load(self, uid, url):
        self.scope = (uid, sha256(url.encode()).digest())
        cutoffs = self.db.execute(
            """SELECT NULL, through FROM cleared WHERE instance=? AND server=?
               UNION ALL
               SELECT kind, through FROM cleared_types WHERE instance=? AND server=?""",
            self.scope * 2,
        )
        self.has_cleared_paths = (
            self.db.execute(
                "SELECT 1 FROM cleared_paths WHERE instance=? AND server=? LIMIT 1",
                self.scope,
            ).fetchone()
            is not None
        )
        return {key: datetime.fromisoformat(t) for key, t in cutoffs}, self.page(
            3, True, 0, None, False
        )[1]

    def was_cleared(self, path, seen):
        if not self.has_cleared_paths:
            return False
        row = self.db.execute(
            "SELECT through FROM cleared_paths WHERE instance=? AND server=? AND digest=?",
            (*self.scope, path_digest(path)),
        ).fetchone()
        return row is not None and seen <= datetime.fromisoformat(row[0])

    def stored_path(self, path, server):
        # Reuse the original spelling even if that row is outside the window.
        rows = self.db.execute(
            """SELECT path FROM history WHERE instance=? AND server=?
               AND lower(rtrim(replace(path, char(92), '/'), '/')) =
                   lower(rtrim(replace(?, char(92), '/'), '/'))""",
            (*self.scope, server),
        )
        for (stored,) in rows:
            if folder_path(stored) == path:
                return stored
        return server

    def conditions(self, kind, performer):
        where = "instance=? AND server=?"
        args = self.scope
        if kind:
            where += " AND kind=?"
            args += (kind,)
        if performer:
            where += f" AND matches_performer(path, {self.local_expression()})"
        return where, args

    def page(self, column, descending, offset, kind, performer, *, follow=False):
        where, args = self.conditions(kind, performer)
        field = ("kind", "path", self.local_expression(), "seen")[column]
        direction = "DESC" if descending else "ASC"
        order = f"{field} {direction}"
        if field != "path":
            order += f", path {direction}"
        if follow:
            offset = 0
            if column != 3 or not descending:
                # Locate the newest match in the user's sort order without
                # materializing the rest of the history in Qt.
                rank = self.db.execute(
                    f"""SELECT row_number() OVER (ORDER BY {order}) - 1
                        FROM history WHERE {where}
                        ORDER BY seen DESC, path DESC LIMIT 1""",
                    args,
                ).fetchone()
                if rank:
                    step = HISTORY_WINDOW // 2
                    offset = max(0, (rank[0] // step - 1) * step)
        return offset, self.db.execute(
            f"""SELECT path, kind, seen FROM history WHERE {where}
                ORDER BY {order} LIMIT ? OFFSET ?""",
            (*args, HISTORY_WINDOW + 1, offset),
        ).fetchall()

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
            """SELECT time, job, added, task, message FROM task_logs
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
            "INSERT INTO task_logs(instance, server, time, job, added, task, message) VALUES (?, ?, ?, ?, ?, ?, ?)",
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
        for batch in batched(rows, HISTORY_WINDOW):
            self.db.executemany(
                """INSERT INTO history VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(instance, server, path) DO UPDATE SET seen=excluded.seen
                   WHERE excluded.seen > history.seen""",
                (
                    (*self.scope, path, kind, seen.astimezone(UTC).isoformat())
                    for path, kind, seen in batch
                ),
            )
            if self.indexed or self.mapped_through:
                self.index_paths((path,) for path, _, _ in batch)
        self.db.commit()

    def clear(self, kind):
        where, args = self.conditions(kind, False)
        through = datetime.fromisoformat(
            self.db.execute(
                f"SELECT MAX(seen) FROM history WHERE {where}", args
            ).fetchone()[0]
        )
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

        return through

    def clear_paths(self, kind):
        where, args = self.conditions(kind, True)
        self.db.execute(
            f"""INSERT OR REPLACE INTO cleared_paths
                SELECT instance, server, digest(path), seen FROM history WHERE {where}""",
            args,
        )
        self.db.execute(f"DELETE FROM history WHERE {where}", args)
        self.db.commit()
        self.has_cleared_paths = True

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
    open_performer_requested = Signal(dict)
    edit_performer_requested = Signal(dict)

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
        for column, width in enumerate((90, 360, 360, 180)):
            header.resizeSection(column, width)
        self.table.sortByColumn(3, Qt.SortOrder.DescendingOrder)
        self.table.setSortingEnabled(True)
        layout.addWidget(self.table)
        self.rows = {}
        self.mappings = {}
        self.paged = False
        self.offset = 0
        self.more = False
        self.store.db.create_function("mapped", 1, self.local_path)
        self.store.db.create_function("matches_performer", 2, self.matches_path)
        self.index_timer = QTimer(self)
        self.index_timer.timeout.connect(self.index_batch)

        header.sortIndicatorChanged.connect(self.follow_latest)
        self.filter.currentIndexChanged.connect(self.apply_filter)
        self.performer_filter.changed.connect(self.apply_filter)
        self.menu = QMenu(self)
        self.path_actions = PathActions(self.menu)
        self.quick_tag_menu = self.menu.addMenu("Quick Tag")
        self.quick_tag_menu.triggered.connect(
            lambda action: self.quick_tag_requested.emit(action.data())
        )
        self.open_performer_menu = self.menu.addMenu("Open in Performers")
        self.edit_performer_menu = self.menu.addMenu("Edit Performer")
        self.edit_performer_menu.triggered.connect(
            lambda action: self.edit_performer_requested.emit(action.data())
        )
        self.open_performer_menu.triggered.connect(
            lambda action: self.open_performer_requested.emit(action.data())
        )
        self.follow = Follow(self.table, self.menu, self.follow_latest)
        controls.addWidget(self.follow)
        self.table.verticalScrollBar().valueChanged.connect(self.browse)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self.context_menu)

    def reset(self):
        self.index_timer.stop()
        self.store.reset_index()
        self.paged = False
        self.offset = 0
        self.more = False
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
        self.paged = len(rows) > HISTORY_WINDOW
        if self.paged and self.order() != (3, True):
            self.show_page(0, 0)
        else:
            self.display(rows, 0, 0)

    def local_path(self, server):
        return mapped_path(folder_path(server), self.mappings) if self.mappings else ""

    def matches_path(self, server, local):
        return matches_performer((server, local), self.performer_filter.names)

    def index_batch(self):
        self.store.index_batch()
        if self.store.indexed:
            self.index_timer.stop()
            self.show_page(0, 0)

    def order(self):
        header = self.table.header()
        return (
            header.sortIndicatorSection(),
            header.sortIndicatorOrder() == Qt.SortOrder.DescendingOrder,
        )

    def follow_latest(self):
        if self.paged:
            self.show_page(0, 0)
        else:
            self.follow.reveal()

    def browse(self, value):
        if self.follow.moving:
            return
        scroll = self.table.verticalScrollBar()
        step = HISTORY_WINDOW // 2
        if value == scroll.maximum() and self.more:
            self.show_page(self.offset + step, value - step)
        elif value == 0 and self.offset:
            self.show_page(self.offset - step, step)

    def show_page(self, offset, position):
        if (
            self.mappings
            and not self.store.indexed
            and (self.order()[0] == 2 or self.performer_filter.names)
        ):
            self.clear_button.setEnabled(False)
            if not self.index_timer.isActive():
                self.index_timer.start(1)
            return
        self.index_timer.stop()
        offset, rows = self.store.page(
            *self.order(),
            offset,
            self.filter.currentData(),
            bool(self.performer_filter.names),
            follow=self.follow.isChecked(),
        )
        self.display(rows, offset, position)

    def display(self, rows, offset, position):
        self.offset = offset
        self.more = len(rows) > HISTORY_WINDOW
        page = {
            folder_path(server): (kind, server, datetime.fromisoformat(seen))
            for server, kind, seen in rows[:HISTORY_WINDOW]
        }
        scroll = self.table.verticalScrollBar()
        with QSignalBlocker(scroll):
            selected = self.table.selectedItems()
            if selected and not self.matches(selected[0]):
                self.table.setCurrentItem(None)
            self.table.setSortingEnabled(False)
            for path in self.rows.keys() - page.keys():
                item = self.rows[path]
                if item.isSelected() and self.matches(item):
                    continue
                self.table.takeTopLevelItem(self.table.indexOfTopLevelItem(item))
                del self.rows[path]
            for path, (kind, server, seen) in page.items():
                if path not in self.rows:
                    self.add_row(kind, server, seen)
                elif self.rows[path].seen != seen:
                    self.rows[path].set_seen(seen)
            self.table.setSortingEnabled(True)
            self.table.doItemsLayout()
            scroll.setValue(position)
        self.follow.reveal()
        self.clear_button.setEnabled(
            any(not item.isHidden() for item in self.rows.values())
        )

    def refresh_performers(self):
        self.performers_changed.emit(
            recent_performers(self.settings, self.uid) if self.uid is not None else []
        )

    def clear_history(self):
        # Stash replays recent log entries on each poll, including after a restart.
        self.flush()
        kind = self.filter.currentData()
        if self.performer_filter.names:
            self.store.clear_paths(kind)
        else:
            self.cleared_through[kind] = self.store.clear(kind)
        self.table.setCurrentItem(None)
        if self.paged:
            self.show_page(0, 0)
        else:
            visible = [path for path, item in self.rows.items() if not item.isHidden()]
            for path in visible:
                item = self.rows.pop(path)
                self.table.takeTopLevelItem(self.table.indexOfTopLevelItem(item))
        self.store.reset_index()
        self.clear_button.setEnabled(False)

    def set_mappings(self, mappings):
        self.index_timer.stop()
        self.store.reset_index()
        self.mappings = normalized_mappings(mappings)
        for path, item in self.rows.items():
            self.update_mapping(path, item)
        self.mappings_changed.emit()
        if self.performer_filter.names or self.table.sortColumn() == 2:
            self.apply_filter()

    def update_mapping(self, path, item):
        local = mapped_path(path, self.mappings)
        item.setText(2, local)
        item.setToolTip(2, local)

    def add_row(self, kind, server, seen):
        path = folder_path(server)
        item = HistoryItem([kind, server])
        item.set_seen(seen)
        item.setToolTip(1, server)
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
        for kind, server in log_paths(message):
            path = folder_path(server)
            if kind in self.cleared_through and seen <= self.cleared_through[kind]:
                continue
            item = self.rows.get(path)
            if item is None:
                if self.store.was_cleared(path, seen):
                    continue
                if self.paged or len(self.rows) >= HISTORY_WINDOW:
                    self.paged = True
                    if path not in self.pending:
                        stored = self.store.stored_path(path, server)
                        self.pending[path] = (stored, kind, seen)
                    elif seen > self.pending[path][2]:
                        stored, kind, _ = self.pending[path]
                        self.pending[path] = (stored, kind, seen)
                    continue
                item = self.add_row(kind, server, seen)
            elif seen > item.seen:
                item.set_seen(seen)
            else:
                continue
            self.pending[path] = (item.text(1), item.text(0), seen)

    def flush(self):
        if self.pending:
            self.store.save(self.pending.values())
            self.pending.clear()
            if self.paged:
                self.show_page(self.offset, self.table.verticalScrollBar().value())
            else:
                self.follow.reveal()

    def matches(self, item):
        if self.filter.currentData() not in (None, item.text(0)):
            return False
        return self.performer_filter.matches(item, 1)

    def apply_filter(self):
        if self.paged:
            self.show_page(0, 0)
            return
        for item in self.rows.values():
            hidden = not self.matches(item)
            if hidden and item.isSelected():
                item.setSelected(False)
            item.setHidden(hidden)
        self.follow.reveal()
        self.clear_button.setEnabled(
            any(not item.isHidden() for item in self.rows.values())
        )

    def context_menu(self, point):
        item = self.table.itemAt(point)
        if item is not None:
            self.table.setCurrentItem(item)
            self.prepare_path_actions({item.text(1): item.text(0)})
        else:
            self.prepare_path_actions({})
        self.menu.popup(self.table.viewport().mapToGlobal(point))

    def prepare_path_actions(self, paths):
        local = self.path_actions.prepare(paths, self.mappings)
        matches = self.matching_performers([*paths, *local])
        for menu in (
            self.quick_tag_menu,
            self.open_performer_menu,
            self.edit_performer_menu,
        ):
            menu.clear()
            for performer in matches.values():
                menu.addAction(performer_label(performer).replace("&", "&&")).setData(
                    performer
                )
            menu.menuAction().setVisible(bool(matches))

    def matching_performers(self, names):
        matches = {}
        for index in range(1, self.performer_filter.count()):
            performer = self.performer_filter.itemData(index)
            if matches_performer(names, performer_names(performer)):
                matches[performer["id"]] = performer
        return matches
