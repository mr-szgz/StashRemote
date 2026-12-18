from datetime import UTC, datetime, timedelta
from itertools import batched
from pathlib import PurePosixPath, PureWindowsPath

from PySide6.QtCore import QSignalBlocker, Qt, QTimer
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMenu,
    QPushButton,
    QStyledItemDelegate,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from . import api

AGE_UNITS = {"minute": 60, "hour": 3600, "day": 86400, "week": 604800, "month": 2592000}


def favorite_paths_key(uid):
    return f"instances/{uid}/favoritePaths"


def folder_path(path):
    return PureWindowsPath(path) if "\\" in path else PurePosixPath(path)


def age_unit(seconds):
    if seconds < 3600:
        return "minute"
    return next(unit for unit in reversed(AGE_UNITS) if seconds >= AGE_UNITS[unit])


def folder_summary(count, seconds):
    items = "item" if count == 1 else "items"
    if seconds is None:
        return f"({count:,} {items})"
    unit = age_unit(seconds)
    amount = int(seconds // AGE_UNITS[unit])
    age = (
        "just now"
        if seconds < 60
        else f"{amount} {unit}{'s' if amount != 1 else ''} ago"
    )
    return f"({count:,} {items}, modified {age})"


class FolderBrowser:
    def init_tree(self, *, checkable):
        self.checkable = checkable
        self.path_column = 0 if checkable else 1
        self.summary_column = self.path_column + 1
        self.paths = {}
        self.file_counts = {}
        self.expanded_paths = set()
        self.restored_paths = set()
        self.generation = 0
        self.tree = QTreeWidget()
        self.tree.setColumnCount(self.summary_column + 1)
        self.tree.setHeaderHidden(True)
        self.tree.header().setStretchLastSection(False)
        self.tree.header().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.pending_paths = []
        self.folder_stats = {}
        self.details_timer = QTimer(self, singleShot=True)
        self.details_timer.timeout.connect(self.load_details)
        self.age_timer = QTimer(self, interval=60000)
        self.age_timer.timeout.connect(self.update_ages)
        self.tree.setMinimumHeight(160)
        self.tree.setUniformRowHeights(True)
        self.tree.itemExpanded.connect(self.expand_path)

    def set_active(self, active):
        if active:
            self.details_timer.start()
            self.update_ages()
            self.age_timer.start()
        else:
            self.age_timer.stop()

    def request(self, query, variables, receive):
        generation = self.generation

        def deliver(data):
            if generation == self.generation:
                receive(data)

        self.client.send(self.url, self.key, query, variables, deliver)

    def add_folder(self, parent, path):
        item = QTreeWidgetItem(parent)
        item.setText(self.path_column, path)
        item.setChildIndicatorPolicy(QTreeWidgetItem.ChildIndicatorPolicy.ShowIndicator)
        with QSignalBlocker(self.tree):
            if self.checkable:
                item.setCheckState(0, Qt.CheckState.Unchecked)
            else:
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsUserCheckable)
                self.show_star(item)
            item.setForeground(
                self.summary_column,
                self.tree.palette().brush(QPalette.ColorRole.PlaceholderText),
            )
        self.paths[path] = item
        self.pending_paths.append(path)
        if self.age_timer.isActive():
            self.details_timer.start()
        return item

    def load_details(self):
        for paths in batched(self.pending_paths, 25):
            query, variables = api.folder_details(paths)
            self.request(
                query,
                variables,
                lambda data, batch=paths: self.show_details(batch, data),
            )
        self.pending_paths.clear()

    def show_details(self, paths, data):
        with QSignalBlocker(self.tree):
            for i, path in enumerate(paths):
                folders = data[f"folder{i}"]["folders"]
                if folders:
                    folder = folders[0]
                    self.file_counts[path] = data[f"files{i}"]["count"]
                    count = self.file_counts[path] + len(folder["sub_folders"])
                    times = data[f"modified{i}"]["folders"]
                    self.folder_stats[path] = (
                        count,
                        datetime.fromisoformat(times[0]["mod_time"]) if times else None,
                    )
                else:
                    self.paths[path].setText(self.summary_column, "(not indexed)")
        self.update_ages()
        if not self.checkable:
            self.update_details()

    def update_ages(self):
        now = datetime.now(UTC)
        with QSignalBlocker(self.tree):
            for path, (count, modified) in self.folder_stats.items():
                seconds = (now - modified).total_seconds() if modified else None
                item = self.paths[path]
                item.setText(self.summary_column, folder_summary(count, seconds))
                if modified:
                    item.setData(
                        self.summary_column, Qt.ItemDataRole.UserRole, age_unit(seconds)
                    )

    def expand_path(self, item):
        if (
            item.childIndicatorPolicy()
            == QTreeWidgetItem.ChildIndicatorPolicy.ShowIndicator
        ):
            item.setChildIndicatorPolicy(
                QTreeWidgetItem.ChildIndicatorPolicy.DontShowIndicatorWhenChildless
            )

            def populate(data):
                for path in data["directory"]["directories"]:
                    if path not in self.paths:
                        child = self.add_folder(item, path)
                    elif (
                        self.paths[path].parent() is None
                        and path in self.restored_paths
                    ):
                        child = self.paths[path]
                        self.tree.takeTopLevelItem(self.tree.indexOfTopLevelItem(child))
                        item.addChild(child)
                    else:
                        continue
                    if path in self.expanded_paths:
                        child.setExpanded(True)

            self.request(api.DIRECTORY, {"path": item.text(self.path_column)}, populate)


