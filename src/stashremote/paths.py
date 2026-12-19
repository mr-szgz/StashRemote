import os
import subprocess
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath, PureWindowsPath
from threading import Event

from PySide6.QtCore import QSignalBlocker, Qt, QThreadPool, QTimer, Signal
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QStyledItemDelegate,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from . import api
from .properties import list_rows

AGE_UNITS = {"minute": 60, "hour": 3600, "day": 86400, "week": 604800, "month": 2592000}


def favorite_paths_key(uid):
    return f"instances/{uid}/favoritePaths"


def folder_path(path):
    if "\\" in path or path[1:3] == ":/" or path.startswith("//"):
        return PureWindowsPath(path)
    return PurePosixPath(path)


def mappings_key(uid):
    return f"instances/{uid}/pathMappings"


def path_mappings(settings, uid):
    key = mappings_key(uid)
    if settings.contains(key):
        return settings.value(key)
    return {}


def normalized_mappings(mappings):
    return {
        folder_path(server): PureWindowsPath(local)
        for server, local in mappings.items()
    }


def mapped_path(path, mappings):
    for root in (path, *path.parents):
        if root in mappings:
            parts = path.relative_to(root).parts
            if any(PureWindowsPath(part).anchor for part in parts):
                return ""
            return str(mappings[root].joinpath(*parts))
    return ""


class PathActions:
    def __init__(self, menu):
        self.copy = menu.addMenu("Copy Path…")
        self.copy.triggered.connect(
            lambda action: QApplication.clipboard().setText(action.data())
        )
        self.open = menu.addAction("Open in Explorer", self.open_path)
        self.choices = QMenu(menu)
        self.choices.triggered.connect(lambda action: self.launch(*action.data()))

    def open_path(self):
        self.launch(*self.open.data())

    @staticmethod
    def launch(path, kind):
        if kind == "Folder":
            subprocess.Popen(["explorer.exe", path])
        else:
            subprocess.Popen(["explorer.exe", "/select,", path])

    def prepare(self, paths, mappings):
        for action in self.copy.actions():
            if action.menu():
                action.menu().deleteLater()
        self.copy.clear()
        self.copy.menuAction().setVisible(bool(paths))
        local = {}
        for server, kind in paths.items():
            menu = self.copy
            if len(paths) > 1:
                menu = self.copy.addMenu(server.replace("&", "&&"))
            menu.addAction("Copy Server Path").setData(server)
            mapped = mapped_path(folder_path(server), mappings)
            if mapped:
                menu.addAction("Copy Mapped Path").setData(mapped)
                local[mapped] = kind

        self.open.setVisible(bool(local))
        self.open.setMenu(None)
        self.choices.clear()
        if len(local) == 1:
            self.open.setData(next(iter(local.items())))
        elif local:
            for path, kind in local.items():
                self.choices.addAction(path.replace("&", "&&")).setData((path, kind))
            self.open.setMenu(self.choices)
        return local


def folder_stats(data, index):
    folders = data[f"folder{index}"]["folders"]
    if folders:
        files = data[f"files{index}"]["count"]
        times = data[f"modified{index}"]["folders"]
        modified = datetime.fromisoformat(times[0]["mod_time"]) if times else None
        return files, len(folders[0]["sub_folders"]), modified


