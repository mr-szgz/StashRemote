import sys
from dataclasses import replace
from datetime import datetime

import keyring
import qt_themes
from PySide6.QtCore import QSignalBlocker, QTimer
from PySide6.QtGui import QActionGroup, QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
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
from .profiles import APP, credentials, edit_instance, preferences
from .tasks import TaskDialog


def table(labels, stretch):
    view = QTreeWidget()
    view.setRootIsDecorated(False)
    view.setUniformRowHeights(True)
    view.setHeaderLabels(labels)
    header = view.header()
    header.setStretchLastSection(False)
    for i in range(len(labels)):
        header.setSectionResizeMode(
            i,
            QHeaderView.ResizeMode.Stretch
            if i in stretch
            else QHeaderView.ResizeMode.ResizeToContents,
        )
    return view


def timestamp(value):
    return datetime.fromisoformat(value).astimezone().strftime("%x %X")


class Window(QMainWindow):
    def __init__(self, settings):
        super().__init__()
        self.settings = settings
        self.client = api.Stash(self)
        self.setWindowTitle(APP)
        self.resize(960, 530)
        self.serial = 0
        self.poll = QTimer(self, singleShot=True, interval=3000)
        self.poll.timeout.connect(self.refresh)

        menu = self.menuBar().addMenu("&Instance")
        menu.addAction("&Add...", lambda: self.edit(None))
        self.edit_action = menu.addAction(
            "&Edit...", lambda: self.edit(self.instances.currentData())
        )
        self.remove_action = menu.addAction("&Remove...", self.remove)
        menu.addSeparator()
        self.parallel = menu.addAction("&Parallel tasks...", self.configure)
        self.parallel.setEnabled(False)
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
        row.addWidget(self.refresh_button)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs)
        page = QWidget()
        jobs = QVBoxLayout(page)
        self.task_type = QComboBox()
        self.task_type.setAccessibleName("Task type")
        self.task_type.addItem("All task types")
        self.task_type.currentIndexChanged.connect(self.filter_queue)
        jobs.addWidget(self.task_type)
        self.queue = table(
            ["ID", "Task", "Status", "Progress", "Subtasks", "Added"], {1, 4}
        )
        self.queue.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.queue.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        jobs.addWidget(self.queue)
        actions = QHBoxLayout()
        jobs.addLayout(actions)
        self.add_task = QPushButton("Queue task")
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
        self.select_all = QPushButton("Select all")
        self.select_all.clicked.connect(self.queue.selectAll)
        actions.addWidget(self.select_all)
        self.select_done = QPushButton("Select done")
        self.select_done.clicked.connect(self.select_completed)
        actions.addWidget(self.select_done)
        self.stop = QPushButton()
        self.stop.clicked.connect(self.stop_jobs)
        actions.addWidget(self.stop)
        self.queue.itemSelectionChanged.connect(self.selection)
        self.tabs.addTab(page, "Queue")
        self.logs = table(["Time", "Level", "Message"], {2})
        self.tabs.addTab(self.logs, "Activity")
        self.tabs.currentChanged.connect(self.refresh)
        self.load_instances()

    def add_themes(self):
        self.native = QApplication.style().objectName()
        menu = self.menuBar().addMenu("&Theme")
        group = QActionGroup(menu)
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
        for name in ["", *self.themes]:
            action = menu.addAction(
                name.replace("_", " ").title() if name else "System"
            )
            group.addAction(action)
            action.setData(name)
            action.setCheckable(True)
            action.setChecked(name == current)
        group.triggered.connect(lambda action: self.apply_theme(action.data()))
        if current:
            self.apply_theme(current)

    def apply_theme(self, name):
        if name:
            qt_themes.set_theme(self.themes[name])
        else:
            qt_themes.set_theme(None, style=self.native)
        self.settings.setValue("theme", name)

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
        self.parallel.setEnabled(False)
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

    def refresh(self):
        self.poll.stop()
        self.serial += 1
        serial = self.serial
        activity = self.tabs.currentWidget() is self.logs

        def receive(data):
            if serial != self.serial:
                return
            if activity:
                self.show_logs(data["logs"])
            else:
                self.show_queue(data["jobQueue"])
                self.count = data["configuration"]["general"]["parallelTasks"]
                self.parallel.setEnabled(True)
            self.poll.start()

        self.client.send(
            self.instances.currentText(),
            self.key,
            api.LOGS if activity else api.QUEUE,
            {},
            receive,
        )

    def show_queue(self, jobs):
        # Keep surviving items in place so Qt retains the Shift-click anchor.
        ids = {job["id"] for job in jobs}
        with QSignalBlocker(self.queue):
            for i in reversed(range(self.queue.topLevelItemCount())):
                if self.queue.topLevelItem(i).text(0) not in ids:
                    self.queue.takeTopLevelItem(i)
            items = {item.text(0): item for item in self.rows()}
            for i, job in enumerate(jobs):
                uid = job["id"]
                if uid in items:
                    item = items[uid]
                    index = self.queue.indexOfTopLevelItem(item)
                    if index != i:
                        selected = item.isSelected()
                        self.queue.takeTopLevelItem(index)
                        self.queue.insertTopLevelItem(i, item)
                        item.setSelected(selected)
                else:
                    item = QTreeWidgetItem()
                    self.queue.insertTopLevelItem(i, item)
                progress = job["progress"]
                values = [
                    job["id"],
                    job["description"],
                    job["status"].title(),
                    "" if progress is None else f"{progress:.1%}",
                    ", ".join(job["subTasks"]) if job["subTasks"] else "",
                    timestamp(job["addTime"]),
                ]
                for column, value in enumerate(values):
                    item.setText(column, value)
                for column in (1, 4):
                    item.setToolTip(column, item.text(column))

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
            "Cancel selected task" if count == 1 else f"Cancel selected tasks ({count})"
        )
        self.stop.setEnabled(count > 0)

    def cancellable_ids(self):
        return [
            item.text(0)
            for item in self.queue.selectedItems()
            if item.text(2) in {"Ready", "Running"}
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

    def configure(self):
        count, accepted = QInputDialog.getInt(
            self, "Scan and generation", "Parallel tasks", self.count, 0
        )
        if accepted and count != self.count:
            self.mutate(api.CONFIGURE, {"count": count})

    def open_task(self, title, operation):
        dialog = TaskDialog(
            self, title, operation, self.instances.currentText(), self.key
        )
        dialog.accepted.connect(
            lambda: self.mutate(operation, {"input": dialog.options()})
        )
        dialog.open()

    def mutate(self, query, variables):
        self.poll.stop()
        self.serial += 1
        self.centralWidget().setEnabled(False)
        self.menuBar().setEnabled(False)

        def complete(data):
            if query == api.CONFIGURE:
                self.count = data["configureGeneral"]["parallelTasks"]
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
