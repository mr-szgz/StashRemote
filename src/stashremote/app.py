import json
import sys
from collections import Counter, deque
from dataclasses import replace
from datetime import UTC, datetime
from difflib import SequenceMatcher
from importlib.metadata import distribution, version
from pathlib import Path

import keyring
import qt_themes
from platformdirs import user_runtime_path
from PySide6.QtCore import (
    QCollator,
    QEvent,
    QSignalBlocker,
    Qt,
    QThreadPool,
    QTimer,
    QUrl,
    Signal,
)
from PySide6.QtGui import QColor, QDesktopServices, QIcon, QImage, QPixmap
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDockWidget,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QSlider,
    QSplitter,
    QStyle,
    QSystemTrayIcon,
    QTabBar,
    QTabWidget,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from . import api, windows_files
from .date_store import DateStore
from .dates import ModificationDates
from .history import TASK_LOG_LIMIT, Follow, History, PerformerFilter, log_paths
from .instance import Instance
from .management import ApplicationSettings, InstanceSettings, Plugins
from .notifications import Notifications, notification_text
from .paths import (
    PathActions,
    Paths,
    folder_path,
    folder_properties,
    folder_stats,
    mapped_path,
    path_mappings,
)
from .performers import (
    PerformerEditor,
    Performers,
    QuickTagScenes,
    launch_performer,
    performer_label,
)
from .profiles import (
    APP,
    Instances,
    SessionSettings,
    credentials,
    preferences,
    save_recent_performers,
)
from .properties import PropertyList, list_rows, list_summary
from .tasks import Tasks, task_properties
from .updates import UpdateDialog


def table(labels):
    view = QTreeWidget()
    view.setRootIsDecorated(False)
    view.setUniformRowHeights(True)
    view.setHeaderLabels(labels)
    view.header().setStretchLastSection(False)
    return view


class RecentPerformerItem(QTreeWidgetItem):
    def __lt__(self, other):
        tree = self.treeWidget()
        column = tree.sortColumn()
        if 3 <= column <= 5:
            left = self.data(column, Qt.ItemDataRole.UserRole)
            right = other.data(column, Qt.ItemDataRole.UserRole)
            return (left is not None, left) < (right is not None, right)
        return tree.collator.compare(self.text(column), other.text(column)) < 0

    def set_date(self, column, value):
        self.setData(
            column, Qt.ItemDataRole.UserRole, datetime.fromisoformat(value).timestamp()
        )
        self.setText(column, timestamp(value))


class RecentPerformersDock(QDockWidget):
    def __init__(self, host):
        super().__init__("Recent Performers", host)
        self.setObjectName("recentPerformers")
        self.host = host
        self.setWidget(QWidget())
        layout = QVBoxLayout(self.widget())
        layout.setContentsMargins(0, 0, 0, 0)
        self.items = {}
        self.listing = table(
            [
                "Performer",
                "Aliases",
                "ID",
                "Date Created",
                "Last Modified",
                "Added Date",
                "Scene Count",
                "Image Count",
            ]
        )
        self.listing.collator = QCollator()
        self.listing.collator.setNumericMode(True)
        self.listing.collator.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.listing.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        header = self.listing.header()
        header.setSectionsMovable(True)
        header.setFirstSectionMovable(True)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        for column, width in enumerate((135, 110, 55, 180, 180, 180, 110, 110)):
            header.resizeSection(column, width)
        self.listing.sortItems(-1, Qt.SortOrder.AscendingOrder)
        self.listing.setSortingEnabled(True)
        layout.addWidget(self.listing, 1)
        buttons = QHBoxLayout()
        layout.addLayout(buttons)
        self.remove_button = QPushButton("Remove Selected")
        self.clear_button = QPushButton("Clear All")
        self.remove_button.clicked.connect(self.remove_selected)
        self.clear_button.clicked.connect(self.clear_all)
        self.menu = QMenu(self.listing)
        self.menu.addAction(
            "Open in New Performers Tab",
            lambda: host.new_performers_tab(self.target["id"]),
        )
        self.menu.addAction(
            "Launch Performer", lambda: launch_performer(host, self.target["id"])
        )
        self.menu.addAction("Edit Performer", lambda: host.edit_performer(self.target))
        for button in (self.remove_button, self.clear_button):
            buttons.addWidget(button)
            self.menu.addAction(button.text(), button.click)
        self.fetch_button = QPushButton("Fetch Data")
        buttons.addWidget(self.fetch_button)
        self.fetch_button.clicked.connect(lambda: self.fetch(counts=True))
        self.listing.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.listing.customContextMenuRequested.connect(self.context_menu)
        self.listing.itemSelectionChanged.connect(self.selection)
        host.history.performers_changed.connect(self.refresh)

    def selection(self):
        self.remove_button.setEnabled(bool(self.listing.selectedItems()))
        self.clear_button.setEnabled(bool(self.listing.topLevelItemCount()))
        self.fetch_button.setEnabled(bool(self.items))
        remove, clear = self.menu.actions()[-2:]
        remove.setEnabled(self.remove_button.isEnabled())
        clear.setEnabled(self.clear_button.isEnabled())

    def context_menu(self, point):
        item = self.listing.itemAt(point)
        if item is None:
            return
        self.target = item.person
        if not item.isSelected():
            self.listing.setCurrentItem(item)
        self.menu.popup(self.listing.viewport().mapToGlobal(point))

    def refresh(self, people):
        self.people = people
        previous = self.items
        self.items = {}
        selected = {item.text(2) for item in self.listing.selectedItems()}
        with QSignalBlocker(self.listing):
            self.listing.setSortingEnabled(False)
            while self.listing.topLevelItemCount():
                self.listing.takeTopLevelItem(0)
            for person in people:
                uid = person["id"]
                item = previous[uid] if uid in previous else RecentPerformerItem()
                self.items[uid] = item
                item.person = person
                name = performer_label(person)
                aliases = person["alias_list"]
                item.setText(0, name)
                item.setText(1, ", ".join(aliases))
                item.setText(2, uid)
                item.setToolTip(0, name)
                item.setToolTip(1, "\n".join(aliases))
                if "added_at" in person:
                    item.set_date(5, person["added_at"])
                self.listing.addTopLevelItem(item)
                item.setSelected(uid in selected)
            self.listing.setSortingEnabled(True)
        self.selection()
        if self.items and self.host.instances.currentIndex() >= 0:
            self.fetch(counts=False)

    def fetch(self, *, counts):
        items = self.items
        request = self.date_request = object()
        if counts:
            self.count_request = request

        def receive(data):
            for person in data["findPerformers"]["performers"]:
                uid = person["id"]
                if items[uid] is not self.items.get(uid):
                    continue
                item = items[uid]
                if request is self.date_request:
                    item.set_date(3, person["created_at"])
                    item.set_date(4, person["updated_at"])
                if counts and request is self.count_request:
                    item.setData(6, Qt.ItemDataRole.DisplayRole, person["scene_count"])
                    item.setData(7, Qt.ItemDataRole.DisplayRole, person["image_count"])

        self.host.client.send(
            self.host.instances.currentText(),
            self.host.key,
            api.RECENT_PERFORMERS,
            {"ids": list(items), "counts": counts},
            receive,
        )

    def save(self, people):
        save_recent_performers(self.host.settings, self.host.history.uid, people)
        self.host.settings.sync()
        self.host.history.refresh_performers()
        self.host.update_details()

    def remove_selected(self):
        ids = {item.text(2) for item in self.listing.selectedItems()}
        self.save([p for p in self.people if p["id"] not in ids])

    def clear_all(self):
        button = QMessageBox.StandardButton
        if (
            QMessageBox.question(
                self,
                "Clear Recent Performers",
                "Clear all recent performers for this instance?",
                button.Yes | button.No,
                button.No,
            )
            == button.Yes
        ):
            self.save([])


class LogItem(QTreeWidgetItem):
    def __init__(self, values, mappings):
        self.seen = datetime.fromisoformat(values[0])
        super().__init__([self.seen.astimezone().strftime("%x %X"), *values[1:]])
        message = values[-1]
        self.setToolTip(len(values) - 1, message)
        self.paths = {
            raw: kind for kind, raw in log_paths(message, include_parents=False)
        }
        self.server_column = len(values)
        self.set_paths(self.server_column, list(self.paths))
        self.update_mapping(mappings)

    def set_paths(self, column, paths):
        self.setText(column, ", ".join(paths))
        self.setToolTip(column, "\n".join(paths))

    def update_mapping(self, mappings):
        local = []
        self.media = None
        folder = None
        for path, kind in self.paths.items():
            mapped = mapped_path(folder_path(path), mappings)
            if kind == "Folder" and (folder is None or (mapped and not folder[2])):
                folder = kind, path, mapped
            if mapped:
                local.append(mapped)
                if kind in ("Image", "Video") and self.media is None:
                    self.media = kind, path, mapped
        if self.media is None:
            self.media = folder
        self.set_paths(self.server_column + 1, local)


STASH_LOG_LIMIT = 1000