def folder_properties(files, subfolders, modified):
    rows = [("Server files", str(files)), ("Server subfolders", str(subfolders))]
    if modified:
        rows.append(("Server modified", modified.astimezone().strftime("%x %X")))
    return rows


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
        self.expanded_paths = set()
        self.restored_paths = set()
        self.generation = 0
        self.date_generation = 0
        self.tree = QTreeWidget()
        self.tree.setColumnCount(self.summary_column + 1)
        self.tree.setHeaderHidden(True)
        self.tree.header().setStretchLastSection(False)
        self.tree.header().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.pending_paths = []
        self.folder_stats = {}
        self.server_stats = {}
        self.local_stats = {}
        self.details_timer = QTimer(self, singleShot=True)
        self.details_timer.timeout.connect(self.load_details)
        self.age_timer = QTimer(self, interval=60000)
        self.age_timer.timeout.connect(self.update_ages)
        self.age_timer.timeout.connect(self.refresh_visible)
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
        self.dates.load_details(self, self.pending_paths)
        self.pending_paths.clear()

    def refresh_visible(self):
        if self.isVisible():
            self.refresh_expired()

    def refresh_expired(self):
        if self.dates.expired(self.expiration):
            self.reload_dates()

    def reload_dates(self):
        self.date_generation += 1
        self.expiration = self.dates.expires()
        self.pending_paths = list(self.paths)
        self.details_timer.start()

    def receive_details(self, context, local):
        generation, stats = context
        if generation != self.date_generation:
            return
        with QSignalBlocker(self.tree):
            for path, server in stats.items():
                self.server_stats[path] = server
                folder = local.get(path)
                if folder is not None:
                    self.expiration = min(self.expiration, folder.expires)
                    self.local_stats[path] = folder
                    self.folder_stats[path] = (folder.count, folder.latest())
                    continue
                self.local_stats.pop(path, None)
                if server:
                    files, subfolders, modified = server
                    self.folder_stats[path] = (files + subfolders, modified)
                else:
                    self.folder_stats.pop(path, None)
                    self.paths[path].setText(self.summary_column, "(not indexed)")
                    self.paths[path].setData(
                        self.summary_column, Qt.ItemDataRole.UserRole, None
                    )
        self.update_ages(stats)
        if not self.checkable:
            self.update_details()

    def update_ages(self, paths=None):
        now = datetime.now(UTC)
        with QSignalBlocker(self.tree):
            for path in self.folder_stats if paths is None else paths:
                if path not in self.folder_stats:
                    continue
                count, modified = self.folder_stats[path]
                seconds = (now - modified).total_seconds() if modified else None
                item = self.paths[path]
                item.setText(self.summary_column, folder_summary(count, seconds))
                item.setData(
                    self.summary_column,
                    Qt.ItemDataRole.UserRole,
                    age_unit(seconds) if modified else None,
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


class PathMappingDialog(QDialog):
    def __init__(self, page):
        super().__init__(page)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("Add path mapping")
        self.resize(480, 360)
        self.client = api.Stash(self)
        self.url, self.key = page.url, page.key
        layout = QVBoxLayout(self)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabel("Server path")
        self.tree.header().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.tree.header().setStretchLastSection(False)
        self.tree.itemExpanded.connect(self.expand)
        layout.addWidget(self.tree)
        self.copy_children(page.tree.invisibleRootItem(), self.tree)

        row = QHBoxLayout()
        self.local = QLineEdit()
        self.local.setReadOnly(True)
        self.local.setPlaceholderText("Computer path")
        self.browse = QPushButton("Browse...")
        self.browse.clicked.connect(self.choose_folder)
        row.addWidget(self.local)
        row.addWidget(self.browse)
        layout.addLayout(row)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save
            | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.save = buttons.button(QDialogButtonBox.StandardButton.Save)
        self.tree.itemSelectionChanged.connect(self.update_save)
        self.local.textChanged.connect(self.update_save)
        self.update_save()

    def add_folder(self, parent, path):
        item = QTreeWidgetItem(parent, [path])
        item.setChildIndicatorPolicy(QTreeWidgetItem.ChildIndicatorPolicy.ShowIndicator)

    def copy_children(self, source, target):
        for index in range(source.childCount()):
            self.add_folder(target, source.child(index).text(self.parent().path_column))

    def select_folder(self, source):
        branch = []
        while source.parent() is not None:
            branch.append(source)
            source = source.parent()
        item = self.tree.topLevelItem(source.treeWidget().indexOfTopLevelItem(source))
        for child in reversed(branch):
            item.setChildIndicatorPolicy(
                QTreeWidgetItem.ChildIndicatorPolicy.DontShowIndicatorWhenChildless
            )
            self.copy_children(source, item)
            item.setExpanded(True)
            item = item.child(source.indexOfChild(child))
            source = child
        self.tree.setCurrentItem(item)
        self.tree.scrollToItem(item)

    def expand(self, item):
        if (
            item.childIndicatorPolicy()
            == QTreeWidgetItem.ChildIndicatorPolicy.ShowIndicator
        ):
            item.setChildIndicatorPolicy(
                QTreeWidgetItem.ChildIndicatorPolicy.DontShowIndicatorWhenChildless
            )

            def populate(data):
                for path in data["directory"]["directories"]:
                    self.add_folder(item, path)

            self.client.send(
                self.url, self.key, api.DIRECTORY, {"path": item.text(0)}, populate
            )

    def choose_folder(self):
        path = QFileDialog.getExistingDirectory(
            self, "Select computer folder", self.local.text()
        )
        if path:
            self.local.setText(path)

    def update_save(self):
        self.save.setEnabled(bool(self.tree.selectedItems() and self.local.text()))


def mapping_matches(local, directories):
    if not Path(local).is_dir():
        return False

    def names(values):
        return {
            name.casefold()
            for name in values
            if not name.startswith((".", "$"))
            and name.casefold() != "system volume information"
        }

    server = names(folder_path(path).name for path in directories)
    with os.scandir(local) as entries:
        computer = names(entry.name for entry in entries if entry.is_dir())
    return server == computer


class PathMappings(QGroupBox):
    changed = Signal()
    checked = Signal(str, object, bool)

    def __init__(self, page):
        super().__init__("Path Mappings", page)
        self.page = page
        self.settings = page.settings
        layout = QVBoxLayout(self)
        self.table = QTreeWidget()
        self.table.setRootIsDecorated(False)
        self.pending = {}
        self.valid = {}
        self.checked.connect(self.apply_check)
        self.table.setHeaderLabels(["Server path", "Computer path", "Valid"])
        self.table.header().setStretchLastSection(False)
        self.table.header().setSectionsMovable(True)
        self.table.header().setFirstSectionMovable(True)
        self.table.header().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.table.setColumnWidth(0, 220)
        self.table.setColumnWidth(1, 260)
        self.table.setColumnWidth(2, 70)
        self.table.sortItems(0, Qt.SortOrder.AscendingOrder)
        self.table.setSortingEnabled(True)
        self.table.setMinimumHeight(
            self.table.header().sizeHint().height()
            + 4 * self.table.fontMetrics().height()
        )
        layout.addWidget(self.table)
        row = QHBoxLayout()
        layout.addLayout(row)
        self.add_button = QPushButton("Add...")
        self.add_button.clicked.connect(lambda: self.add_mapping())
        self.remove_button = QPushButton("Remove")
        self.remove_button.clicked.connect(self.remove_mapping)
        row.addWidget(self.add_button)
        row.addWidget(self.remove_button)
        self.menu = QMenu(self)
        self.add_action = self.menu.addAction(
            self.add_button.text(), self.add_button.click
        )
        self.remove_action = self.menu.addAction(
            self.remove_button.text(), self.remove_button.click
        )
        self.path_actions = PathActions(self.menu)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self.context_menu)
        self.table.itemSelectionChanged.connect(self.update_actions)

    def reset(self):
        self.pending.clear()
        self.valid.clear()
        self.table.clear()
        self.update_actions()

    def load(self, uid):
        self.setting = mappings_key(uid)
        for server, local in path_mappings(self.settings, uid).items():
            self.check(QTreeWidgetItem(self.table, [server, local]))
        self.changed.emit()

    def check(self, item):
        server, local = item.text(0), item.text(1)
        item.setText(2, "")
        item.setTextAlignment(2, Qt.AlignmentFlag.AlignCenter)
        self.valid.pop(server, None)
        token = object()
        self.pending[server] = token

        def receive(data):
            directories = data["directory"]["directories"]

            def compare():
                self.checked.emit(server, token, mapping_matches(local, directories))

            QThreadPool.globalInstance().start(compare)

        window = self.page.host
        window.client.send(
            window.instances.currentText(),
            window.key,
            api.DIRECTORY,
            {"path": server},
            receive,
        )

    def apply_check(self, server, token, valid):
        if self.pending.get(server) is not token:
            return
        del self.pending[server]
        item = self.table.findItems(server, Qt.MatchFlag.MatchCaseSensitive)[0]
        item.setText(2, "✓" if valid else "✗")
        if valid:
            self.valid[server] = item.text(1)
        if not self.pending:
            self.changed.emit()

    def update_actions(self):
        can_add = bool(self.page.paths)
        can_remove = bool(self.table.selectedItems())
        self.add_button.setEnabled(can_add)
        self.add_action.setEnabled(can_add)
        self.remove_button.setEnabled(can_remove)
        self.remove_action.setEnabled(can_remove)

    def context_menu(self, point):
        item = self.table.itemAt(point)
        self.table.setCurrentItem(item)
        self.path_actions.prepare(
            {item.text(0): "Folder"} if item else {}, self.page.host.history.mappings
        )
        self.menu.popup(self.table.viewport().mapToGlobal(point))

    def add_mapping(self, source=None):
        dialog = PathMappingDialog(self.page)
        if source is not None:
            dialog.select_folder(source)

        def save():
            server = dialog.tree.selectedItems()[0].text(0)
            matches = self.table.findItems(server, Qt.MatchFlag.MatchCaseSensitive)
            item = matches[0] if matches else QTreeWidgetItem(self.table, [server])
            item.setText(1, dialog.local.text())
            self.table.setCurrentItem(item)
            self.check(item)
            self.persist()

        dialog.accepted.connect(save)
        dialog.open()

    def remove_mapping(self):
        server = self.table.currentItem().text(0)
        self.pending.pop(server, None)
        self.valid.pop(server, None)
        self.table.takeTopLevelItem(
            self.table.indexOfTopLevelItem(self.table.currentItem())
        )
        self.persist()

    def persist(self):
        items = (
            self.table.topLevelItem(i) for i in range(self.table.topLevelItemCount())
        )
        self.settings.setValue(
            self.setting, {item.text(0): item.text(1) for item in items}
        )
        self.settings.sync()
        self.changed.emit()