class StarDelegate(QStyledItemDelegate):
    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        option.palette.setBrush(
            QPalette.ColorRole.HighlightedText,
            option.palette.brush(QPalette.ColorRole.Text),
        )


class Paths(QWidget, FolderBrowser):
    def __init__(self, window):
        super().__init__()
        self.client = window.client
        self.settings = window.settings
        self.details = window.path_details
        self.init_tree(checkable=False)
        self.tree.setItemDelegateForColumn(0, StarDelegate(self.tree))
        layout = QVBoxLayout(self)
        self.path_filter = QComboBox()
        self.path_filter.setAccessibleName("Filter paths by modification age")
        self.path_filter.addItem("All Paths")
        for unit in ("minute", "hour", "day", "week"):
            self.path_filter.addItem(f"Modified {unit.capitalize()}s Ago", unit)
        self.path_filter.currentIndexChanged.connect(self.change_filter)
        self.age_timer.timeout.connect(self.apply_filter)
        layout.addWidget(self.path_filter)
        self.filter_status = QLabel()
        layout.addWidget(self.filter_status)
        layout.addWidget(self.tree)
        buttons = QHBoxLayout()
        layout.addLayout(buttons)
        self.collapse_button = QPushButton("Collapse All")
        self.collapse_button.clicked.connect(self.collapse_all)
        buttons.addWidget(self.collapse_button)
        self.expand_button = QPushButton("Expand to favourites")
        self.expand_button.clicked.connect(self.expand_to_favorites)
        buttons.addWidget(self.expand_button)
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.tree.itemSelectionChanged.connect(self.update_details)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self.context_menu)
        self.menu = QMenu(self)
        self.collapse_action = self.menu.addAction(
            "Collapse", lambda: self.context_item.setExpanded(False)
        )
        self.expand_action = self.menu.addAction(
            "Expand", lambda: self.context_item.setExpanded(True)
        )
        self.action = self.menu.addAction("Add to favorites", self.toggle_favorites)
        self.details.favorite.clicked.connect(self.toggle_favorites)
        self.reset()

    def reset(self):
        self.generation += 1
        self.loaded = False
        self.details_timer.stop()
        self.age_timer.stop()
        self.tree.clear()
        self.expanded_paths.clear()
        self.expand_button.setEnabled(False)
        self.paths.clear()
        self.folder_stats.clear()
        self.file_counts.clear()
        self.pending_paths.clear()
        self.folder_times = None
        self.loading_times = False
        self.visible_paths = None
        self.filter_status.hide()
        self.path_filter.setCurrentIndex(0)
        self.update_details()

    def change_filter(self):
        if self.path_filter.currentData() and self.folder_times is None:
            self.filter_status.setText("Loading folder dates…")
            self.filter_status.show()
            if not self.loading_times:
                self.loading_times = True
                since = datetime.now(UTC) - timedelta(seconds=AGE_UNITS["month"])
                self.request(
                    api.FOLDER_TIMES, {"since": since.isoformat()}, self.receive_times
                )
            return
        self.apply_filter()

    def receive_times(self, data):
        self.loading_times = False
        self.folder_times = {
            folder_path(folder["path"]): datetime.fromisoformat(folder["mod_time"])
            for folder in data["findFolders"]["folders"]
        }
        self.apply_filter()

    def apply_filter(self):
        unit = self.path_filter.currentData()
        if unit and self.folder_times is None:
            return
        self.filter_status.hide()
        self.visible_paths = None
        if unit:
            self.visible_paths = set()
            now = datetime.now(UTC)
            for path, modified in self.folder_times.items():
                if age_unit((now - modified).total_seconds()) == unit:
                    self.visible_paths.add(path)
                    self.visible_paths.update(path.parents)
        for path, item in self.paths.items():
            item.setHidden(
                self.visible_paths is not None
                and folder_path(path) not in self.visible_paths
            )
        if unit and not any(not item.isHidden() for item in self.paths.values()):
            self.filter_status.setText("No matching paths")
            self.filter_status.show()
        self.update_details()

    def add_folder(self, parent, path):
        item = super().add_folder(parent, path)
        if self.visible_paths is not None:
            item.setHidden(folder_path(path) not in self.visible_paths)
        return item

    def load(self, uid, url, key):
        self.loaded = True
        self.url, self.key = url, key
        self.setting = favorite_paths_key(uid)
        self.favorites = set(self.settings.value(self.setting, type=list))
        self.set_active(True)

        def populate(data):
            for root in data["configuration"]["general"]["stashes"]:
                self.add_folder(self.tree, root["path"])
            self.expand_button.setEnabled(bool(self.favorites))

        self.request(api.LIBRARIES, {}, populate)

    def collapse_all(self):
        self.expanded_paths.clear()
        self.tree.collapseAll()

    def expand_to_favorites(self):
        self.expanded_paths.clear()
        for path in self.favorites:
            folder = folder_path(path)
            self.expanded_paths.update(str(parent) for parent in folder.parents)
        for path, item in self.paths.items():
            if path.rstrip("/\\") in self.expanded_paths or path in self.expanded_paths:
                item.setExpanded(True)

    def show_star(self, item):
        favorite = item.text(1) in self.favorites
        item.setText(0, "★" if favorite else "☆")
        item.setForeground(0, QColor("#52d681" if favorite else "#888888"))

    def context_menu(self, point):
        item = self.tree.itemAt(point)
        if item is not None:
            if not item.isSelected():
                self.tree.setCurrentItem(item)
            self.context_item = item
            self.collapse_action.setEnabled(item.isExpanded())
            self.expand_action.setEnabled(
                not item.isExpanded()
                and self.tree.model().hasChildren(self.tree.indexFromItem(item))
            )
            self.menu.popup(self.tree.viewport().mapToGlobal(point))

    def selected_paths(self):
        return {item.text(1) for item in self.tree.selectedItems()}

    def toggle_favorites(self):
        selected = self.selected_paths()
        if selected <= self.favorites:
            self.favorites.difference_update(selected)
        else:
            self.favorites.update(selected)
        self.settings.setValue(self.setting, sorted(self.favorites))
        self.expand_button.setEnabled(bool(self.favorites))
        for path in selected:
            self.show_star(self.paths[path])
        self.update_details()

    def update_details(self):
        selected = self.selected_paths()
        remove = bool(selected) and selected <= self.favorites
        label = "Remove from favorites" if remove else "Add to favorites"
        self.action.setText(label)
        self.details.favorite.setText(label)
        self.details.favorite.setEnabled(bool(selected))
        rows = []
        if len(selected) == 1:
            path = selected.pop()
            rows.append(("Path", path))
            if path in self.folder_stats:
                count, modified = self.folder_stats[path]
                files = self.file_counts[path]
                rows.extend(
                    [
                        ("Files", str(files)),
                        ("Subfolders", str(count - files)),
                    ]
                )
                if modified:
                    rows.append(("Modified", modified.astimezone().strftime("%x %X")))
            elif self.paths[path].text(self.summary_column):
                rows.append(("Indexed", "No"))
        elif selected:
            rows.append(("Paths", str(len(selected))))
            rows.append(("Favorites", str(len(selected & self.favorites))))
        self.details.show_details("", rows)