class LogPanel(QWidget):
    def __init__(self, history, labels, reload, clear):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        actions = self.actions_row = QHBoxLayout()
        layout.addLayout(actions)
        self.performer_filter = PerformerFilter()
        history.performers_changed.connect(self.performer_filter.refresh)
        self.performer_filter.changed.connect(self.apply_filter)
        actions.addWidget(self.performer_filter, 1)
        self.logs = table([*labels, "Server Path", "Mapped Path"])
        widths = {
            "Time": 180,
            "Level": 85,
            "ID": 70,
            "Task": 180,
            "Message": 320,
            "Filename": 200,
        }
        for column, label in enumerate(labels):
            self.logs.setColumnWidth(column, widths[label])
        self.logs.setColumnWidth(len(labels), 240)
        self.logs.setColumnWidth(len(labels) + 1, 240)
        history.mappings_changed.connect(self.update_mappings)
        layout.addWidget(self.logs)
        self.refresh_output = QPushButton("Refresh")
        self.refresh_output.clicked.connect(reload)
        actions.addWidget(self.refresh_output)
        self.copy_output = QPushButton("Copy Output")
        self.copy_output.clicked.connect(self.copy_logs)
        actions.addWidget(self.copy_output)
        self.clear_output = QPushButton("Clear Output")
        self.clear_output.clicked.connect(clear)
        actions.addWidget(self.clear_output)
        self.history = history
        self.menu = QMenu(self)
        self.menu.addMenu(history.path_actions.copy)
        self.menu.addAction(history.path_actions.open)
        self.menu.addMenu(history.quick_tag_menu)
        self.menu.addMenu(history.open_performer_menu)
        self.menu.addMenu(history.edit_performer_menu)
        for button in (
            self.refresh_output,
            self.copy_output,
            self.clear_output,
        ):
            action = self.menu.addAction(button.text(), button.click)
            if button == self.refresh_output:
                self.refresh_action = action
        self.follow = Follow(self.logs, self.menu)
        actions.addWidget(self.follow)
        self.logs.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.logs.customContextMenuRequested.connect(self.context_menu)

    def insert_log(self, index, *entry):
        self.insert_logs(index, [entry])
        self.follow.reveal()

    def insert_logs(self, index, entries):
        self.insert_items(index, [self.make_item(entry) for entry in entries])

    def make_item(self, entry):
        return LogItem(entry, self.history.mappings)

    def insert_items(self, index, items):
        self.logs.insertTopLevelItems(index, items)
        for item in items:
            self.filter_item(item)

    def update_logs(self, previous, current):
        scroll = self.logs.verticalScrollBar()
        position = scroll.value()
        # Occurrence numbers distinguish identical messages. Work backwards
        # so each edit uses the original row offsets.
        selected = self.logs.selectedItems()
        if selected:
            identity = previous[self.logs.indexOfTopLevelItem(selected[0])]
        changes = SequenceMatcher(None, previous, current, autojunk=False)
        for op, start, end, first, last in reversed(changes.get_opcodes()):
            if op == "equal":
                continue
            if end > start:
                self.logs.model().removeRows(start, end - start)
            if last > first:
                self.insert_logs(start, (key for key, _ in current[first:last]))
        if selected and identity in current:
            self.logs.setCurrentItem(self.logs.topLevelItem(current.index(identity)))
        scroll.setValue(position)
        self.follow.reveal()

    def matches(self, item):
        return self.performer_filter.matches(item, item.server_column)

    def filter_item(self, item):
        hidden = not self.matches(item)
        if hidden and item.isSelected():
            item.setSelected(False)
        item.setHidden(hidden)

    def apply_filter(self):
        for index in range(self.logs.topLevelItemCount()):
            self.filter_item(self.logs.topLevelItem(index))
        self.follow.reveal()

    def update_mappings(self):
        for index in range(self.logs.topLevelItemCount()):
            item = self.logs.topLevelItem(index)
            item.update_mapping(self.history.mappings)
            self.filter_item(item)
        self.follow.reveal()

    def context_menu(self, point):
        item = self.logs.itemAt(point)
        paths = {}
        if item is not None:
            self.logs.setCurrentItem(item)
            paths = item.paths
        self.history.prepare_path_actions(paths)
        self.refresh_action.setEnabled(self.refresh_output.isEnabled())
        self.menu.popup(self.logs.viewport().mapToGlobal(point))

    def copy_logs(self):
        rows = []
        for index in range(self.logs.topLevelItemCount()):
            item = self.logs.topLevelItem(index)
            if item.isHidden():
                continue
            rows.append("\t".join(item.text(i) for i in range(self.logs.columnCount())))
        QApplication.clipboard().setText("\n".join(rows))


OSHASH_CAUSE = "cannot calculate oshash for non-readcloser"


def recognized_error(level, message):
    return level.casefold() == "error" and message.endswith(OSHASH_CAUSE)


class ServerLogPanel(LogPanel):
    def __init__(self, history, refresh, *, analyzed=False):
        self.analyzed = analyzed
        labels = (
            ["Time", "Message", "Filename"]
            if analyzed
            else ["Time", "Level", "Message"]
        )

        def reload():
            self.cleared = Counter()
            refresh()

        super().__init__(history, labels, reload, self.clear_output_rows)

    def clear_output_rows(self):
        self.cleared = self.entries
        self.snapshot = ()
        self.logs.clear()

    def reset(self):
        self.entries = Counter()
        self.clear_output_rows()

    def display(self, occurrences, counts):
        self.entries = counts
        self.cleared = self.cleared & counts
        visible = []
        for key, number in occurrences:
            if number > self.cleared[key]:
                visible.append((key, number))
                if len(visible) == STASH_LOG_LIMIT:
                    break
        snapshot = tuple(visible)
        changed = self.snapshot != snapshot
        if changed:
            self.update_logs(self.snapshot, snapshot)
            self.snapshot = snapshot
        return changed

    def make_item(self, entry):
        item = super().make_item(entry)
        if self.analyzed:
            message = f"Failed to calculate OSHash fingerprint: {OSHASH_CAUSE}"
            item.setText(1, message)
            item.setToolTip(1, message)
            item.set_paths(2, [folder_path(path).name for path in item.paths])
        return item


class TaskLogPanel(LogPanel):
    def __init__(self, history, reload):
        super().__init__(
            history,
            ["Time", "ID", "Task", "Message"],
            reload,
            lambda: self.logs.clear(),
        )
        self.run = None
        self.clear_run = QPushButton("Show All Tasks")
        self.clear_run.hide()
        self.clear_run.clicked.connect(lambda: self.filter_run(None))
        self.actions_row.insertWidget(1, self.clear_run)

    def filter_run(self, run):
        self.run = run
        self.clear_run.setVisible(run is not None)
        self.apply_filter()

    def insert_tasks(self, entries):
        items = []
        for time, job, added, task, message in entries:
            item = LogItem([time, job, task, message], self.history.mappings)
            item.run = job, added
            items.append(item)
        self.insert_items(0, items)

    def matches(self, item):
        return (self.run is None or item.run == self.run) and super().matches(item)


def elapsed_text(seconds):
    hours, remainder = divmod(seconds, 3600)
    minutes, seconds_part = divmod(remainder, 60)
    return f"{hours:02}:{minutes:02}:{seconds_part:02}"


class TaskProgress(QProgressBar):
    def text(self):
        # Qt normally suppresses text for indeterminate progress.
        if self.maximum() == 0:
            return self.format()
        return super().text()


class RunningTask(QWidget):
    clicked = Signal()

    def __init__(self):
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        self.bar = TaskProgress()
        self.bar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.bar.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.log = QLabel()
        self.log.setTextFormat(Qt.TextFormat.PlainText)
        self.log.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.log.setIndent(
            self.style().pixelMetric(QStyle.PixelMetric.PM_LayoutHorizontalSpacing)
        )
        row.setSpacing(0)
        row.addWidget(self.bar, 1)
        row.addWidget(self.log, 1)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        for widget in (self.bar, self.log):
            widget.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.started = None
        self.hide()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(
            event.position().toPoint()
        ):
            self.clicked.emit()
        else:
            super().mouseReleaseEvent(event)

    def track(self, jobs, *, stash_entry=None):
        running = [job for job in jobs if job["status"] == "RUNNING"]
        if not running:
            self.hide()
            self.started = None
            self.run = None
            self.stash_entry = None
            self.message = ""
            self.bar.reset()
            self.log.clear()
            self.bar.setFormat("")
            return
        job = min(running, key=lambda job: datetime.fromisoformat(job["startTime"]))
        self.started = datetime.fromisoformat(job["startTime"])
        progress = job["progress"]
        if progress is None:
            self.bar.setRange(0, 0)
            self.prefix = ""
        else:
            self.bar.setRange(0, 1000)
            self.bar.setValue(round(progress * 1000))
            self.prefix = f"{progress:.1%} "
        self.run = job["id"], job["addTime"]
        self.stash_entry = stash_entry
        if stash_entry is None:
            self.message = job["subTasks"][-1] if job["subTasks"] else ""
        else:
            entry, _ = stash_entry
            self.message = entry[2]
        self.log.setText(" ".join(self.message.splitlines()))
        self.tick(datetime.now(UTC))
        self.show()

    def tick(self, now):
        if self.started is not None:
            duration = elapsed_text(int((now - self.started).total_seconds()))
            self.bar.setFormat(self.prefix + duration)


class QueueItem(QTreeWidgetItem):
    notified_at = None

    def update_duration(self, now):
        job = self.job
        seconds = None
        duration = ""
        if job["startTime"] and (
            job["endTime"] or job["status"] in {"RUNNING", "STOPPING"}
        ):
            start = datetime.fromisoformat(job["startTime"])
            end = datetime.fromisoformat(job["endTime"]) if job["endTime"] else now
            seconds = int((end - start).total_seconds())
            duration = elapsed_text(seconds)
        self.sort_keys[6] = (seconds is not None, seconds)
        self.setText(6, duration)

    def __lt__(self, other):
        column = self.treeWidget().sortColumn()
        return self.sort_keys[column] < other.sort_keys[column]


def timestamp(value):
    return datetime.fromisoformat(value).astimezone().strftime("%x %X")


