import sys
from dataclasses import replace
from datetime import datetime

import keyring
import qt_themes
from PySide6.QtCore import QSignalBlocker, Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDockWidget,
    QHBoxLayout,
    QHeaderView,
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
from .tasks import TaskDialog
from .updates import UpdateDialog


def table(labels):
    view = QTreeWidget()
    view.setRootIsDecorated(False)
    view.setUniformRowHeights(True)
    view.setHeaderLabels(labels)
    view.header().setStretchLastSection(False)
    return view


class QueueItem(QTreeWidgetItem):
    def __lt__(self, other):
        column = self.treeWidget().sortColumn()
        return self.sort_keys[column] < other.sort_keys[column]


def timestamp(value):
    return datetime.fromisoformat(value).astimezone().strftime("%x %X")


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
        self.tabs = QTabWidget()
        self.tabs.setMovable(True)
        layout.addWidget(self.tabs)
        self.queue_page = QWidget()
        self.tabs.addTab(self.queue_page, "Queue")
        self.plugins = Plugins(self.mutate)
        self.tabs.addTab(self.plugins, "Plugins")
        self.tabs.currentChanged.connect(self.refresh)
        layout = QVBoxLayout(self.queue_page)
        self.task_type = QComboBox()
        self.task_type.setAccessibleName("Task type")
        self.task_type.addItem("All task types")
        self.task_type.currentIndexChanged.connect(self.filter_queue)
        layout.addWidget(self.task_type)
        self.queue = table(["ID", "Task", "Status", "Progress", "Subtasks", "Added"])
        header = self.queue.header()
        header.setSectionsMovable(True)
        header.setFirstSectionMovable(True)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        for column, width in enumerate((70, 230, 110, 110, 190, 180)):
            header.resizeSection(column, width)
        header.setSortIndicator(0, Qt.SortOrder.AscendingOrder)
        self.queue.setSortingEnabled(True)
        self.queue.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.queue.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        layout.addWidget(self.queue)
        actions = QHBoxLayout()
        layout.addLayout(actions)
        self.add_task = QPushButton("Queue Task")
        tasks = QMenu(self.add_task)
        for title, operation in [
            ("Scan library", api.SCAN),
            ("Clean library", api.CLEAN),
            ("Clean generated files", api.CLEAN_GENERATED),
        ]:
            tasks.addAction(
                title + "...",
                lambda checked=False, name=title, query=operation: self.open_task(
                    name, query
                ),
            )
        tasks.addSeparator()
        for title, operation in api.TASKS.items():
            tasks.addAction(
                title, lambda checked=False, query=operation: self.mutate(query, {})
            )
        self.add_task.setMenu(tasks)
        actions.addWidget(self.add_task)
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
        self.cancel_all = QPushButton("Cancel All")
        self.cancel_all.clicked.connect(self.select_all.click)
        self.cancel_all.clicked.connect(self.stop.click)
        actions.addWidget(self.cancel_all)
        self.queue.itemSelectionChanged.connect(self.selection)
        self.activity = QDockWidget("Activity", self)
        self.activity.setObjectName("activity")
        self.logs = table(["Time", "Level", "Message"])
        self.logs.header().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.logs.header().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.activity.setWidget(self.logs)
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
        for dock in self.settings_docks:
            self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, dock)
            view.addAction(dock.toggleViewAction())
        self.resizeDocks([self.generation], [340], Qt.Orientation.Horizontal)
        self.menuBar().addMenu("&Help").addAction(
            "Check for &updates…", self.show_updates
        )
        self.activity.visibilityChanged.connect(self.refresh_logs)
        self.load_instances()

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
        self.task_type.setCurrentIndex(0)
        self.show_queue([])
        self.logs.clear()
        for dock in self.settings_docks:
            dock.revert()
        self.plugins.listing.clear()
        self.plugins.search.clear()
        self.plugins.enabled_filter.setCurrentIndex(-1)
        active = self.instances.currentIndex() >= 0
        for widget in (
            self.edit_action,
            self.remove_action,
            self.refresh_button,
            self.add_task,
            self.tabs,
        ):
            widget.setEnabled(active)
        if active:
            uid = self.instances.currentData()
            self.settings.setValue("current", uid)
            self.key = credentials(self.settings, uid)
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
        query = api.QUEUE if page == self.queue_page else api.PLUGINS
        if page != self.queue_page:
            page.setEnabled(False)

        def receive(data):
            if serial != self.serial:
                return
            if page == self.queue_page:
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

    def show_queue(self, jobs):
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
                progress = job["progress"]
                values = [
                    job["id"],
                    job["description"],
                    job["status"].title(),
                    "" if progress is None else f"{progress:.1%}",
                    ", ".join(job["subTasks"]) if job["subTasks"] else "",
                    timestamp(job["addTime"]),
                ]
                item.sort_keys = (
                    int(uid),
                    values[1].casefold(),
                    values[2],
                    (progress is not None, progress),
                    values[4].casefold(),
                    datetime.fromisoformat(job["addTime"]),
                )
                for column, value in enumerate(values):
                    item.setText(column, value)
                for column in (1, 4):
                    item.setToolTip(column, item.text(column))
            self.queue.setSortingEnabled(True)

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

    def show_logs(self, entries):
        scroll = self.logs.verticalScrollBar()
        position = scroll.value()
        self.logs.clear()
        for entry in entries:
            item = QTreeWidgetItem(
                self.logs, [timestamp(entry["time"]), entry["level"], entry["message"]]
            )
            item.setToolTip(2, entry["message"])
        scroll.setValue(position)

    def selection(self):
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

    def open_task(self, title, operation):
        dialog = TaskDialog(
            self, title, operation, self.instances.currentText(), self.key
        )
        dialog.accepted.connect(
            lambda: self.mutate(operation, {"input": dialog.options()})
        )
        dialog.open()

    def mutate(self, query, variables):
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