class Paths(QWidget, FolderBrowser):
    details_changed = Signal()

    def __init__(self, window):
        super().__init__()
        self.client = window.client
        self.settings = window.settings
        self.host = window
        self.cancelled = Event()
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
        layout.addWidget(self.tree, 2)
        buttons = QHBoxLayout()
        layout.addLayout(buttons)
        self.collapse_button = QPushButton("Collapse All")
        self.collapse_button.clicked.connect(self.collapse_all)
        buttons.addWidget(self.collapse_button)
        self.expand_button = QPushButton("Expand to favourites")
        self.expand_button.clicked.connect(self.expand_to_favorites)
        buttons.addWidget(self.expand_button)
        self.mappings = PathMappings(self)
        layout.addWidget(self.mappings, 1)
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
        self.add_mapping_action = self.menu.addAction(
            "Add Mapping...", lambda: self.mappings.add_mapping(self.context_item)
        )
        self.path_actions = PathActions(self.menu)
        self.reset()

    def reset(self):
        self.generation += 1
        self.date_generation += 1
        self.cancelled.set()
        self.cancelled = Event()
        self.loaded = False
        self.details_timer.stop()
        self.age_timer.stop()
        self.tree.clear()
        self.expanded_paths.clear()
        self.expand_button.setEnabled(False)
        self.paths.clear()
        self.mappings.reset()
        self.folder_stats.clear()
        self.server_stats.clear()
        self.local_stats.clear()
        self.pending_paths.clear()
        self.folder_times = None
        self.loading_times = False
        self.visible_paths = None
        self.filter_status.hide()
        self.path_filter.setCurrentIndex(0)
        self.update_details()

    def clear_dates(self):
        self.cancelled.set()
        self.cancelled = Event()
        self.date_generation += 1
        self.details_timer.stop()
        self.expiration = self.dates.expires()
        self.pending_paths = list(self.paths)
        self.folder_times = None
        self.loading_times = False
        self.local_stats.clear()
        self.server_stats.clear()
        self.folder_stats.clear()
        self.path_filter.setCurrentIndex(0)
        self.apply_filter()
        with QSignalBlocker(self.tree):
            for item in self.paths.values():
                item.setText(self.summary_column, "")
                item.setData(self.summary_column, Qt.ItemDataRole.UserRole, None)

    def load_details(self):
        if not self.mappings.pending:
            super().load_details()

    def reload_dates(self):
        self.cancelled.set()
        self.cancelled = Event()
        self.dates = self.host.dates
        self.folder_times = None
        self.loading_times = False
        super().reload_dates()
        self.change_filter()

    def change_filter(self):
        if self.path_filter.currentData() and self.folder_times is None:
            if self.pending_paths:
                self.details_timer.start()
            self.filter_status.setText("Loading folder dates…")
            self.filter_status.show()
            if not self.loading_times and self.roots:
                self.loading_times = True
                self.dates.load_filter(self, self.roots, self.cancelled)
            return
        self.apply_filter()

    def receive_times(self, generation, dates):
        if generation != self.date_generation:
            return
        self.loading_times = False
        self.folder_times = dates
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
                if isinstance(modified, datetime):
                    matches = age_unit((now - modified).total_seconds()) == unit
                else:
                    self.expiration = min(self.expiration, modified.expires)
                    matches = modified.matches(unit, now)
                if matches:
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
        self.dates = self.host.dates
        self.expiration = self.dates.expires()
        self.roots = []
        self.url, self.key = url, key
        self.setting = favorite_paths_key(uid)
        self.favorites = set(self.settings.value(self.setting, type=list))
        self.set_active(True)

        def populate(data):
            for root in data["configuration"]["general"]["stashes"]:
                self.roots.append(folder_path(root["path"]))
                self.add_folder(self.tree, root["path"])
            self.change_filter()
            self.expand_button.setEnabled(bool(self.favorites))
            self.mappings.update_actions()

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
            self.path_actions.prepare(
                {item.text(1): "Folder"}, self.host.history.mappings
            )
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
        self.details_changed.emit()

    def properties(self):
        selected = self.selected_paths()
        rows = []
        if len(selected) == 1:
            path = selected.pop()
            rows.append(("Server Path", path))
            if self.server_stats.get(path):
                rows.extend(folder_properties(*self.server_stats[path]))
            elif path in self.server_stats:
                rows.append(("Indexed", "No"))
        elif selected:
            rows.extend(list_rows("Path", "Paths", sorted(selected)))
            rows.append(("Favorites", str(len(selected & self.favorites))))
        return rows
