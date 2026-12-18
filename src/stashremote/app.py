import sys
from collections import Counter
from dataclasses import replace
from datetime import UTC, datetime

import keyring
import qt_themes
from PySide6.QtCore import QSignalBlocker, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QDesktopServices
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
    QPushButton,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from . import api
from .management import GenerationDock, Plugins, ScanDefaultsDock
from .profiles import APP, credentials, edit_instance, preferences
from .tasks import Tasks
from .updates import UpdateDialog


def table(labels):
    view = QTreeWidget()
    view.setRootIsDecorated(False)
    view.setUniformRowHeights(True)
    view.setHeaderLabels(labels)
    view.header().setStretchLastSection(False)
    return view


class QueueItem(QTreeWidgetItem):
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
            hours, remainder = divmod(seconds, 3600)
            minutes, seconds_part = divmod(remainder, 60)
            duration = f"{hours:02}:{minutes:02}:{seconds_part:02}"
        self.sort_keys[5] = (seconds is not None, seconds)
        self.setText(5, duration)

    def __lt__(self, other):
        column = self.treeWidget().sortColumn()
        return self.sort_keys[column] < other.sort_keys[column]


def timestamp(value):
    return datetime.fromisoformat(value).astimezone().strftime("%x %X")


class TaskDetailsDock(QDockWidget):
    def __init__(self, parent):
        super().__init__("Task Details", parent)
        self.setObjectName("task_details")
        panel = QWidget()
        self.setWidget(panel)
        layout = QVBoxLayout(panel)
        self.summary = QLabel()
        self.summary.setTextFormat(Qt.TextFormat.PlainText)
        self.summary.setWordWrap(True)
        self.summary.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        layout.addWidget(self.summary)
        self.properties = table(["Property", "Value"])
        self.properties.header().setSectionResizeMode(
            0, QHeaderView.ResizeMode.ResizeToContents
        )
        self.properties.header().setStretchLastSection(True)
        self.properties.setUniformRowHeights(False)
        self.properties.setWordWrap(True)
        layout.addWidget(self.properties)

    def show_task(self, item):
        self.summary.setVisible(item is not None)
        if item is None:
            self.properties.clear()
            self.summary.clear()
            return
        job = item.job
        self.summary.setText(f"{item.text(1)}\n{item.text(2)} {item.text(3)}".rstrip())
        rows = [("ID", job["id"])]
        for label, field in (
            ("Added", "addTime"),
            ("Started", "startTime"),
            ("Ended", "endTime"),
        ):
            if job[field]:
                rows.append((label, timestamp(job[field])))
        if job["subTasks"]:
            rows.append(("Subtasks", "\n".join(job["subTasks"])))
        if job["error"]:
            rows.append(("Error", job["error"]))
        while self.properties.topLevelItemCount() > len(rows):
            self.properties.takeTopLevelItem(len(rows))
        for index, (label, value) in enumerate(rows):
            row = self.properties.topLevelItem(index)
            if row is None:
                row = QTreeWidgetItem(self.properties)
            row.setText(0, label)
            row.setText(1, value)