def local_timestamp(ns):
    return datetime.fromtimestamp(ns // 1_000_000_000).strftime("%x %X")


def local_properties(record, dates):
    rows = [
        ("Local created", local_timestamp(record.created_ns)),
        ("Local modified", local_timestamp(record.modified_ns)),
    ]
    if record.is_directory:
        folder = dates.directory(Path(record.path))
        dates.flush()
        if folder is not None:
            rows.append(("Local items", f"{folder.count:,}"))
            if folder.times:
                rows.append(("Latest file change", local_timestamp(folder.times[-1])))
    else:
        rows.append(("Local size", f"{record.size:,} bytes"))
    return rows


class ImagePreview(QLabel):
    def __init__(self):
        super().__init__()
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMinimumHeight(64)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)

    def set_image(self, image):
        self.source = QPixmap.fromImage(image)
        self.scale_image()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.isVisible():
            self.scale_image()

    def scale_image(self):
        self.setPixmap(
            self.source.scaled(
                self.size(),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        )


class VideoPreview(QWidget):
    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        video = QVideoWidget()
        video.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        layout.addWidget(video, 1)
        controls = QHBoxLayout()
        layout.addLayout(controls)
        self.toggle = QToolButton(text="Play")
        controls.addWidget(self.toggle)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setAccessibleName("Video position")
        self.slider.setRange(0, 0)
        controls.addWidget(self.slider)

        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.player.setAudioOutput(self.audio)
        self.player.setVideoOutput(video)
        self.player.durationChanged.connect(self.slider.setMaximum)
        self.player.positionChanged.connect(self.update_position)
        self.player.playingChanged.connect(self.update_button)
        self.toggle.clicked.connect(self.toggle_playback)
        self.slider.actionTriggered.connect(self.seek)

    def update_button(self, playing):
        self.toggle.setText("Pause" if playing else "Play")

    def toggle_playback(self):
        if self.player.isPlaying():
            self.player.pause()
        else:
            self.player.play()

    def update_position(self, position):
        if not self.slider.isSliderDown():
            self.slider.setValue(position)

    def seek(self):
        self.player.setPosition(self.slider.sliderPosition())

    def hideEvent(self, event):
        if self.player.isPlaying():
            self.player.pause()
        super().hideEvent(event)


class DetailsDock(QDockWidget):
    preview_ready = Signal(int, QImage)
    local_ready = Signal(int, list, bool)

    def __init__(self, parent):
        super().__init__("Details", parent)
        self.setObjectName("details")
        splitter = QSplitter(Qt.Orientation.Vertical)
        self.setWidget(splitter)
        splitter.setChildrenCollapsible(False)
        self.media = QWidget()
        layout = QVBoxLayout(self.media)
        layout.setContentsMargins(0, 0, 0, 0)
        self.preview = ImagePreview()
        self.preview.hide()
        layout.addWidget(self.preview)
        self.video = None
        self.local_path = ""
        self.host = parent
        self.selection_key = None
        self.loading_details = False
        self.serial = 0
        self.local_ready.connect(self.show_local)
        self.worker = QThreadPool(self)
        self.worker.setMaxThreadCount(1)
        self.preview_ready.connect(self.show_preview)
        self.properties = PropertyList()
        self.performer_menu = QMenu(self.properties)
        self.properties.itemClicked.connect(self.follow_performer)
        self.path_menu = QMenu(self.properties)
        self.path_actions = PathActions(self.path_menu)
        self.properties.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.properties.customContextMenuRequested.connect(self.path_context_menu)
        splitter.addWidget(self.media)
        splitter.addWidget(self.properties)
        splitter.setSizes([200, 300])
        self.media.hide()

    def follow_performer(self, item, column):
        performer = item.data(1, Qt.ItemDataRole.UserRole)
        if column == 1 and performer:
            self.host.open_performer(performer)

    def path_context_menu(self, point):
        item = self.properties.itemAt(point)
        if item is None:
            return
        label, value = item.text(0), item.text(1)
        performer = item.data(1, Qt.ItemDataRole.UserRole)
        if label == "Performer" and self.selection_key[3]:
            performer = self.selection_key[3]
        if performer or (label == "Performers" and self.matches):
            menu = self.performer_menu
            menu.clear()
            for title, callback in (
                ("Quick Tag", self.host.open_quick_tag),
                ("Open in Performers", self.host.open_performer),
                ("Edit Performer", self.host.edit_performer),
            ):
                if performer:
                    menu.addAction(
                        title, lambda checked=False, fn=callback: fn(performer)
                    )
                else:
                    choices = menu.addMenu(title)
                    for match in self.matches.values():
                        choices.addAction(
                            performer_label(match).replace("&", "&&"),
                            lambda checked=False, fn=callback, p=match: fn(p),
                        )
            menu.popup(self.properties.viewport().mapToGlobal(point))
            return
        field, _, number = label.partition(" ")
        paths = {}
        if label in ("Server Path", "Mapped Path"):
            paths = self.server_paths
        elif label in ("Paths", "Files") and value.isdecimal():
            start = self.properties.indexOfTopLevelItem(item) + 1
            kind = "Folder" if label == "Paths" else "File"
            paths = {path: kind for _, path in self.rows[start : start + int(value)]}
        elif field in ("Path", "File") and (not number or number.isdecimal()):
            paths[value] = "Folder" if field == "Path" else "File"
        elif item.parent() or label == "Recent Logs":
            messages = [value] if item.parent() else self.property_group[2]
            paths = {
                raw: kind
                for message in messages
                for kind, raw in log_paths(message, include_parents=False)
            }
        self.path_actions.prepare(paths, self.host.history.mappings)
        if paths:
            self.path_menu.popup(self.properties.viewport().mapToGlobal(point))

    def show_preview(self, serial, image):
        if self.serial == serial:
            self.preview.set_image(image)
            self.preview.show()
            self.media.show()

    def show_performer(self, performer):
        self.show_details(
            [
                ("ID", performer["id"]),
                ("Performer", performer_label(performer)),
                *list_rows("Alias", "Aliases", performer["alias_list"]),
                *(
                    list_rows("Tag", "Tags", [tag["name"] for tag in performer["tags"]])
                    if "tags" in performer
                    else []
                ),
            ],
            performer=performer,
        )

    def request_selection(self):
        # The current selection is also the only pending lookup. A slow
        # server must not accumulate requests for every row we pass.
        if self.loading_details:
            return
        _, history, _, performer = self.selection_key
        if history or performer:
            self.loading_details = True
            if history:
                kind, path, _ = history
                self.request_server(self.serial, kind, path)
            else:
                self.request_portrait(performer)

    def finish_lookup(self, serial):
        self.loading_details = False
        if serial != self.serial:
            self.request_selection()
            return False
        return True

    def request_portrait(self, performer):
        serial = self.serial
        client = self.host.client
        url, key = self.host.instances.currentText(), self.host.key

        def display(data):
            if not self.finish_lookup(serial):
                return
            image = QImage.fromData(data)
            if not image.isNull():
                self.show_preview(serial, image)

        def load(path):
            if serial == self.serial and path:
                client.portrait(url, key, path, display)
            else:
                self.finish_lookup(serial)

        if "image_path" in performer:
            load(performer["image_path"])
        else:
            client.send(
                url,
                key,
                api.PERFORMER_IMAGE,
                {"id": performer["id"]},
                lambda data: load(data["findPerformer"]["image_path"]),
            )

    def show_details(
        self,
        rows,
        local="",
        history=None,
        *,
        group=None,
        performer=None,
        paths=(),
        cast=None,
    ):
        self.property_group = group
        self.links = {}
        self.rows = list(rows)
        self.server_paths = (
            {history[1]: history[0]}
            if history
            else {path: "Folder" for label, path in rows if label == "Server Path"}
        )
        sources = set(paths) | set(self.server_paths)
        for label, value in rows:
            field, _, number = label.partition(" ")
            if field in ("Path", "File") and (not number or number.isdecimal()):
                sources.add(value)
        if group:
            sources.update(
                path
                for message in group[2]
                for _, path in log_paths(message, include_parents=False)
            )
        names = [
            *sources,
            local,
            *(
                mapped_path(folder_path(path), self.host.history.mappings)
                for path in sources
            ),
        ]
        self.matches = (
            self.host.history.matching_performers(names) if sources or local else {}
        )
        if self.matches or cast is not None:
            if cast is not None:
                self.matches = {p["id"]: p for p in cast} | self.matches
            start = len(rows) + int(len(self.matches) > 1)
            self.links = {start + i: p for i, p in enumerate(self.matches.values())}
            self.rows.extend(
                list_rows(
                    "Performer",
                    "Performers",
                    [performer_label(p) for p in self.matches.values()],
                )
            )
        key = (local, history, self.host.dates if local else None, performer)
        if self.selection_key != key:
            self.selection_key = key
            self.serial += 1
            self.server_rows = []
            self.local_rows = []
            self.local_path = local
            self.preview.hide()
            self.preview.clear()
            video = history is not None and history[0] == "Video"
            source = QUrl.fromLocalFile(local) if video else QUrl()
            if self.video is not None and self.video.player.source() != source:
                self.video.player.setSource(QUrl())
                self.video.hide()
            if self.video is None or self.video.isHidden():
                self.media.hide()
            self.worker.clear()
            self.request_selection()
            if local:
                serial = self.serial
                dates = self.host.dates
                size = min(
                    1024, round(self.widget().width() * self.devicePixelRatioF())
                )
                self.worker.start(
                    lambda: self.load_local(serial, local, dates, video, size)
                )
        self.render_properties()

    def load_local(self, serial, local, dates, video, size):
        if Path(local).exists():
            record = windows_files.inspect_path(local)
            self.local_ready.emit(serial, local_properties(record, dates), video)
            if record.is_directory:
                for entry in Path(local).iterdir():
                    if entry.stem.casefold() == "folder" and entry.is_file():
                        image = windows_files.artwork(entry)
                        if not image.isNull():
                            self.preview_ready.emit(serial, image)
                            break
            elif not video:
                image = windows_files.thumbnail(local, size)
                self.preview_ready.emit(serial, image)

    def show_local(self, serial, rows, video):
        if serial == self.serial:
            self.local_rows = rows
            if video:
                if self.video is None:
                    self.video = VideoPreview()
                    self.media.layout().addWidget(self.video)
                if self.video.player.source().isEmpty():
                    self.video.show()
                    self.media.show()
                    self.video.player.setSource(QUrl.fromLocalFile(self.local_path))
                    self.video.player.pause()
            self.render_properties()

    def request_server(self, serial, kind, path):
        window = self.host
        if kind == "Folder":
            query, variables = api.folder_details([path])
        else:
            query, variables = api.FILE_DETAILS, {"path": path}

        def receive(data):
            if not self.finish_lookup(serial):
                return
            if kind == "Folder":
                stats = folder_stats(data, 0)
                self.server_rows = (
                    folder_properties(*stats) if stats else [("Indexed", "No")]
                )
            elif data["findFiles"]["files"]:
                file = data["findFiles"]["files"][0]
                self.server_rows = [
                    ("File ID", file["id"]),
                    ("Server size", f"{int(file['size']):,} bytes"),
                    ("Server modified", timestamp(file["mod_time"])),
                    ("Indexed", timestamp(file["created_at"])),
                    ("Index updated", timestamp(file["updated_at"])),
                ]
            else:
                self.server_rows = [("Indexed", "No")]
            self.render_properties()

        window.client.send(
            window.instances.currentText(), window.key, query, variables, receive
        )

    def render_properties(self):
        rows = [*self.rows, *self.server_rows]
        if self.local_path:
            rows.append(("Mapped Path", self.local_path))
            rows.extend(self.local_rows)
        self.properties.set_rows(rows, self.property_group)
        for i in range(len(rows)):
            item = self.properties.topLevelItem(i)
            link = self.links.get(i)
            item.setData(1, Qt.ItemDataRole.UserRole, link)
            font = item.font(1)
            if font.underline() != bool(link):
                font.setUnderline(bool(link))
                item.setFont(1, font)

    def show_job(self, item, task):
        job = item.job
        rows = [("ID", job["id"]), ("Task", item.text(1)), ("Status", item.text(2))]
        if item.text(3):
            rows.append(("Progress", item.text(3)))
        for label, field in (
            ("Added", "addTime"),
            ("Started", "startTime"),
            ("Ended", "endTime"),
        ):
            if job[field]:
                rows.append((label, timestamp(job[field])))
        group = None
        if job["subTasks"]:
            recent = job["subTasks"][-10:][::-1]
            group = (len(rows), (job["id"], job["addTime"]), recent)
            rows.append(("Recent Logs", str(len(recent))))
        if job["error"]:
            rows.append(("Error", job["error"]))
        if task is not None:
            rows.extend(task_properties(task))
        self.show_details(rows, group=group)

    def show_task(self, task):
        rows = [("Task", task["title"]), *task_properties(task)]
        if "jobId" in task:
            rows.insert(0, ("Job ID", task["jobId"]))
        self.show_details(rows)

    def show_history(self, item):
        rows = [("Type", item.text(0)), ("Server Path", item.text(1))]
        rows.append(("Last Seen", item.text(3)))
        self.show_details(rows, item.text(2), (item.text(0), item.text(1), item.seen))


def github_link(repository):
    link = QLabel(f'<a href="https://github.com/{repository}">{repository}</a>')
    link.setOpenExternalLinks(True)
    link.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
    return link


class AboutDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle(f"About {APP}")
        layout = QVBoxLayout(self)
        icon = QLabel()
        icon.setPixmap(parent.windowIcon().pixmap(64, 64))
        title = QLabel(f"<h2>{APP} {version('stashremote')}</h2>")
        for widget in (icon, title, github_link("mr-szgz/StashRemote")):
            layout.addWidget(widget, alignment=Qt.AlignmentFlag.AlignHCenter)

        credits = table(["Dependency", "Version", "Author", "License", "GitHub"])
        for name, author, repository in (
            ("PySide6", "Qt for Python Team", "pyside/pyside-setup"),
            ("qt-themes", "Beat Reichenbach", "beatreichenbach/qt-themes"),
            ("platformdirs", "platformdirs developers", "tox-dev/platformdirs"),
            ("keyring", "Kang Zhang", "jaraco/keyring"),
        ):
            package = distribution(name)
            item = QTreeWidgetItem(
                credits,
                [name, package.version, author, package.metadata["License-Expression"]],
            )
            link = github_link(repository)
            link.setContentsMargins(4, 2, 6, 2)
            credits.setItemWidget(item, 4, link)
        header = credits.header()
        header.resizeSections(QHeaderView.ResizeMode.ResizeToContents)
        frame = 2 * credits.frameWidth()
        credits.setMinimumSize(
            header.length() + frame,
            header.sizeHint().height()
            + credits.sizeHintForRow(0) * credits.topLevelItemCount()
            + frame,
        )
        header.setStretchLastSection(True)
        layout.addWidget(credits)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.resize(self.minimumSizeHint())


class Window(QMainWindow):
    def __init__(self, settings):
        super().__init__()
        self.settings = settings
        self.client = api.Stash(self)
        self.setWindowTitle(APP)
        self.tray = QSystemTrayIcon(self.windowIcon(), self)
        self.tray.setToolTip(APP)
        tray_menu = QMenu(self)
        tray_menu.addAction(f"Show {APP}", self.restore_from_tray)
        tray_menu.addAction("Quit", self.quit_app)
        self.tray.setContextMenu(tray_menu)
        self.tray.activated.connect(self.tray_activated)
        self.notifications = Notifications(self)
        self.notifications.clicked.connect(self.open_notification)
        self.notification_run = None
        self.parked_work = {}
        self.parked_tags = {}
        self.quick_instance = None
        self.deferred_notification = None
        self.resize(1320, 720)
        self.settings_serial = 0
        self.serial = 0
        self.queue_serial = 0
        self.poll = QTimer(self, singleShot=True, interval=3000)
        self.poll.timeout.connect(self.refresh_queue)
        self.log_serial = 0
        self.log_poll = QTimer(self, singleShot=True, interval=3000)
        self.log_poll.timeout.connect(self.refresh_logs)

        self.add_themes()

        self.instance_dock = QDockWidget("Instance", self)
        self.instance_dock.setObjectName("instance")
        selector = QWidget()
        self.instance_dock.setWidget(selector)
        controls = QVBoxLayout(selector)
        row = QHBoxLayout()
        controls.addLayout(row)
        self.instances = QComboBox()
        self.instances.setAccessibleName("Instance")
        self.instances.installEventFilter(self)
        self.instances.currentIndexChanged.connect(self.switch)
        row.addWidget(self.instances, 1)
        self.launch_button = QPushButton("Launch")
        self.launch_button.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl(self.instances.currentText()))
        )
        row.addWidget(self.launch_button)
        self.settings_button = QPushButton("Instance Settings")
        self.settings_button.clicked.connect(self.open_settings)
        row.addWidget(self.settings_button)
        self.running_task = RunningTask()
        self.running_task.clicked.connect(self.reveal_running_task)
        controls.addWidget(self.running_task)
        self.addDockWidget(Qt.DockWidgetArea.TopDockWidgetArea, self.instance_dock)
        self.instances_page = Instances(self)
        self.tabs = QTabWidget()
        self.tabs.setMovable(True)
        self.setCentralWidget(self.tabs)
        self.queue_page = QWidget()
        self.tabs.addTab(self.queue_page, "Queue")
        self.plugins = Plugins(self.mutate)
        self.tasks = Tasks(self)
        self.tabs.addTab(self.tasks, "Tasks")
        self.paths = Paths(self)
        self.performers = Performers(self)
        self.performer_pages = [self.performers]
        self.quick_tags = []
        self.performers.chosen.connect(self.open_quick_tag)
        layout = QVBoxLayout(self.queue_page)
        self.task_type = QComboBox()
        self.task_type.setAccessibleName("Filter tasks")
        self.task_type.addItem("All Tasks")
        self.task_type.addItem("Server Only Tasks", False)
        self.task_type.addItem("No Server Tasks", True)
        self.first_task_type = self.task_type.count()
        self.task_type.currentIndexChanged.connect(self.filter_queue)
        filters = QHBoxLayout()
        filters.addWidget(self.task_type, 1)
        self.queue_refresh = QPushButton("Refresh")
        self.queue_refresh.clicked.connect(self.refresh_queue)
        filters.addWidget(self.queue_refresh)
        layout.addLayout(filters)
        self.queue = table(
            ["ID", "Task", "Status", "Progress", "Paths", "Recent Log", "Duration"]
        )
        header = self.queue.header()
        header.setSectionsMovable(True)
        header.setFirstSectionMovable(True)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        for column, width in enumerate((70, 230, 110, 110, 75, 190, 115)):
            header.resizeSection(column, width)
        header.setSortIndicator(0, Qt.SortOrder.AscendingOrder)
        self.queue.setSortingEnabled(True)
        self.queue.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.queue.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        layout.addWidget(self.queue)
        self.duration_timer = QTimer(self, interval=1000)
        self.duration_timer.timeout.connect(self.update_durations)
        self.details = DetailsDock(self)
        actions = QHBoxLayout()
        layout.addLayout(actions)
        self.cancel_all = QPushButton("Cancel All")
        actions.addWidget(self.cancel_all)
        self.duplicate = QPushButton("Duplicate")
        self.duplicate.clicked.connect(self.duplicate_job)
        actions.addWidget(self.duplicate)
        actions.addStretch()
        self.select_all = QPushButton("Select All")
        self.select_all.clicked.connect(self.queue.selectAll)
        actions.addWidget(self.select_all)
        self.select_done = QPushButton("Select Done")
        self.select_done.clicked.connect(self.select_completed)
        actions.addWidget(self.select_done)
        self.stop = QPushButton()
        self.stop.clicked.connect(self.stop_jobs)
        actions.addWidget(self.stop)
        self.cancel_all.clicked.connect(self.select_all.click)
        self.cancel_all.clicked.connect(self.stop.click)
        self.queue.itemSelectionChanged.connect(self.selection)
        self.activity = QDockWidget("Activity", self)
        self.activity.setObjectName("activity")
        self.activity_tabs = QTabWidget()
        self.activity_tabs.setMovable(True)
        activity_panel = QWidget()
        self.activity.setWidget(activity_panel)
        activity_layout = QVBoxLayout(activity_panel)
        activity_layout.setContentsMargins(0, 0, 0, 0)
        activity_layout.addWidget(self.activity_tabs)
        self.history = History(settings)
        self.stash_output = ServerLogPanel(self.history, self.refresh_logs)
        self.error_output = ServerLogPanel(self.history, self.refresh_logs)
        self.errors = ServerLogPanel(self.history, self.refresh_logs, analyzed=True)
        self.server_panels = (self.stash_output, self.error_output, self.errors)
        self.task_output = TaskLogPanel(self.history, self.reload_task_logs)
        activity_pages = {
            "Stash Logs": self.stash_output,
            "Task Logs": self.task_output,
            "History": self.history,
            "Errors": self.error_output,
        }
        for title, page in activity_pages.items():
            self.activity_tabs.addTab(page, title)
        if settings.contains("layout/activityTabOrder"):
            order = settings.value("layout/activityTabOrder", type=list)
            for index, title in enumerate(order):
                source = self.activity_tabs.indexOf(activity_pages[title])
                self.activity_tabs.tabBar().moveTab(source, index)
        self.history.quick_tag_requested.connect(self.open_quick_tag)
        self.history.open_performer_requested.connect(self.open_performer)
        self.history.edit_performer_requested.connect(self.edit_performer)
        self.activity_selection = None
        for tree in (
            self.queue,
            self.tasks.drafts,
            self.paths.tree,
            self.performers.grid,
            self.errors.logs,
        ):
            tree.itemSelectionChanged.connect(self.select_main_details)
            tree.itemClicked.connect(self.select_main_details)
        self.queue.currentItemChanged.connect(self.update_details)
        self.tabs.currentChanged.connect(self.select_main_details)
        self.paths.details_changed.connect(self.update_details)
        for tree in (
            self.history.table,
            self.stash_output.logs,
            self.task_output.logs,
            self.error_output.logs,
        ):
            tree.itemSelectionChanged.connect(self.select_activity_details)
            tree.itemClicked.connect(self.select_activity_details)
        for page in activity_pages.values():
            page.follow.refreshed.connect(self.select_activity_details)
        self.activity_tabs.currentChanged.connect(self.select_activity_details)
        self.paths.mappings.changed.connect(self.refresh_mappings)
        self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, self.activity)
        self.resizeDocks([self.activity], [225], Qt.Orientation.Vertical)
        self.instance_settings = InstanceSettings(lambda: self.save_settings())
        self.saving_settings = False
        self.setCorner(
            Qt.Corner.BottomRightCorner, Qt.DockWidgetArea.RightDockWidgetArea
        )
        self.app_settings = ApplicationSettings(settings)
        self.app_settings.recent_limit.valueChanged.connect(
            self.history.refresh_performers
        )
        self.app_settings.clear_recent.clicked.connect(self.history.refresh_performers)
        self.app_settings.notifications_changed.connect(self.notifications_changed)
        file_menu = self.menuBar().addMenu("&File")
        self.app_settings_action = self.add_tab_action(
            file_menu, self.app_settings, "Application Settings"
        )
        file_menu.addSeparator()
        file_menu.addAction("&Quit", self.quit_app)
        view = self.menuBar().addMenu("&View")
        view.addAction("&Theme…", self.show_theme)
        self.minimize_to_tray_action = view.addAction("&Minimize to Tray")
        self.minimize_to_tray_action.setCheckable(True)
        self.minimize_to_tray_action.setChecked(
            settings.value("minimizeToTray", True, type=bool)
        )
        self.minimize_to_tray_action.toggled.connect(
            lambda checked: settings.setValue("minimizeToTray", checked)
        )
        view.addAction(self.instance_dock.toggleViewAction())
        view.addAction(self.activity.toggleViewAction())
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.details)
        view.addAction(self.details.toggleViewAction())
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.tasks.templates)
        view.addAction(self.tasks.templates.toggleViewAction())
        self.recent_dock = RecentPerformersDock(self)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.recent_dock)
        view.addAction(self.recent_dock.toggleViewAction())
        self.resizeDocks([self.details], [360], Qt.Orientation.Horizontal)
        self.tools = self.menuBar().addMenu("&Tools")
        self.instances_action = self.add_tab_action(
            self.tools, self.instances_page, "Instances"
        )
        self.plugins_action = self.add_tab_action(self.tools, self.plugins, "Plugins")
        self.paths_action = self.add_tab_action(self.tools, self.paths, "Paths")
        self.performers_action = self.add_tab_action(
            self.tools, self.performers, "Performers"
        )
        self.errors_action = self.add_tab_action(self.tools, self.errors, "Errors")
        self.quick_tag_action = self.tools.addAction(
            "Quick Tag Scenes", lambda: self.open_quick_tag()
        )
        self.quick_recent_action = self.tools.addAction(
            "Quick Tag Recent Performers", lambda: self.open_quick_tag(recent=True)
        )
        help_menu = self.menuBar().addMenu("&Help")
        help_menu.addAction("Check for &updates…", self.show_updates)
        help_menu.addAction("&About", self.show_about)
        activity_headers = {
            "activity": self.stash_output.logs.header(),
            "taskLogs": self.task_output.logs.header(),
            "errorLogs": self.error_output.logs.header(),
            "errors": self.errors.logs.header(),
            "history": self.history.table.header(),
        }
        self.layout_widgets = {
            "docks": self,
            "queueV2": self.queue.header(),
            "plugins": self.plugins.listing.header(),
            **activity_headers,
            "taskDetails": self.details.properties.header(),
            "recentPerformersV2": self.recent_dock.listing.header(),
        }
        if settings.contains("layout/geometry"):
            self.restoreGeometry(settings.value("layout/geometry"))
            for name, widget in self.layout_widgets.items():
                if settings.contains(f"layout/{name}"):
                    widget.restoreState(settings.value(f"layout/{name}"))
            if settings.contains("layout/preview"):
                self.details.widget().restoreState(settings.value("layout/preview"))
            order = settings.value("layout/tabOrder", type=list)
            current = order[settings.value("layout/currentTab", type=int)]
            if order.index("Tasks") < order.index("Queue"):
                self.tabs.tabBar().moveTab(1, 0)
            if current == "Tasks":
                self.tabs.setCurrentWidget(self.tasks)

        for header in activity_headers.values():
            header.setSectionsMovable(True)
            header.setFirstSectionMovable(True)
            header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.tabs.currentChanged.connect(self.refresh)
        self.load_instances()
        if self.app_settings.notifications_enabled():
            self.tray.show()

    def add_tab_action(self, menu, page, title):
        def close():
            if page == self.instances_page:
                page.reset()
            self.tabs.removeTab(self.tabs.indexOf(page))

        return menu.addAction(title, lambda: self.open_tab(page, title, close))

    def open_tab(self, page, title, on_close):
        if self.tabs.indexOf(page) < 0:
            index = self.tabs.addTab(page, title)
            close = QToolButton()
            page.close_button = close
            close.setAutoRaise(True)
            close.setIcon(
                self.style().standardIcon(QStyle.StandardPixmap.SP_TitleBarCloseButton)
            )
            close.setToolTip(f"Close {title}")
            close.clicked.connect(on_close)
            self.tabs.tabBar().setTabButton(
                index, QTabBar.ButtonPosition.RightSide, close
            )
        self.tabs.setCurrentWidget(page)

    def open_settings(self):
        self.open_tab(self.instance_settings, "Instance Settings", self.close_settings)

    def close_settings(self):
        if self.confirm_settings(self.close_settings):
            self.tabs.removeTab(self.tabs.indexOf(self.instance_settings))

    def confirm_settings(self, proceed):
        if self.saving_settings:
            return False
        if not self.instance_settings.dirty:
            return True
        button = QMessageBox.StandardButton
        choice = QMessageBox.question(
            self,
            "Unsaved settings",
            f"Save changes to {self.instances.currentText()}?",
            button.Save | button.Discard | button.Cancel,
            button.Save,
        )
        if choice == button.Discard:
            self.instance_settings.revert()
            return True
        if choice == button.Save:
            self.save_settings(proceed)
        return False

    def save_settings(self, proceed=None):
        page = self.instance_settings
        self.saving_settings = True
        pending = []
        if changes := page.generation.changes():
            pending.append((api.CONFIGURE, {"general": changes}))
        if page.scan_defaults.changes():
            pending.append((api.CONFIGURE_SCAN, {"scan": page.scan_defaults.values()}))

        def advance():
            if pending:
                self.mutate(*pending.pop(0), on_saved=advance)
                return
            for section in page.sections:
                section.baseline = section.values()
            page.changed()
            self.saving_settings = False
            self.refresh_settings()
            if proceed:
                proceed()
            else:
                self.refresh()

        advance()

    def new_performers_tab(self, uid):
        page = Performers(self)
        self.performer_pages.append(page)
        page.chosen.connect(self.open_quick_tag)

        def selected():
            if self.tabs.currentWidget() == page:
                self.select_main_details()

        page.grid.itemSelectionChanged.connect(selected)
        page.grid.itemClicked.connect(selected)
        page.refresh(select_id=uid)
        self.open_tab(page, "Performers", lambda: self.close_performers_tab(page))

    def close_performers_tab(self, page):
        self.performer_pages.remove(page)
        page.serial += 1
        self.tabs.removeTab(self.tabs.indexOf(page))
        page.deleteLater()

    def edit_performer(self, person):
        self.editor = PerformerEditor(self, person["id"])
        self.editor.open()

    def performer_saved(self, instance, person):
        if self.instances.currentData() != instance:
            return
        people = self.recent_dock.people
        for index, old in enumerate(people):
            if old["id"] == person["id"]:
                people[index] = old | {
                    k: person[k]
                    for k in ("name", "alias_list", "disambiguation", "tags")
                }
                save_recent_performers(self.settings, instance, people)
                self.history.refresh_performers()
                break
        for page in (*self.performer_pages, *self.quick_tags):
            page.performer_saved(person)
        self.update_details()

    def open_performer(self, performer):
        self.performers.search.clear()
        self.performers.refresh(select_id=performer["id"])
        self.performers_action.trigger()

    def open_quick_tag(self, performer=None, *, recent=False, state=None):
        page = QuickTagScenes(self, recent=recent, state=state)
        self.quick_tags.append(page)

        def select_details():
            if self.tabs.currentWidget() == page:
                self.select_main_details()

        page.recents_changed.connect(self.history.refresh_performers)
        page.performer_changed.connect(select_details)
        page.scenes.itemSelectionChanged.connect(select_details)
        page.scenes.itemClicked.connect(select_details)
        self.open_tab(page, page.tab_title(), lambda: self.close_quick_tag(page))
        if recent:
            self.history.performers_changed.connect(page.keep_recent)
            page.search_button.setFocus()
        elif performer is None:
            page.picker.setFocus()
        else:
            page.select_performer(performer)
        return page

    def close_quick_tag(self, page):
        page.suspend()
        self.quick_tags.remove(page)
        self.tabs.removeTab(self.tabs.indexOf(page))
        page.deleteLater()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange and self.isMinimized():
            QTimer.singleShot(0, self, self.minimize_to_tray)

    def minimize_to_tray(self):
        if (
            self.minimize_to_tray_action.isChecked()
            and self.isVisible()
            and self.isMinimized()
            and QSystemTrayIcon.isSystemTrayAvailable()
        ):
            self.tray.show()
            self.hide()

    def tray_activated(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self.restore_from_tray()

    def restore_from_tray(self):
        self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
        self.show()
        self.raise_()
        self.activateWindow()
        if not self.app_settings.notifications_enabled():
            self.tray.hide()

    def quit_app(self):
        if self.confirm_settings(self.quit_app) and self.close():
            QApplication.quit()

    def closeEvent(self, event):
        if not self.confirm_settings(self.close):
            event.ignore()
            return
        self.save_quick_tabs()
        for page in self.quick_tags:
            page.suspend()
        self.tasks.templates.timer.stop()
        self.poll.stop()
        self.queue_serial += 1
        self.tray.hide()
        self.settings.setValue("layout/geometry", self.saveGeometry())
        self.settings.setValue("layout/preview", self.details.widget().saveState())
        for name, widget in self.layout_widgets.items():
            self.settings.setValue(f"layout/{name}", widget.saveState())
        pages = sorted((self.queue_page, self.tasks), key=self.tabs.indexOf)
        current = (
            self.tasks if self.tabs.currentWidget() == self.tasks else self.queue_page
        )
        self.settings.setValue(
            "layout/tabOrder",
            [self.tabs.tabText(self.tabs.indexOf(page)) for page in pages],
        )
        self.settings.setValue("layout/currentTab", pages.index(current))
        self.settings.setValue(
            "layout/activityTabOrder",
            [self.activity_tabs.tabText(i) for i in range(self.activity_tabs.count())],
        )
        self.settings.sync()
        super().closeEvent(event)

    def add_themes(self):
        self.native = QApplication.style().objectName()
        bundled = qt_themes.get_themes()
        # Brown from Stash's ui/v2.5/public/stash_icon.svg.
        brown = QColor("#a08069")
        self.themes = {
            "stash_brown": replace(
                bundled["modern_dark"],
                primary=brown,
                secondary=brown,
                base=QColor("#342922"),
                mantle=QColor("#140f0c"),
                crust=QColor("#241b16"),
                surface0=QColor("#594639"),
                surface1=QColor("#89705f"),
                surface2=QColor("#b99b86"),
            ),
            **bundled,
        }
        current = self.settings.value("theme", "stash_brown")
        if current:
            self.apply_theme(current)

    def show_theme(self):
        dialog = QDialog(self)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.setWindowTitle("Theme")
        layout = QVBoxLayout(dialog)
        choices = QComboBox()
        choices.addItem("System", "")
        for name in sorted(self.themes):
            choices.addItem(name.replace("_", " ").title(), name)
        choices.setCurrentIndex(
            choices.findData(self.settings.value("theme", "stash_brown"))
        )
        layout.addWidget(choices)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Apply
            | QDialogButtonBox.StandardButton.Close
        )
        buttons.button(QDialogButtonBox.StandardButton.Apply).clicked.connect(
            lambda: self.apply_theme(choices.currentData())
        )
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.open()

    def show_about(self):
        dialog = AboutDialog(self)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.open()

    def show_updates(self):
        dialog = UpdateDialog(self)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.open()

    def apply_theme(self, name):
        if name:
            qt_themes.set_theme(self.themes[name])
        else:
            qt_themes.set_theme(None, style=self.native)
        self.settings.setValue("theme", name)
        self.settings.sync()

    def load_instances(self):
        with QSignalBlocker(self.instances):
            self.instances.clear()
            self.settings.beginGroup("instances")
            for uid in self.settings.childGroups():
                self.instances.addItem(self.settings.value(uid + "/url"), uid)
            self.settings.endGroup()
            if self.instances.count():
                self.instances.setCurrentIndex(
                    self.instances.findData(self.settings.value("current"))
                )
        self.instances_page.load()
        self.switch()

    def remove_instance(self):
        uid = self.instances.currentData()
        path = f"instances/{uid}"
        token = self.settings.value(path + "/credential")
        if token:
            keyring.delete_password(APP, token)
        if self.dates.store:
            self.dates.store.clear()
        self.history.store.remove(uid)
        self.settings.remove(path)
        with QSignalBlocker(self.instances_page.listing):
            self.instances_page.listing.removeRow(self.instances.currentIndex())
        self.instances.removeItem(self.instances.currentIndex())

    def save_quick_tabs(self, *, park=False):
        if self.quick_instance is None:
            return
        uid, url = self.quick_instance
        if self.settings.value(f"instances/{uid}/url") != url:
            return
        key = f"instances/{uid}/quickTag/session"
        if not self.quick_tags:
            self.settings.remove(key)
            return
        pages = sorted(
            [self.queue_page, self.tasks, *self.quick_tags], key=self.tabs.indexOf
        )
        current = self.tabs.currentWidget()
        fixed = {self.queue_page: "queue", self.tasks: "tasks"}
        session = {
            "tabs": [
                fixed[page] if page in fixed else page.session_state() for page in pages
            ],
            "active": pages.index(current) if current in pages else None,
        }
        self.settings.setValue(key, json.dumps(session))
        if park:
            self.parked_tags[self.quick_instance] = {
                i: page for i, page in enumerate(pages) if page in self.quick_tags
            }

    def restore_quick_tabs(self):
        uid, _ = self.quick_instance
        key = f"instances/{uid}/quickTag/session"
        if not self.settings.contains(key):
            return
        session = json.loads(self.settings.value(key))
        fixed = {"queue": self.queue_page, "tasks": self.tasks}
        parked = self.parked_tags.pop(self.quick_instance, None)
        with QSignalBlocker(self.tabs):
            current = self.tabs.currentWidget()
            for index, state in enumerate(session["tabs"]):
                if isinstance(state, str):
                    page = fixed[state]
                elif parked is not None:
                    page = parked[index]
                    self.quick_tags.append(page)
                    self.open_tab(
                        page,
                        page.tab_title(),
                        lambda checked=False, page=page: self.close_quick_tag(page),
                    )
                    page.schedule()
                    if not page.progress.isHidden():
                        page.refresh()
                else:
                    page = self.open_quick_tag(recent=state["recent"], state=state)
                self.tabs.tabBar().moveTab(self.tabs.indexOf(page), index)
                if index == session["active"] and self.notification_run is None:
                    current = page
            self.tabs.setCurrentWidget(current)
        self.select_main_details()

    def park_work(self):
        key = self.instances.currentData(), self.instances.currentText()
        self.save_quick_tabs(park=True)
        self.quick_instance = None
        with QSignalBlocker(self.tabs):
            for page in self.quick_tags:
                page.suspend()
                self.tabs.removeTab(self.tabs.indexOf(page))
        self.quick_tags.clear()
        edits = [section.changes() for section in self.instance_settings.sections]
        self.parked_work[key] = (
            edits,
            self.performers.search.text(),
            self.plugins.search.text(),
        )

    def restore_work(self, work):
        edits, performer, plugin = work
        self.performers.search.setText(performer)
        self.plugins.search.setText(plugin)
        for section, changes in zip(self.instance_settings.sections, edits):
            for key, value in changes.items():
                if key in section.numbers:
                    section.numbers[key].setValue(value)
                else:
                    section.flags[key].setChecked(value)

    def switch(self, *, notification_run=None):
        self.save_quick_tabs()
        self.quick_instance = None
        self.notification_run = notification_run
        self.job_states = None
        self.serial += 1
        self.queue_serial += 1
        self.poll.stop()
        self.paths.reset()
        self.performers.reset()
        with QSignalBlocker(self.tabs):
            for page in self.performer_pages[1:]:
                self.close_performers_tab(page)
            for page in self.quick_tags.copy():
                self.close_quick_tag(page)
        self.tasks.templates.timer.stop()
        self.task_type.setCurrentIndex(0)
        self.show_queue([])
        self.log_entries = Counter()
        self.task_snapshot = {}
        for panel in self.server_panels:
            panel.reset()
        self.task_output.logs.clear()
        self.task_output.filter_run(None)
        self.history.reset()
        self.instance_settings.revert()
        self.plugins.listing.clear()
        self.tasks.drafts.clear()
        self.tasks.templates.listing.clear()
        self.plugins.search.clear()
        self.plugins.enabled_filter.setCurrentIndex(-1)
        active = self.instances.currentIndex() >= 0
        self.launch_button.setEnabled(active)
        for panel in self.server_panels:
            panel.refresh_output.setEnabled(active)
        self.task_output.refresh_output.setEnabled(active)
        self.settings_button.setEnabled(active)
        for action in self.tools.actions():
            if action != self.instances_action:
                action.setEnabled(active)
        if not active:
            self.instances_action.trigger()
        for index in range(self.tabs.count()):
            if self.tabs.widget(index) not in (self.instances_page, self.app_settings):
                self.tabs.setTabEnabled(index, active)
        if active:
            uid = self.instances.currentData()
            self.settings.setValue("current", uid)
            self.key = credentials(self.settings, uid)
            self.paths.mappings.load(uid)
            self.history.load(uid, self.instances.currentText())
            self.task_snapshot = {
                key: dict(Counter(messages))
                for key, messages in self.history.store.task_snapshot().items()
            }
            self.load_task_logs()
            self.tasks.load(uid)
            self.tasks.templates.load(uid)
            self.quick_instance = uid, self.instances.currentText()
            self.restore_quick_tabs()
            self.refresh(force_queue=True)
        else:
            self.settings.remove("current")
        self.instances_page.reset()
        self.refresh_logs()
        self.refresh_settings()

    def refresh_settings(self):
        self.settings_serial += 1
        serial = self.settings_serial
        page = self.instance_settings
        page.setEnabled(False)
        if self.instances.currentIndex() < 0:
            return

        def receive(data):
            if serial != self.settings_serial:
                return
            config = data["configuration"]
            for section, values in (
                (page.generation, config["general"]),
                (page.scan_defaults, config["defaults"]["scan"]),
            ):
                if not section.changes():
                    section.load(values)
            key = self.instances.currentData(), self.instances.currentText()
            if key in self.parked_work:
                self.restore_work(self.parked_work.pop(key))
            page.changed()
            page.setEnabled(True)
            self.selection()

        self.client.send(
            self.instances.currentText(), self.key, api.SETTINGS, {}, receive
        )

    def create_dates(self, mappings):
        store = None
        if not isinstance(self.settings, SessionSettings):
            store = DateStore(
                self.settings,
                self.instances.currentData(),
                self.instances.currentText(),
                path_mappings(self.settings, self.instances.currentData()),
            )
        return ModificationDates(mappings, store)

    def refresh_mappings(self):
        mappings = self.paths.mappings.valid
        self.dates = self.create_dates(mappings)
        self.history.set_mappings(mappings)
        if self.paths.loaded:
            self.paths.reload_dates()
        self.update_details()

    def refresh_logs(self):
        self.log_poll.stop()
        self.log_serial += 1
        if self.instances.currentIndex() < 0:
            return
        serial = self.log_serial

        def receive(data):
            if serial == self.log_serial:
                self.show_logs(data["logs"])

        def schedule_poll():
            if serial == self.log_serial:
                self.log_poll.start()

        reply = self.client.send(
            self.instances.currentText(), self.key, api.LOGS, {}, receive
        )
        reply.finished.connect(schedule_poll)

    def clear_cache(self):
        if self.dates.store:
            self.dates.store.clear()
        if self.paths.loaded:
            self.paths.clear_dates()
        self.dates = self.create_dates(self.paths.mappings.valid)
        self.paths.dates = self.dates

    def refresh_current(self):
        page = self.tabs.currentWidget()
        if page == self.errors:
            self.errors.refresh_output.click()
            return
        if isinstance(page, (Performers, QuickTagScenes)):
            page.refresh()
            return
        if page == self.paths:
            self.paths.reset()
            self.paths.mappings.load(self.instances.currentData())
        self.refresh()

    def notifications_changed(self):
        if self.app_settings.notifications_enabled():
            self.tray.show()
        else:
            self.job_states = None
            if self.isVisible():
                self.tray.hide()
        self.refresh()

    def notify_tasks(self, jobs):
        states = {(job["id"], job["addTime"]): job["status"] for job in jobs}
        if self.job_states is not None:
            for job in jobs:
                previous = self.job_states.get((job["id"], job["addTime"]))
                status = job["status"]
                if previous == status:
                    continue
                if previous in (None, "READY") and (
                    status == "RUNNING" or job["startTime"]
                ):
                    self.notify_task("started", job)
                if status == "FINISHED":
                    self.notify_task("completed", job)
        self.job_states = states

    def notify_task(self, event, job):
        prefs = self.app_settings
        if prefs.notifications[event].isChecked():
            instance = self.instances.currentText()
            run = self.instances.currentData(), instance, job["id"], job["addTime"]
            title, body = notification_text(
                event, job, instance, self.tasks.config_for(job)
            )
            self.notifications.show(run, title, body)
            if prefs.sounds[event].isChecked():
                prefs.play_sound(event)

    def eventFilter(self, watched, event):
        if (
            event.type() == QEvent.Type.EnabledChange
            and watched == self.instances
            and watched.isEnabled()
            and self.deferred_notification
        ):
            target = self.deferred_notification
            self.deferred_notification = None
            QTimer.singleShot(0, self, lambda: self.open_notification(target))
        return super().eventFilter(watched, event)

    def open_notification(self, target):
        self.restore_from_tray()
        uid, url, job, added = target
        index = self.instances.findData(uid)
        if index < 0 or self.instances.itemText(index) != url:
            return
        if not self.instances.isEnabled():
            self.deferred_notification = target
            return
        if index != self.instances.currentIndex():
            self.park_work()
            with QSignalBlocker(self.tabs):
                self.tabs.setCurrentWidget(self.queue_page)
            with QSignalBlocker(self.instances):
                self.instances.setCurrentIndex(index)
            self.switch(notification_run=(job, added))
            return
        self.notification_run = job, added
        if self.tabs.currentWidget() == self.queue_page:
            self.refresh_queue()
        else:
            self.tabs.setCurrentWidget(self.queue_page)

    def reveal_run(self, run):
        self.queue.clearSelection()
        for item in self.rows():
            if (item.job["id"], item.job["addTime"]) == run:
                if item.isHidden():
                    self.task_type.setCurrentIndex(0)
                self.queue.setCurrentItem(item)
                item.notified_at = run[1]
                self.queue.scrollToItem(item)
                self.queue.setFocus()
                return
        self.queue.setCurrentItem(None)
        self.show_task_run(run)

    def reveal_running_task(self):
        tracker = self.running_task
        if tracker.stash_entry is not None:
            panel = self.stash_output
            panel.performer_filter.setCurrentIndex(0)
            self.show_activity_log(panel)
            for index, entry in enumerate(self.stash_output.snapshot):
                if entry == tracker.stash_entry:
                    self.select_log_entry(panel.logs, panel.logs.topLevelItem(index))
                    break
        else:
            self.show_task_run(tracker.run)
            logs = self.task_output.logs
            for index in range(logs.topLevelItemCount()):
                item = logs.topLevelItem(index)
                if item.run == tracker.run and item.text(3) == tracker.message:
                    self.select_log_entry(logs, item)
                    break

    def select_log_entry(self, logs, item):
        logs.setCurrentItem(item, item.server_column - 1)
        logs.scrollToItem(item)

    def show_task_run(self, run):
        panel = self.task_output
        panel.performer_filter.setCurrentIndex(0)
        panel.filter_run(run)
        self.load_task_logs()
        self.show_activity_log(panel)

    def show_activity_log(self, panel):
        self.activity_tabs.setCurrentWidget(panel)
        self.activity.show()
        self.activity.raise_()
        if not panel.follow.isChecked():
            panel.logs.scrollToTop()
        panel.logs.setFocus()

    def load_task_logs(self):
        logs = self.task_output.logs
        scroll = logs.verticalScrollBar()
        position = scroll.value()
        logs.clear()
        self.task_output.insert_tasks(self.history.store.task_logs())
        scroll.setValue(position)
        self.task_output.follow.reveal()

    def reload_task_logs(self):
        self.load_task_logs()
        self.refresh_queue()

    def observe_tasks(self, jobs):
        messages = {
            (job["id"], job["addTime"]): job["subTasks"]
            for job in jobs
            if job["subTasks"]
        }
        snapshot = {key: dict(Counter(values)) for key, values in messages.items()}
        if snapshot == self.task_snapshot:
            return
        time = datetime.now(UTC).isoformat()
        entries = deque(maxlen=TASK_LOG_LIMIT)
        for job in jobs:
            key = job["id"], job["addTime"]
            if key not in snapshot or snapshot[key] == self.task_snapshot.get(key):
                continue
            previous = self.task_snapshot.get(key, {})
            for message in messages[key]:
                if previous.get(message):
                    previous[message] -= 1
                elif message.strip():
                    entries.append((time, *key, job["description"], message))
                    self.history.observe(time, message)
        self.task_snapshot = snapshot
        self.history.store.save_tasks(messages, entries)
        self.history.flush()
        logs = self.task_output.logs
        scroll = logs.verticalScrollBar()
        position = scroll.value()
        keep = TASK_LOG_LIMIT - len(entries)
        if logs.topLevelItemCount() > keep:
            logs.model().removeRows(keep, logs.topLevelItemCount() - keep)
        self.task_output.insert_tasks(reversed(entries))
        scroll.setValue(position)
        self.task_output.follow.reveal()
        if self.activity_selection:
            self.update_details()

    def refresh_queue(self):
        self.poll.stop()
        self.queue_serial += 1
        request = self.queue_serial

        def receive(data):
            if request != self.queue_serial:
                return
            jobs = data["jobQueue"]
            self.tasks.match_queue(jobs)
            self.observe_tasks(jobs)
            if self.app_settings.notifications_enabled():
                self.notify_tasks(jobs)
            if self.tabs.currentWidget() == self.queue_page:
                self.show_queue(jobs)
                if self.notification_run is not None:
                    run = self.notification_run
                    self.notification_run = None
                    self.reveal_run(run)
            else:
                self.update_running_tasks(jobs)
            self.tasks.templates.observe_queue(jobs)

        def schedule_poll():
            if request == self.queue_serial:
                self.poll.start()

        reply = self.client.send(
            self.instances.currentText(), self.key, api.QUEUE, {}, receive
        )
        reply.finished.connect(schedule_poll)

    def refresh(self, *, force_queue=False):
        self.serial += 1
        serial = self.serial
        page = self.tabs.currentWidget()
        if page != self.queue_page:
            self.notification_run = None
        if self.instances.currentIndex() < 0:
            return
        if (
            force_queue
            or page == self.queue_page
            or self.app_settings.notifications_enabled()
        ):
            self.refresh_queue()
        if page == self.performers and self.performers.query is None:
            self.performers.refresh()
            return
        if page == self.paths:
            if not self.paths.loaded:
                self.paths.load(
                    self.instances.currentData(), self.instances.currentText(), self.key
                )
            elif self.paths.dates is not self.dates:
                self.paths.reload_dates()
            else:
                self.paths.refresh_expired()
            return
        if page == self.plugins:
            page.setEnabled(False)

            def receive(data):
                if serial == self.serial:
                    page.setEnabled(True)
                    page.load(data)

            self.client.send(
                self.instances.currentText(), self.key, api.PLUGINS, {}, receive
            )

    def show_queue(self, jobs):
        now = datetime.now(UTC)
        # Keep surviving items in place so Qt retains the Shift-click anchor.
        ids = {job["id"] for job in jobs}
        with QSignalBlocker(self.queue):
            self.queue.setSortingEnabled(False)
            for i in reversed(range(self.queue.topLevelItemCount())):
                if self.queue.topLevelItem(i).text(0) not in ids:
                    self.queue.takeTopLevelItem(i)
            items = {item.text(0): item for item in self.rows()}
            for job in jobs:
                uid = job["id"]
                if uid in items:
                    item = items[uid]
                    if (
                        item.notified_at is not None
                        and item.notified_at != job["addTime"]
                    ):
                        item.setSelected(False)
                        item.notified_at = None
                else:
                    item = QueueItem(self.queue)
                item.job = job
                progress = job["progress"]
                task = self.tasks.config_for(job)
                count = (
                    len(task["paths"]) if task is not None and "paths" in task else None
                )
                values = [
                    job["id"],
                    job["description"],
                    job["status"].title(),
                    "" if progress is None else f"{progress:.1%}",
                    "" if count is None else str(count),
                    list_summary(job["subTasks"]) if job["subTasks"] else "",
                ]
                item.sort_keys = [
                    int(uid),
                    values[1].casefold(),
                    values[2],
                    (progress is not None, progress),
                    (count is not None, count),
                    values[5].casefold(),
                    None,
                ]
                item.update_duration(now)
                for column, value in enumerate(values):
                    item.setText(column, value)
                item.setToolTip(1, item.text(1))
                item.setToolTip(
                    5, "\n".join(job["subTasks"]) if job["subTasks"] else ""
                )
            self.queue.setSortingEnabled(True)

        self.update_running_tasks(jobs)

        types = sorted({job["description"] for job in jobs}, key=str.casefold)
        combo = self.task_type
        if types != [
            combo.itemData(i) for i in range(self.first_task_type, combo.count())
        ]:
            current = combo.currentData()
            with QSignalBlocker(combo):
                if combo.currentIndex() >= self.first_task_type:
                    combo.setCurrentIndex(0)
                while combo.count() > self.first_task_type:
                    combo.removeItem(combo.count() - 1)
                for description in types:
                    combo.addItem(description.removesuffix("..."), description)
                if current in types:
                    combo.setCurrentIndex(combo.findData(current))
        self.filter_queue()

    def update_running_tasks(self, jobs):
        self.running_task.track(jobs)
        if any(job["status"] in {"RUNNING", "STOPPING"} for job in jobs):
            if not self.duration_timer.isActive():
                self.duration_timer.start()
        else:
            self.duration_timer.stop()

    def update_durations(self):
        now = datetime.now(UTC)
        self.running_task.tick(now)
        for item in list(self.rows()):
            if item.job["status"] in {"RUNNING", "STOPPING"}:
                item.update_duration(now)

    def select_main_details(self):
        self.activity_selection = None
        self.update_details()

    def select_activity_details(self):
        page = self.activity_tabs.currentWidget()
        tree = self.history.table if page == self.history else page.logs
        if self.sender() not in (tree, page.follow, self.activity_tabs):
            return
        self.activity_selection = tree if tree.selectedItems() else None
        self.update_details()

    def update_details(self):
        page = self.tabs.currentWidget()
        tree = self.activity_selection
        if tree is None and page == self.errors and self.errors.logs.selectedItems():
            tree = self.errors.logs
        if tree:
            item = tree.selectedItems()[0]
            if tree == self.history.table:
                self.details.show_history(item)
                return
            if item.media:
                kind, path, local = item.media
                self.details.show_details(
                    [("Type", kind), ("Server Path", path)],
                    local,
                    (kind, path, item.text(0)),
                    paths=item.paths,
                )
                return
            header = tree.headerItem()
            self.details.show_details(
                [(header.text(i), item.text(i)) for i in range(item.server_column)],
                paths=item.paths,
            )
            return
        if isinstance(page, Performers) and page.grid.selectedItems():
            item = page.grid.currentItem()
            performer = item.data(Qt.ItemDataRole.UserRole)
            self.details.show_performer(performer)
            return
        if isinstance(page, QuickTagScenes):
            item = page.scenes.currentItem()
            if item and item.isSelected():
                self.details.show_details(
                    [
                        ("Scene ID", item.data(0, Qt.ItemDataRole.UserRole)),
                        (
                            "Date Added",
                            item.data(1, Qt.ItemDataRole.DisplayRole).toString(
                                "yyyy-MM-dd HH:mm:ss"
                            ),
                        ),
                        *list_rows("File", "Files", item.paths),
                        *list_rows("Tag", "Tags", item.tags),
                    ],
                    cast=item.performers,
                )
                return
            if page.performer is not None:
                self.details.show_performer(page.performer)
                return
        if page == self.paths:
            selected = self.paths.selected_paths()
            local = ""
            if len(selected) == 1:
                local = mapped_path(folder_path(selected.pop()), self.history.mappings)
            self.details.show_details(self.paths.properties(), local)
            return
        if page == self.tasks:
            selected = self.tasks.drafts.selectedItems()
            if selected:
                self.details.show_task(selected[0].task)
                return
        elif page == self.queue_page:
            item = self.queue.currentItem()
            if item and item.isSelected():
                self.details.show_job(item, self.tasks.config_for(item.job))
                return
        self.details.show_details([])

    def rows(self):
        for i in range(self.queue.topLevelItemCount()):
            yield self.queue.topLevelItem(i)

    def filter_queue(self):
        task_filter = self.task_type.currentData()
        with QSignalBlocker(self.queue):
            for item in self.rows():
                if isinstance(task_filter, bool):
                    has_settings = self.tasks.config_for(item.job) is not None
                    hidden = has_settings != task_filter
                else:
                    hidden = task_filter is not None and item.text(1) != task_filter
                if hidden:
                    item.setSelected(False)
                item.setHidden(hidden)
        self.select_all.setEnabled(any(not item.isHidden() for item in self.rows()))
        self.select_done.setEnabled(any(self.is_done(item) for item in self.rows()))
        self.cancel_all.setEnabled(
            any(self.is_cancellable(item) for item in self.rows())
        )
        self.selection()

    @staticmethod
    def is_done(item):
        return not item.isHidden() and item.text(2) in {
            "Finished",
            "Cancelled",
            "Failed",
        }

    def select_completed(self):
        with QSignalBlocker(self.queue):
            for item in self.rows():
                item.setSelected(self.is_done(item))
        self.selection()

    def show_logs(self, entries):
        counts = Counter()
        occurrences = []
        errors = []
        for entry in entries:
            key = entry["time"], entry["level"], entry["message"]
            counts[key] += 1
            if counts[key] == 1 and key not in self.log_entries:
                self.history.observe(key[0], key[2])
            occurrence = key, counts[key]
            occurrences.append(occurrence)
            if recognized_error(key[1], key[2]):
                errors.append(occurrence)
        self.log_entries = counts
        self.history.flush()
        logs_changed = self.stash_output.display(occurrences, counts)
        errors_changed = self.error_output.display(errors, counts)
        tool_changed = self.errors.display(errors, counts)
        if ((logs_changed or errors_changed) and self.activity_selection) or (
            tool_changed and self.tabs.currentWidget() == self.errors
        ):
            self.update_details()

    def selection(self):
        for item in self.rows():
            if not item.isSelected():
                item.notified_at = None
        self.update_details()
        selected = self.queue.selectedItems()
        count = len(selected)
        self.duplicate.setEnabled(
            count == 1 and self.tasks.can_duplicate(selected[0].job)
        )
        self.stop.setText(f"Cancel ({count})" if count > 1 else "Cancel")
        self.stop.setEnabled(any(self.is_cancellable(item) for item in selected))

    @staticmethod
    def is_cancellable(item):
        return not item.isHidden() and item.text(2) in {"Ready", "Running"}

    def cancellable_ids(self):
        return [
            item.text(0)
            for item in self.queue.selectedItems()
            if self.is_cancellable(item)
        ]

    def duplicate_job(self):
        self.tasks.duplicate(self.queue.selectedItems()[0].job)
        self.tabs.setCurrentWidget(self.tasks)
        self.tasks.focus_draft()

    def stop_jobs(self):
        ids = self.cancellable_ids()
        question = (
            f"Cancel task {ids[0]}?"
            if len(ids) == 1
            else f"Cancel {len(ids)} selected tasks?"
        )
        if (
            QMessageBox.question(self, "Cancel tasks", question)
            == QMessageBox.StandardButton.Yes
        ):
            self.mutate(*api.cancel_jobs(ids))

    def mutate(self, query, variables, *, on_result=None, on_saved=None):
        self.poll.stop()
        self.queue_serial += 1
        self.serial += 1
        self.instance_dock.setEnabled(False)
        self.tasks.templates.setEnabled(False)
        self.centralWidget().setEnabled(False)
        self.menuBar().setEnabled(False)

        def complete(data):
            self.poll.start()
            self.instance_dock.setEnabled(True)
            self.tasks.templates.setEnabled(True)
            self.centralWidget().setEnabled(True)
            self.menuBar().setEnabled(True)
            if on_saved:
                on_saved()
            elif on_result:
                on_result(data)
            else:
                self.refresh()

        self.client.send(
            self.instances.currentText(), self.key, query, variables, complete
        )


def main():
    app = QApplication(sys.argv)
    directory = user_runtime_path(APP, appauthor=False, ensure_exists=True)
    instance = Instance(APP, directory)
    if not instance.isListening():
        return 1
    if not instance.lock.tryLock(0):
        return int(not instance.activate_running())
    icon = distribution("stashremote").locate_file("stashremote/stashremote.ico")
    app.setWindowIcon(QIcon(str(icon)))
    window = Window(preferences(no_profile="--no-profile" in sys.argv[1:]))
    instance.activated.connect(window.restore_from_tray)
    window.show()
    if sys.platform == "win32":
        return app.exec()

    import asyncio

    from qasync import QEventLoop

    with QEventLoop(app) as loop:
        asyncio.set_event_loop(loop)
        return loop.run_forever()