class Window(QMainWindow):
    def __init__(self, settings):
        super().__init__()
        self.settings = settings
        self.client = api.Stash(self)
        self.setWindowTitle(APP)
        self.resize(1320, 720)
        self.settings_serial = 0
        self.serial = 0
        self.poll = QTimer(self, singleShot=True, interval=3000)
        self.poll.timeout.connect(self.refresh)
        self.log_serial = 0
        self.log_poll = QTimer(self, singleShot=True, interval=3000)
        self.log_poll.timeout.connect(self.refresh_logs)

        menu = self.menuBar().addMenu("&Instance")
        menu.addAction("&Add...", lambda: self.edit(None))
        self.edit_action = menu.addAction(
            "&Edit...", lambda: self.edit(self.instances.currentData())
        )
        self.remove_action = menu.addAction("&Remove...", self.remove)
        self.add_themes()

        central = QWidget()
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)
        row = QHBoxLayout()
        layout.addLayout(row)
        self.instances = QComboBox()
        self.instances.setAccessibleName("Instance")
        self.instances.currentIndexChanged.connect(self.switch)
        row.addWidget(self.instances, 1)
        self.refresh_button = QPushButton("Refresh")
        self.refresh_button.clicked.connect(self.refresh)
        self.refresh_button.clicked.connect(self.refresh_logs)
        self.refresh_button.clicked.connect(self.refresh_settings)
        row.addWidget(self.refresh_button)
        self.launch_button = QPushButton("Launch")
        self.launch_button.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl(self.instances.currentText()))
        )
        row.addWidget(self.launch_button)
        self.tabs = QTabWidget()
        self.tabs.setMovable(True)
        layout.addWidget(self.tabs)
        self.queue_page = QWidget()
        self.tabs.addTab(self.queue_page, "Queue")
        self.plugins = Plugins(self.mutate)
        self.tabs.addTab(self.plugins, "Plugins")
        self.tasks = Tasks(self)
        self.tabs.addTab(self.tasks, "Tasks")
        layout = QVBoxLayout(self.queue_page)
        self.task_type = QComboBox()
        self.task_type.setAccessibleName("Task type")
        self.task_type.addItem("All task types")
        self.task_type.currentIndexChanged.connect(self.filter_queue)
        layout.addWidget(self.task_type)
        self.queue = table(["ID", "Task", "Status", "Progress", "Subtasks", "Duration"])
        self.queue.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.queue.customContextMenuRequested.connect(self.queue_menu)
        header = self.queue.header()
        header.setSectionsMovable(True)
        header.setFirstSectionMovable(True)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        for column, width in enumerate((70, 230, 110, 110, 190, 115)):
            header.resizeSection(column, width)
        header.setSortIndicator(0, Qt.SortOrder.AscendingOrder)
        self.queue.setSortingEnabled(True)
        self.queue.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.queue.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        layout.addWidget(self.queue)
        self.duration_timer = QTimer(self, interval=1000)
        self.duration_timer.timeout.connect(self.update_durations)
        self.task_details = TaskDetailsDock(self)
        self.queue.currentItemChanged.connect(self.update_details)
        actions = QHBoxLayout()
        layout.addLayout(actions)
        self.cancel_all = QPushButton("Cancel All")
        actions.addWidget(self.cancel_all)
        self.move_to_drafts = QPushButton("Move to Drafts")
        self.move_to_drafts.clicked.connect(self.move_job_to_drafts)
        actions.addWidget(self.move_to_drafts)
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
        panel = QWidget()
        self.activity.setWidget(panel)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        actions = QHBoxLayout()
        layout.addLayout(actions)
        actions.addStretch()
        self.logs = table(["Time", "Level", "Message"])
        self.logs.header().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.logs.header().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.logs)
        self.copy_output = QPushButton("Copy Output")
        self.copy_output.clicked.connect(self.copy_logs)
        actions.addWidget(self.copy_output)
        self.clear_output = QPushButton("Clear Output")
        self.clear_output.clicked.connect(self.clear_logs)
        actions.addWidget(self.clear_output)
        self.scroll_to_top = QPushButton("Scroll to Top")
        self.scroll_to_top.clicked.connect(self.logs.scrollToTop)
        actions.addWidget(self.scroll_to_top)
        self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, self.activity)
        self.resizeDocks([self.activity], [190], Qt.Orientation.Vertical)
        self.generation = GenerationDock(self)
        self.scan_defaults = ScanDefaultsDock(self)
        self.settings_docks = (self.generation, self.scan_defaults)
        self.setCorner(
            Qt.Corner.BottomRightCorner, Qt.DockWidgetArea.RightDockWidgetArea
        )
        view = self.menuBar().addMenu("&View")
        view.addAction("&Theme…", self.show_theme)
        view.addAction(self.activity.toggleViewAction())
        for dock in (self.task_details, *self.settings_docks):
            self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, dock)
            view.addAction(dock.toggleViewAction())
        self.resizeDocks([self.generation], [340], Qt.Orientation.Horizontal)
        self.menuBar().addMenu("&Help").addAction(
            "Check for &updates…", self.show_updates
        )
        self.layout_widgets = {
            "docks": self,
            "queue": self.queue.header(),
            "plugins": self.plugins.listing.header(),
            "activity": self.logs.header(),
            "taskDetails": self.task_details.properties.header(),
        }
        if settings.contains("layout/geometry"):
            self.restoreGeometry(settings.value("layout/geometry"))
            for name, widget in self.layout_widgets.items():
                widget.restoreState(settings.value(f"layout/{name}"))
            if settings.value("layout/tasksBeforePlugins", type=bool):
                self.tabs.tabBar().moveTab(2, 1)
            self.tabs.tabBar().moveTab(0, settings.value("layout/queueIndex", type=int))
            self.tabs.setCurrentIndex(settings.value("layout/currentTab", type=int))

        self.tabs.currentChanged.connect(self.refresh)
        self.activity.visibilityChanged.connect(self.refresh_logs)
        self.load_instances()

    def closeEvent(self, event):
        self.settings.setValue("layout/geometry", self.saveGeometry())
        for name, widget in self.layout_widgets.items():
            self.settings.setValue(f"layout/{name}", widget.saveState())
        self.settings.setValue("layout/queueIndex", self.tabs.indexOf(self.queue_page))
        self.settings.setValue(
            "layout/tasksBeforePlugins",
            self.tabs.indexOf(self.tasks) < self.tabs.indexOf(self.plugins),
        )
        self.settings.setValue("layout/currentTab", self.tabs.currentIndex())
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
        self.instances.blockSignals(True)
        self.instances.clear()
        self.settings.beginGroup("instances")
        for uid in self.settings.childGroups():
            self.instances.addItem(self.settings.value(uid + "/url"), uid)
        self.settings.endGroup()
        if self.instances.count():
            self.instances.setCurrentIndex(
                self.instances.findData(self.settings.value("current"))
            )
        self.instances.blockSignals(False)
        self.switch()

    def edit(self, uid):
        if edit_instance(self, self.settings, uid):
            self.load_instances()

    def remove(self):
        if (
            QMessageBox.question(
                self, "Remove instance", f"Remove {self.instances.currentText()}?"
            )
            == QMessageBox.StandardButton.Yes
        ):
            uid = self.instances.currentData()
            path = f"instances/{uid}"
            token = self.settings.value(path + "/credential")
            if token:
                keyring.delete_password(APP, token)
            self.settings.remove(path)
            self.instances.removeItem(self.instances.currentIndex())

    def switch(self):
        self.serial += 1
        self.poll.stop()
        self.pending_generation = None
        self.tasks.pending = None
        self.generations = {}
        self.task_type.setCurrentIndex(0)
        self.show_queue([])
        self.log_entries = Counter()
        self.cleared_logs = Counter()
        self.logs.clear()
        for dock in self.settings_docks:
            dock.revert()
        self.plugins.listing.clear()
        self.tasks.drafts.clear()
        self.plugins.search.clear()
        self.plugins.enabled_filter.setCurrentIndex(-1)
        active = self.instances.currentIndex() >= 0
        for widget in (
            self.edit_action,
            self.remove_action,
            self.refresh_button,
            self.launch_button,
            self.tabs,
        ):
            widget.setEnabled(active)
        if active:
            uid = self.instances.currentData()
            self.settings.setValue("current", uid)
            self.key = credentials(self.settings, uid)
            self.tasks.load(uid)
            self.generation_key = f"instances/{uid}/generationJobs"
            if self.settings.contains(self.generation_key):
                self.generations = self.settings.value(self.generation_key)
            self.refresh()
        else:
            self.settings.remove("current")
        self.refresh_logs()
        self.refresh_settings()

    def refresh_settings(self):
        self.settings_serial += 1
        serial = self.settings_serial
        for dock in self.settings_docks:
            dock.widget().setEnabled(False)
        if self.instances.currentIndex() < 0:
            return

        def receive(data):
            if serial != self.settings_serial:
                return
            config = data["configuration"]
            for dock, values in (
                (self.generation, config["general"]),
                (self.scan_defaults, config["defaults"]["scan"]),
            ):
                if dock.values() == dock.baseline:
                    dock.load(values)
                dock.widget().setEnabled(True)

        self.client.send(
            self.instances.currentText(), self.key, api.SETTINGS, {}, receive
        )

    def refresh_logs(self):
        self.log_poll.stop()
        self.log_serial += 1
        if not self.activity.isVisible() or self.instances.currentIndex() < 0:
            return
        serial = self.log_serial

        def receive(data):
            if serial == self.log_serial:
                self.show_logs(data["logs"])
                self.log_poll.start()

        self.client.send(self.instances.currentText(), self.key, api.LOGS, {}, receive)

    def refresh(self):
        self.poll.stop()
        self.serial += 1
        serial = self.serial
        page = self.tabs.currentWidget()
        if page == self.tasks:
            return
        query = api.QUEUE if page == self.queue_page else api.PLUGINS
        if page != self.queue_page:
            page.setEnabled(False)

        def receive(data):
            if serial != self.serial:
                return
            if page == self.queue_page:
                self.tasks.match_queue(data["jobQueue"])
                self.track_generation_jobs(data["jobQueue"])
                self.show_queue(data["jobQueue"])
                self.poll.start()
            else:
                page.setEnabled(True)
                page.load(data)

        self.client.send(
            self.instances.currentText(),
            self.key,
            query,
            {},
            receive,
        )

    def track_generation_jobs(self, jobs):
        active = {}
        for job in jobs:
            if job["description"] != "Generating..." or job["status"] not in {
                "READY",
                "RUNNING",
            }:
                continue
            identity = f"{job['id']}@{job['addTime']}"
            if self.pending_generation and self.pending_generation[0] == job["id"]:
                active[identity] = self.pending_generation[1]
            elif identity in self.generations:
                active[identity] = self.generations[identity]
        self.pending_generation = None
        if active != self.generations:
            self.generations = active
            self.settings.setValue(self.generation_key, active)
            self.settings.sync()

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
                else:
                    item = QueueItem(self.queue)
                item.job = job
                progress = job["progress"]
                values = [
                    job["id"],
                    job["description"],
                    job["status"].title(),
                    "" if progress is None else f"{progress:.1%}",
                    ", ".join(job["subTasks"]) if job["subTasks"] else "",
                ]
                item.sort_keys = [
                    int(uid),
                    values[1].casefold(),
                    values[2],
                    (progress is not None, progress),
                    values[4].casefold(),
                    None,
                ]
                item.update_duration(now)
                for column, value in enumerate(values):
                    item.setText(column, value)
                for column in (1, 4):
                    item.setToolTip(column, item.text(column))
            self.queue.setSortingEnabled(True)

        if any(job["status"] in {"RUNNING", "STOPPING"} for job in jobs):
            if not self.duration_timer.isActive():
                self.duration_timer.start()
        else:
            self.duration_timer.stop()

        types = sorted({job["description"] for job in jobs}, key=str.casefold)
        combo = self.task_type
        if types != [combo.itemData(i) for i in range(1, combo.count())]:
            current = combo.currentData()
            with QSignalBlocker(combo):
                combo.clear()
                combo.addItem("All task types")
                for description in types:
                    combo.addItem(description.removesuffix("..."), description)
                if current in types:
                    combo.setCurrentIndex(combo.findData(current))
        self.filter_queue()

    def update_durations(self):
        now = datetime.now(UTC)
        for item in list(self.rows()):
            if item.job["status"] in {"RUNNING", "STOPPING"}:
                item.update_duration(now)

    def update_details(self):
        item = self.queue.currentItem()
        self.task_details.show_task(item if item and item.isSelected() else None)

    def rows(self):
        for i in range(self.queue.topLevelItemCount()):
            yield self.queue.topLevelItem(i)

    def filter_queue(self):
        task_type = self.task_type.currentData()
        with QSignalBlocker(self.queue):
            for item in self.rows():
                hidden = task_type is not None and item.text(1) != task_type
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

    def copy_logs(self):
        rows = []
        for index in range(self.logs.topLevelItemCount()):
            item = self.logs.topLevelItem(index)
            rows.append("\t".join(item.text(i) for i in range(self.logs.columnCount())))
        QApplication.clipboard().setText("\n".join(rows))

    def clear_logs(self):
        self.cleared_logs = self.log_entries.copy()
        self.logs.clear()

    def show_logs(self, entries):
        scroll = self.logs.verticalScrollBar()
        position = scroll.value()
        self.logs.clear()
        self.log_entries.clear()
        for entry in entries:
            key = time, level, message = entry["time"], entry["level"], entry["message"]
            self.log_entries[key] += 1
            if self.log_entries[key] <= self.cleared_logs[key]:
                continue
            item = QTreeWidgetItem(self.logs, [timestamp(time), level, message])
            item.setToolTip(2, message)
        scroll.setValue(position)

    def selection(self):
        self.update_details()
        self.move_to_drafts.setEnabled(self.movable_job() is not None)
        count = len(self.cancellable_ids())
        self.stop.setText(
            "Cancel Selected Task" if count == 1 else f"Cancel Selected Tasks ({count})"
        )
        self.stop.setEnabled(count > 0)

    @staticmethod
    def is_cancellable(item):
        return not item.isHidden() and item.text(2) in {"Ready", "Running"}

    def cancellable_ids(self):
        return [
            item.text(0)
            for item in self.queue.selectedItems()
            if self.is_cancellable(item)
        ]

    def queue_menu(self, pos):
        item = self.queue.itemAt(pos)
        if item is None:
            return
        task = self.tasks.config_for(item.job)
        menu = QMenu(self.queue)
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        view = menu.addAction("View task settings...")
        view.setEnabled(task is not None)
        view.triggered.connect(lambda: self.tasks.view(task))
        menu.popup(self.queue.viewport().mapToGlobal(pos))

    def movable_job(self):
        selected = self.queue.selectedItems()
        if len(selected) == 1 and self.is_cancellable(selected[0]):
            job = selected[0].job
            if job["description"] == "Optimising database...":
                return job["id"], "Optimize database"
            identity = f"{job['id']}@{job['addTime']}"
            if job["description"] == "Generating..." and identity in self.generations:
                return job["id"], self.generations[identity]

    def move_job_to_drafts(self):
        uid, title = self.movable_job()
        self.mutate(api.STOP, {"id": uid}, move_title=title)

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

    def mutate(self, query, variables, *, draft_path=None, move_title=None):
        for dock in self.settings_docks:
            dock.setEnabled(False)
        self.poll.stop()
        self.serial += 1
        self.centralWidget().setEnabled(False)
        self.menuBar().setEnabled(False)

        def complete(data):
            for dock in self.settings_docks:
                dock.setEnabled(True)
            if query in (api.CONFIGURE, api.CONFIGURE_SCAN):
                saved = (
                    self.generation if query == api.CONFIGURE else self.scan_defaults
                )
                saved.baseline = saved.values()
                self.refresh_settings()
            self.centralWidget().setEnabled(True)
            self.menuBar().setEnabled(True)
            if move_title and data["stopJob"]:
                self.tasks.save({"title": move_title, "checks": {}})
            if draft_path and any(data.values()):
                task = self.tasks.mark_sent(draft_path, next(iter(data.values())))
                if "metadataGenerate" in data:
                    self.pending_generation = (data["metadataGenerate"], task["title"])
                self.task_type.setCurrentIndex(0)
                self.tabs.setCurrentWidget(self.queue_page)
            else:
                self.refresh()

        self.client.send(
            self.instances.currentText(), self.key, query, variables, complete
        )


def main():
    app = QApplication(sys.argv)
    window = Window(preferences())
    window.show()
    if not window.instances.count():
        window.edit(None)
    return app.exec()
