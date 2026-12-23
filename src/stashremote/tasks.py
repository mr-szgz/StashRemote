import json
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime, timedelta
from threading import Condition, Event
from time import monotonic, time, time_ns

from PySide6.QtCore import (
    QDate,
    QDateTime,
    QObject,
    QSignalBlocker,
    Qt,
    QThreadPool,
    QTime,
    QTimer,
    Signal,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDateTimeEdit,
    QDialog,
    QDialogButtonBox,
    QDockWidget,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLayout,
    QLineEdit,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QTimeEdit,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from . import api
from .paths import (
    AGE_UNITS,
    FolderBrowser,
    favorite_paths_key,
    folder_path,
)
from .properties import PropertyList, list_rows, list_summary

TASKS = {
    "Scan library": api.SCAN,
    "Clean library": api.CLEAN,
    "Clean generated files": api.CLEAN_GENERATED,
    **api.TASKS,
}

SMART_TASKS = {"Smart Scan Library": "Scan library", "Smart Clean": "Clean library"}

QUEUE_TITLES = {
    "Scanning...": "Scan library",
    "Cleaning...": "Clean library",
    "Cleaning generated files...": "Clean generated files",
    "Optimising database...": "Optimize database",
    **{title: title for title in TASKS},
}

SCAN_OPTIONS = {
    "scanGenerateCovers": "Covers",
    "scanGeneratePreviews": "Video previews",
    "scanGenerateImagePreviews": "Image previews",
    "scanGenerateClipPreviews": "Image clip previews",
    "scanGenerateSprites": "Sprites",
    "scanGenerateThumbnails": "Image thumbnails",
    "scanGeneratePhashes": "Video perceptual hashes",
    "scanGenerateImagePhashes": "Image perceptual hashes",
}

GENERATED_OPTIONS = {
    "blobFiles": "Blobs",
    "sprites": "Sprites and VTT files",
    "screenshots": "Previews",
    "transcodes": "Transcodes",
    "markers": "Markers",
    "imageThumbnails": "Image thumbnails and clips",
}


REMOVE_MISSING = "Remove library entries for missing files"


def task_settings(task):
    title = task["title"]
    settings = {"title": title, "checks": task["checks"]}
    if TASKS[title] in (api.SCAN, api.CLEAN):
        settings["paths"] = task["paths"]
    if TASKS[title] == api.SCAN:
        settings["time"] = task["time"]
    return settings


def task_form_state(task):
    state = task.copy()
    if "paths" in state:
        state.update(scope=int(bool(state["paths"])), pathText="", expanded=[])
    return state


def form_checks(task):
    checks = task["checks"].copy()
    if TASKS[task["title"]] == api.CLEAN:
        checks["removeMissing"] = not checks.pop("dryRun")
    return checks


def task_properties(task):
    labels = (
        SCAN_OPTIONS
        | GENERATED_OPTIONS
        | {
            "rescan": "Rescan unchanged files",
            "dryRun": "Dry run",
            "removeMissing": REMOVE_MISSING,
            "ignoreZipFileContents": "Ignore ZIP file contents",
        }
    )
    rows = []
    if "paths" in task:
        if task["paths"]:
            rows.extend(list_rows("Path", "Paths", task["paths"]))
        else:
            rows.append(("Paths", "All library paths"))
    if "time" in task:
        time = task["time"]
        if time["mode"] == 1:
            rows.append(
                (
                    "Modified since",
                    QDateTime.fromMSecsSinceEpoch(time["since"]).toString(
                        "yyyy-MM-dd HH:mm:ss"
                    ),
                )
            )
        elif time["mode"] == 2:
            units = ("hours", "minutes", "days")[time["units"]]
            rows.append(("Modified in the last", f"{time['duration']} {units}"))
        else:
            rows.append(("Modification time", "Any"))
    rows.extend(
        (labels[field], "Yes" if checked else "No")
        for field, checked in form_checks(task).items()
    )
    return rows


@dataclass
class Automation:
    enabled: bool = False
    scheduled: bool = False
    minutes: int = 30
    hours: int = 1
    daily: str = "00:00"
    due: float | None = None
    idle_fired: bool = False

    def advance(self, now):
        if self.hours:
            interval = self.hours * 3600
            anchor = now if self.due is None else self.due
            self.due = anchor + ((now - anchor) // interval + 1) * interval
        else:
            today = datetime.fromtimestamp(now).date()
            local = datetime.combine(
                today, datetime.strptime(self.daily, "%H:%M").time()
            )
            if local.timestamp() <= now:
                local += timedelta(days=1)
            self.due = local.timestamp()


class TaskTemplates(QDockWidget):
    def __init__(self, tasks):
        super().__init__("Task Templates", tasks.host)
        self.setObjectName("taskTemplates")
        self.setWidget(QWidget())
        self.tasks = tasks
        self.settings = tasks.settings
        layout = QVBoxLayout(self.widget())
        layout.setContentsMargins(0, 0, 0, 0)
        self.listing = QTreeWidget()
        self.listing.setRootIsDecorated(False)
        self.listing.setHeaderLabels(["Task", "Auto"])
        self.listing.header().setStretchLastSection(False)
        self.listing.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.listing.header().setSectionResizeMode(
            1, QHeaderView.ResizeMode.ResizeToContents
        )
        self.listing.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.listing.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.listing.customContextMenuRequested.connect(self.template_menu)
        self.listing.itemDoubleClicked.connect(
            lambda item, column: self.edit(item) if column == 0 else None
        )
        layout.addWidget(self.listing, 1)
        actions = QHBoxLayout()
        layout.addLayout(actions)
        self.menu = QMenu(self)
        self.create_button = QPushButton("Create Task")
        self.edit_button = QPushButton("Edit")
        self.delete_button = QPushButton("Delete")
        self.create_button.clicked.connect(self.create_task)
        self.edit_button.clicked.connect(
            lambda: self.edit(self.listing.selectedItems()[0])
        )
        self.delete_button.clicked.connect(self.delete_selected)
        self.buttons = (self.create_button, self.edit_button, self.delete_button)
        for button in self.buttons:
            actions.addWidget(button)
            self.menu.addAction(button.text(), button.click)
        self.controls = QWidget()
        layout.addWidget(self.controls)
        self.form = QFormLayout(self.controls)
        self.form.setContentsMargins(0, 0, 0, 0)
        self.trigger = QComboBox()
        self.trigger.addItems(["Queue idle", "Schedule"])
        self.minutes = QSpinBox()
        self.minutes.setRange(1, 2_147_483_647)
        self.minutes.setSuffix(" min")
        self.cadence = QComboBox()
        for label, hours in (("Hourly", 1), ("Every 6 hours", 6), ("Daily", 0)):
            self.cadence.addItem(label, hours)
        self.daily = QTimeEdit()
        self.daily.setDisplayFormat("HH:mm")
        self.form.addRow("Trigger", self.trigger)
        self.form.addRow("Idle for", self.minutes)
        self.form.addRow("Repeat", self.cadence)
        self.form.addRow("Local time", self.daily)
        self.timer = QTimer(self, interval=1000)
        self.timer.timeout.connect(self.check_schedule)
        self.trigger.currentIndexChanged.connect(self.configure)
        self.minutes.valueChanged.connect(self.configure)
        self.cadence.currentIndexChanged.connect(self.configure)
        self.daily.timeChanged.connect(self.configure)
        self.listing.itemChanged.connect(self.toggle)
        self.listing.itemSelectionChanged.connect(self.selection)
        self.selection()

    def selection(self):
        count = len(self.listing.selectedItems())
        self.create_button.setEnabled(count == 1)
        self.edit_button.setEnabled(count == 1)
        self.delete_button.setEnabled(count > 0)
        for action, button in zip(self.menu.actions(), self.buttons):
            action.setEnabled(button.isEnabled())

        self.controls.setVisible(count == 1)
        if count == 1:
            rule = self.listing.selectedItems()[0].rule
            with (
                QSignalBlocker(self.trigger),
                QSignalBlocker(self.minutes),
                QSignalBlocker(self.cadence),
                QSignalBlocker(self.daily),
            ):
                self.trigger.setCurrentIndex(int(rule.scheduled))
                self.minutes.setValue(rule.minutes)
                self.cadence.setCurrentIndex(self.cadence.findData(rule.hours))
                self.daily.setTime(QTime.fromString(rule.daily, "HH:mm"))
            self.show_timing(rule)

    def show_timing(self, rule):
        self.form.setRowVisible(self.minutes, not rule.scheduled)
        self.form.setRowVisible(self.cadence, rule.scheduled)
        self.form.setRowVisible(self.daily, rule.scheduled and not rule.hours)

    def configure(self):
        item = self.listing.selectedItems()[0]
        rule = item.rule
        rule.scheduled = self.trigger.currentIndex() == 1
        rule.minutes = self.minutes.value()
        rule.hours = self.cadence.currentData()
        rule.daily = self.daily.time().toString("HH:mm")
        self.show_timing(rule)
        self.restart(item)

    def toggle(self, item, column):
        if column == 1:
            item.rule.enabled = item.checkState(1) == Qt.CheckState.Checked
            self.restart(item)

    def restart(self, item):
        item.idle_since = None
        rule = item.rule
        rule.idle_fired = False
        rule.due = None
        if rule.enabled and rule.scheduled:
            rule.advance(time())
        self.persist(item)
        self.update_timer()

    def persist(self, item):
        data = dict(item.template, automation=asdict(item.rule))
        self.settings.setValue(item.path, json.dumps(data))
        self.settings.sync()

    def enabled_items(self):
        for index in range(self.listing.topLevelItemCount()):
            item = self.listing.topLevelItem(index)
            if item.rule.enabled:
                yield item

    def update_timer(self):
        if any(item.rule.scheduled for item in self.enabled_items()):
            self.timer.start()
        else:
            self.timer.stop()

    def check_schedule(self):
        now = time()
        for item in self.enabled_items():
            rule = item.rule
            if rule.scheduled and now >= rule.due:
                rule.advance(now)
                self.persist(item)
                self.tasks.submit_template(item.template)

    def observe_queue(self, jobs):
        busy = any(job["status"] in {"RUNNING", "STOPPING"} for job in jobs)
        now = monotonic()
        for item in self.enabled_items():
            rule = item.rule
            if rule.scheduled:
                continue
            if busy:
                item.idle_since = None
                if rule.idle_fired:
                    rule.idle_fired = False
                    self.persist(item)
            elif item.idle_since is None:
                item.idle_since = now
            elif not rule.idle_fired and now - item.idle_since >= rule.minutes * 60:
                rule.idle_fired = True
                self.persist(item)
                self.tasks.submit_template(item.template)

    def template_menu(self, position):
        item = self.listing.itemAt(position)
        if item is None:
            return
        if not item.isSelected():
            self.listing.setCurrentItem(item)
        self.menu.popup(self.listing.viewport().mapToGlobal(position))

    def load(self, uid):
        self.group = f"instances/{uid}/templates"
        self.listing.clear()
        self.settings.beginGroup(self.group)
        for key in sorted(self.settings.childKeys(), key=int):
            self.add_item(key, json.loads(self.settings.value(key)))
        self.settings.endGroup()
        self.update_timer()

    def add_item(self, key, template):
        item = QTreeWidgetItem(self.listing, [template["name"]])
        item.path = f"{self.group}/{key}"
        item.rule = Automation(**template.pop("automation", {}))
        item.idle_since = None
        item.template = template
        with QSignalBlocker(self.listing):
            item.setCheckState(
                1,
                Qt.CheckState.Checked if item.rule.enabled else Qt.CheckState.Unchecked,
            )
        return item

    def save_template(self, task):
        base = f"{task['title']} - {date.today()}"
        name = base
        number = 1
        while self.listing.findItems(name, Qt.MatchFlag.MatchExactly):
            number += 1
            name = f"{base} {number}"
        template = dict(task_settings(task), name=name)
        item = self.add_item(str(time_ns()), template)
        self.persist(item)
        self.show()
        self.raise_()
        self.listing.setFocus()
        self.listing.setCurrentItem(item)
        self.listing.scrollToItem(item)

    def edit(self, item):
        title = item.template["title"]
        dialog = TaskDialog(
            self.tasks.host,
            title,
            TASKS[title],
            self.tasks.host.instances.currentText(),
            self.tasks.host.key,
            task_form_state(item.template),
            None,
            template=True,
        )

        def save():
            item.template = dialog.snapshot()
            item.setText(0, item.template["name"])
            self.persist(item)

        dialog.accepted.connect(save)
        dialog.open()

    def create_task(self):
        template = self.listing.selectedItems()[0].template
        self.tasks.duplicate_task(template)
        self.tasks.host.tabs.setCurrentWidget(self.tasks)
        self.tasks.focus_draft()

    def delete_selected(self):
        items = self.listing.selectedItems()
        question = (
            f"Delete {items[0].text(0)}?"
            if len(items) == 1
            else f"Delete {len(items)} selected templates?"
        )
        if self.tasks.confirm_delete("Delete task templates", question):
            for item in items:
                self.settings.remove(item.path)
                self.listing.takeTopLevelItem(self.listing.indexOfTopLevelItem(item))
            self.settings.sync()
            self.update_timer()


class Tasks(QWidget):
    def __init__(self, window):
        super().__init__()
        self.host = window
        self.settings = window.settings
        self.sent = {}
        self.pending = {}
        layout = QVBoxLayout(self)
        grid = QGridLayout()
        layout.addLayout(grid)
        self.buttons = {}
        for i, title in enumerate([*TASKS, *SMART_TASKS]):
            if title in api.TASKS:
                button = QPushButton(title)
                button.clicked.connect(
                    lambda checked=False, name=title: self.save(
                        {"title": name, "checks": {}}
                    )
                )
            else:
                button = QPushButton(title + "...")
                button.clicked.connect(
                    lambda checked=False, name=title: self.open_task(name)
                )
            grid.addWidget(button, i // 3, i % 3)
            self.buttons[title] = button
        self.show_server = QCheckBox("Show server jobs")
        self.show_server.toggled.connect(
            lambda: self.load(window.instances.currentData())
        )
        layout.addWidget(self.show_server)
        self.drafts = QTreeWidget()
        self.drafts.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.drafts.setRootIsDecorated(False)
        self.drafts.setHeaderLabels(["Task", "Paths"])
        self.drafts.itemDoubleClicked.connect(self.edit)
        self.menu = QMenu(self.drafts)
        self.drafts.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.drafts.customContextMenuRequested.connect(self.task_menu)
        layout.addWidget(self.drafts, 1)
        self.edit_button = QPushButton()
        self.edit_button.clicked.connect(self.edit)
        self.duplicate_button = QPushButton("Duplicate")
        self.duplicate_button.clicked.connect(
            lambda: self.duplicate_task(self.drafts.selectedItems()[0].task)
        )
        self.delete_button = QPushButton("Delete")
        self.delete_button.clicked.connect(self.delete_selected)
        self.queue_button = QPushButton("Queue")
        self.queue_button.clicked.connect(self.queue_selected)
        actions = QHBoxLayout()
        self.auto_queue = QCheckBox("Automatically move to the Queue tab")
        self.auto_queue.setChecked(True)
        actions.addWidget(self.auto_queue)
        actions.addStretch()
        actions.addWidget(self.edit_button)
        actions.addWidget(self.duplicate_button)
        actions.addWidget(self.delete_button)
        actions.addWidget(self.queue_button)
        layout.addLayout(actions)
        self.templates = TaskTemplates(self)
        self.drafts.itemSelectionChanged.connect(self.selection)
        self.selection()

    def selection(self):
        items = self.drafts.selectedItems()
        sent = bool(len(items) == 1 and items[0].text(2))
        self.edit_button.setText("View task settings..." if sent else "Edit")
        self.duplicate_button.setEnabled(len(items) == 1)
        self.delete_button.setEnabled(len(items) == 1)
        self.edit_button.setEnabled(
            sent or bool(len(items) == 1 and items[0].text(0) not in api.TASKS)
        )
        self.queue_button.setEnabled(
            bool(items)
            and all(
                not item.text(2) and item.data(1, Qt.ItemDataRole.UserRole)
                for item in items
            )
        )

    def task_menu(self, position):
        item = self.drafts.itemAt(position)
        if item is None:
            return
        if not item.isSelected():
            self.drafts.setCurrentItem(item)
        self.menu.clear()
        for button in (self.edit_button, self.duplicate_button, self.delete_button):
            action = self.menu.addAction(button.text(), button.click)
            action.setEnabled(button.isEnabled())
        self.menu.addAction(
            "Save as Task Template",
            lambda: self.templates.save_template(item.task),
        )
        self.menu.popup(self.drafts.viewport().mapToGlobal(position))

    def confirm_delete(self, title, question):
        return (
            QMessageBox.question(
                self,
                title,
                question,
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            == QMessageBox.StandardButton.Yes
        )

    def delete_selected(self):
        item = self.drafts.selectedItems()[0]
        path = f"{self.group}/{item.data(0, Qt.ItemDataRole.UserRole)}"
        question = (
            f"Delete local settings for {item.text(0)} (job {item.text(2)})?"
            if item.text(2)
            else f"Delete the {item.text(0)} draft?"
        )
        if self.confirm_delete("Delete task", question):
            if (
                "jobId" in item.task
                and (self.group, item.task["jobId"]) in self.pending
            ):
                del self.pending[self.group, item.task["jobId"]]
            self.settings.remove(path)
            self.settings.sync()
            self.load(self.host.instances.currentData())

    def submission(self, draft):
        title = draft["title"]
        operation = TASKS[title]
        if (
            operation == api.CLEAN_GENERATED
            and not draft["checks"]["dryRun"]
            and not self.confirm_delete(title, "Delete orphaned generated files?")
        ):
            return None
        variables = {} if title in api.TASKS else {"input": task_options(draft)}
        return operation, variables

    def submit_template(self, template):
        draft = task_settings(template)
        group = self.group
        url = self.host.instances.currentText()
        token = self.host.key
        request = self.submission(draft)
        if request is None:
            return
        draft_key = self.new_key()

        def received(data):
            job_id = next(iter(data.values()))
            self.record_job(group, draft_key, draft, job_id)
            if (
                group == self.group
                and self.host.instances.currentIndex() >= 0
                and self.show_server.isChecked()
            ):
                self.add_draft(draft_key, draft)
                self.drafts.resizeColumnToContents(2)

        self.host.client.send(url, token, *request, received)

    def queue_selected(self):
        batch = []
        for item in sorted(
            self.drafts.selectedItems(), key=self.drafts.indexOfTopLevelItem
        ):
            request = self.submission(item.task)
            if request is None:
                return
            batch.append((item, *request))

        def submit():
            item, operation, variables = batch.pop(0)

            def received(data):
                job_id = next(iter(data.values()))
                if job_id:
                    self.mark_sent(item, job_id)
                if batch:
                    submit()
                elif self.auto_queue.isChecked() and job_id:
                    self.host.task_type.setCurrentIndex(0)
                    self.host.tabs.setCurrentWidget(self.host.queue_page)
                else:
                    self.host.refresh_queue()

            self.host.mutate(operation, variables, on_result=received)

        submit()

    def record_job(self, group, key, task, job_id):
        path = f"{group}/{key}"
        task["jobId"] = job_id
        self.pending[group, job_id] = path, task
        self.settings.setValue(path, json.dumps(task))
        self.settings.sync()

    def mark_sent(self, item, job_id):
        self.record_job(
            self.group, item.data(0, Qt.ItemDataRole.UserRole), item.task, job_id
        )
        if self.show_server.isChecked():
            item.setText(2, job_id)
            self.selection()
        else:
            self.drafts.takeTopLevelItem(self.drafts.indexOfTopLevelItem(item))

    def match_queue(self, jobs):
        for job in jobs:
            if (self.group, job["id"]) in self.pending:
                path, task = self.pending.pop((self.group, job["id"]))
                task["addTime"] = job["addTime"]
                self.settings.setValue(path, json.dumps(task))
                self.settings.sync()
                self.sent[job["id"], job["addTime"]] = task

    def config_for(self, job):
        return self.sent.get((job["id"], job["addTime"]))

    def can_duplicate(self, job):
        if self.config_for(job) is not None:
            return True
        title = QUEUE_TITLES.get(job["description"])
        if title == "Scan library":
            return self.host.instance_settings.isEnabled()
        return title is not None

    def focus_draft(self):
        self.drafts.scrollToItem(self.drafts.currentItem())
        self.drafts.setFocus()

    def duplicate_task(self, task):
        self.save(task_settings(task))

    def duplicate(self, job):
        task = self.config_for(job)
        if task is not None:
            self.duplicate_task(task)
            return
        title = QUEUE_TITLES[job["description"]]
        self.save(self.default_task(title, []))

    def default_task(self, title, paths):
        draft = {"title": title, "checks": {}}
        if TASKS[title] == api.SCAN:
            draft.update(
                paths=paths,
                checks=self.host.instance_settings.scan_defaults.baseline,
                time={
                    "mode": 0,
                    "since": QDateTime.currentMSecsSinceEpoch(),
                    "duration": 24,
                    "units": 0,
                },
            )
        elif TASKS[title] == api.CLEAN:
            draft.update(
                paths=paths, checks={"ignoreZipFileContents": False, "dryRun": False}
            )
        elif TASKS[title] == api.CLEAN_GENERATED:
            draft["checks"] = dict.fromkeys([*GENERATED_OPTIONS, "dryRun"], False)
        return draft

    def add_draft(self, key, draft):
        columns = [draft["title"], ""]
        if "jobId" in draft:
            columns.append(draft["jobId"])
        item = QTreeWidgetItem(self.drafts, columns)
        if "paths" in draft:
            item.setText(1, list_summary(draft["paths"]))
            item.setToolTip(1, "\n".join(draft["paths"]))
        item.task = draft
        item.setData(0, Qt.ItemDataRole.UserRole, key)
        ready = TASKS[draft["title"]] != api.CLEAN_GENERATED or any(
            draft["checks"][field] for field in GENERATED_OPTIONS
        )
        item.setData(1, Qt.ItemDataRole.UserRole, ready)
        return item

    def load(self, uid, selected=None):
        keys = {
            i.data(0, Qt.ItemDataRole.UserRole) for i in self.drafts.selectedItems()
        }
        self.group = f"instances/{uid}/drafts"
        self.sent.clear()
        self.drafts.clear()
        show = self.show_server.isChecked()
        headers = ["Task", "Paths"]
        if show:
            headers.append("Job ID")
        self.drafts.setColumnCount(len(headers))
        self.drafts.setHeaderLabels(headers)
        self.drafts.header().setStretchLastSection(not show)
        self.drafts.header().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.settings.beginGroup(self.group)
        self.last_draft_key = 0
        for key in sorted(self.settings.childKeys(), key=int):
            self.last_draft_key = int(key)
            draft = json.loads(self.settings.value(key))
            if "jobId" in draft:
                if "addTime" in draft:
                    self.sent[draft["jobId"], draft["addTime"]] = draft
                if not show:
                    continue
            item = self.add_draft(key, draft)
            if key == selected:
                self.drafts.setCurrentItem(item)
            elif selected is None and key in keys:
                item.setSelected(True)
        self.settings.endGroup()
        self.drafts.resizeColumnToContents(0)
        if show:
            self.drafts.resizeColumnToContents(2)
        self.selection()

    def edit(self):
        if self.edit_button.isEnabled():
            item = self.drafts.selectedItems()[0]
            key = item.data(0, Qt.ItemDataRole.UserRole)
            if item.text(2):
                self.view(json.loads(self.settings.value(f"{self.group}/{key}")))
            else:
                self.open_task(item.text(0), key)

    def view(self, task):
        dialog = TaskDialog(
            self.host,
            task["title"],
            TASKS[task["title"]],
            self.host.instances.currentText(),
            self.host.key,
            task,
            None,
        )
        dialog.open()

    def new_key(self):
        self.last_draft_key = max(time_ns(), self.last_draft_key + 1)
        return str(self.last_draft_key)

    def save(self, draft, key=None):
        if key is None:
            key = self.new_key()
        self.settings.setValue(f"{self.group}/{key}", json.dumps(draft))
        self.settings.sync()
        self.load(self.host.instances.currentData(), key)

    def open_task(self, title, key=None):
        if title in SMART_TASKS:
            dialog = SmartTaskDialog(self.host, title)
            dialog.accepted.connect(
                lambda: self.save(self.default_task(SMART_TASKS[title], dialog.paths))
            )
            dialog.open()
            return
        path = f"{self.group}/{key}"
        window = self.host
        group = f"instances/{window.instances.currentData()}/taskDialogs/{title}"
        state_key = f"{group}/state"
        geometry_key = f"{group}/geometry"
        age_key = f"{group}/modifiedUnit"
        state = None
        if key:
            state = task_form_state(json.loads(self.settings.value(path)))
        elif self.settings.contains(state_key):
            state = json.loads(self.settings.value(state_key))
        operation = TASKS[title]
        dialog = TaskDialog(
            window,
            title,
            operation,
            window.instances.currentText(),
            window.key,
            state,
            self.settings.value(geometry_key),
        )
        if operation in (api.SCAN, api.CLEAN) and self.settings.contains(age_key):
            dialog.modified_unit.setCurrentIndex(
                dialog.modified_unit.findData(self.settings.value(age_key))
            )

        def remember(result):
            self.settings.setValue(geometry_key, dialog.saveGeometry())
            if operation in (api.SCAN, api.CLEAN):
                self.settings.setValue(age_key, dialog.modified_unit.currentData())
            if dialog.isEnabled() and (
                key is None or result == QDialog.DialogCode.Accepted
            ):
                self.settings.setValue(state_key, json.dumps(dialog.form_state()))
            self.settings.sync()

        dialog.accepted.connect(lambda: self.save(dialog.snapshot(), key))
        dialog.finished.connect(remember)
        dialog.open()


class SmartPathSearch(QObject):
    completed = Signal(list)

    def __init__(self, roots, dates, folders, start, end):
        super().__init__()
        self.cancelled = Event()
        self.condition = Condition()
        self.paused = False
        self.paths = {}
        self.roots = roots
        self.folders = folders
        self.progress = (0, len(folders), 0, "")
        self.start = start
        self.end = end
        self.dates = dates

    def set_paused(self, paused):
        with self.condition:
            self.paused = paused
            self.condition.notify_all()

    def cancel(self):
        self.cancelled.set()
        self.set_paused(False)

    def ready(self):
        self.condition.wait_for(lambda: not self.paused)
        return not self.cancelled.is_set()

    def run(self):
        start = self.start.toPython()
        end = self.end.toPython()
        paths = self.paths
        total = len(self.folders)
        for checked, folder in enumerate(self.folders, 1):
            with self.condition:
                if not self.ready():
                    return
                day = datetime.fromisoformat(folder["mod_time"]).astimezone().date()
                path = folder_path(folder["path"])
                if start <= day <= end and any(
                    path.is_relative_to(root) for root in self.roots
                ):
                    paths[path] = folder["path"]
                self.progress = (checked, total, len(paths), folder["path"])

        first = self.start.startOfDay().toMSecsSinceEpoch() * 1_000_000
        stop = self.end.addDays(1).startOfDay().toMSecsSinceEpoch() * 1_000_000
        checked = total

        def checking(path):
            with self.condition:
                if self.ready():
                    self.progress = (checked, None, len(paths), str(path))

        for path, folder in self.dates.tree(self.roots, self.cancelled, checking):
            with self.condition:
                if not self.ready():
                    return
                if folder.in_range(first, stop):
                    paths[path] = str(path)
                else:
                    paths.pop(path, None)
                checked += 1
                self.progress = (checked, None, len(paths), str(path))
        if not self.cancelled.is_set():
            self.completed.emit(sorted(paths.values()))


class SmartTaskDialog(QDialog):
    def __init__(self, window, title):
        super().__init__(window)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle(title)
        layout = QFormLayout(self)
        layout.setSizeConstraint(QLayout.SizeConstraint.SetFixedSize)
        self.start = QDateEdit(QDate.currentDate())
        self.end = QDateEdit(QDate.currentDate())
        for field in (self.start, self.end):
            field.setCalendarPopup(True)
            field.setDisplayFormat("yyyy-MM-dd")
        self.start.dateChanged.connect(self.range_changed)
        self.end.dateChanged.connect(self.range_changed)
        layout.addRow("From", self.start)
        layout.addRow("Through", self.end)
        self.progress = QProgressBar()
        self.progress.setMinimumWidth(520)
        self.progress.setTextVisible(False)
        self.progress.hide()
        layout.addRow(self.progress)
        self.timer = QTimer(self, interval=100)
        self.worker = None
        self.generation = 0
        self.pending = None
        self.paused = False
        self.timer.timeout.connect(self.update_progress)
        self.rejected.connect(self.stop_progress)
        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.status.hide()
        layout.addRow(self.status)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.submit = buttons.addButton("Save", QDialogButtonBox.ButtonRole.AcceptRole)
        self.pause = buttons.addButton("Pause", QDialogButtonBox.ButtonRole.ActionRole)
        self.pause.setEnabled(False)
        self.pause.clicked.connect(self.toggle_pause)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.search)
        layout.addRow(buttons)
        self.client = api.Stash(self)
        self.url = window.instances.currentText()
        self.key = window.key
        self.dates = window.dates

    def range_changed(self):
        self.status.hide()
        self.submit.setEnabled(self.start.date() <= self.end.date())

    def search(self):
        if self.paused:
            self.complete(sorted(self.worker.paths.values()) if self.worker else [])
            return
        self.worker = None
        self.started = monotonic()
        self.phase = "Loading libraries"
        self.progress.show()
        self.status.show()
        self.update_progress()
        self.timer.start()
        self.pause.setEnabled(True)
        self.submit.setEnabled(False)
        self.start.setEnabled(False)
        self.end.setEnabled(False)
        self.client.send(
            self.url, self.key, api.LIBRARIES, {}, self.step(self.find_paths)
        )

    def step(self, callback):
        generation = self.generation

        def receive(data):
            if generation != self.generation:
                return
            if self.paused:
                self.pending = lambda: callback(data)
            else:
                callback(data)

        return receive

    def toggle_pause(self):
        self.paused = not self.paused
        self.submit.setEnabled(self.paused)
        self.pause.setText("Resume" if self.paused else "Pause")
        if self.worker:
            self.worker.set_paused(self.paused)
        if self.paused:
            self.timer.stop()
            self.paused_at = monotonic()
            self.update_progress()
            if self.progress.maximum() == 0:
                self.progress.setRange(0, 1)
                self.progress.setValue(0)
            return
        duration = monotonic() - self.paused_at
        self.started += duration
        if self.worker:
            self.check_started += duration
        self.timer.start()
        self.update_progress()
        if self.pending:
            resume, self.pending = self.pending, None
            resume()

    def find_paths(self, data):
        self.phase = "Retrieving folder dates"
        self.update_progress()
        self.roots = [
            folder_path(root["path"])
            for root in data["configuration"]["general"]["stashes"]
        ]
        # FolderTimes uses a strict lower bound. Include midnight on the first day.
        since = self.start.date().startOfDay().toUTC().addSecs(-1)
        self.dates.request_times(
            lambda query, variables, receive: self.client.send(
                self.url, self.key, query, variables, receive
            ),
            datetime.fromtimestamp(since.toSecsSinceEpoch(), UTC),
            self.step(self.scan),
        )

    def scan(self, folders):
        self.check_started = monotonic()
        self.worker = SmartPathSearch(
            self.roots,
            self.dates,
            folders,
            self.start.date(),
            self.end.date(),
        )
        self.worker.completed.connect(
            self.step(self.complete), Qt.ConnectionType.QueuedConnection
        )
        self.destroyed.connect(self.worker.cancel)
        self.update_progress()
        QThreadPool.globalInstance().start(self.worker.run)

    def update_progress(self):
        now = monotonic()
        elapsed = int(now - self.started)
        if self.worker is None:
            self.progress.setRange(0, 0)
            self.status.setText(f"{self.phase}… {elapsed}s")
            return
        checked, total, matches, path = self.worker.progress
        text = f"Checked {checked:,}"
        if total:
            self.progress.setRange(0, total)
            self.progress.setValue(checked)
            text += f" of {total:,}"
        else:
            self.progress.setRange(0, 0)
        text += f" folders in {elapsed}s, {matches:,} " + (
            "match" if matches == 1 else "matches"
        )
        seconds = now - self.check_started
        if total and 0 < checked < total and seconds >= 1:
            text += f", about {seconds * (total - checked) / checked:.0f}s left"
        if path:
            text += "  "
            metrics = self.status.fontMetrics()
            width = self.progress.width() - metrics.horizontalAdvance(text)
            text += metrics.elidedText(path, Qt.TextElideMode.ElideMiddle, width)
        self.status.setToolTip(path)
        self.status.setText(text)

    def stop_progress(self):
        self.generation += 1
        self.paused = False
        self.pending = None
        self.pause.setText("Pause")
        self.pause.setEnabled(False)
        self.timer.stop()
        self.progress.hide()
        self.progress.reset()
        self.status.clear()
        self.status.setToolTip("")
        if self.worker is not None:
            self.worker.cancel()

    def complete(self, paths):
        self.stop_progress()
        if paths:
            self.paths = paths
            self.accept()
            return
        self.status.setText("No matching folders")
        self.submit.setEnabled(True)
        self.start.setEnabled(True)
        self.end.setEnabled(True)


class TaskDialog(QDialog, FolderBrowser):
    def __init__(
        self, parent, title, operation, url, key, state, geometry, *, template=False
    ):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle(title)
        self.setMinimumWidth(480)
        self.operation = operation
        self.template = template
        self.has_scope = operation in (api.SCAN, api.CLEAN)
        self.state = state
        self.saved_geometry = geometry
        self.url = url
        self.key = key
        self.client = api.Stash(self)
        self.checks = {}
        self.body = QVBoxLayout(self)
        if state and "jobId" in state:
            self.show_sent(state)
            return
        self.body.setSizeConstraint(QLayout.SizeConstraint.SetMinAndMaxSize)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.submit = buttons.addButton("Save", QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)

        if template:
            form = QFormLayout()
            self.template_name = QLineEdit(state["name"])
            form.addRow("Template name", self.template_name)
            self.body.addLayout(form)
        if self.has_scope:
            self.add_scope(parent)
        if operation == api.SCAN:
            self.add_time_filter()
            self.body.addWidget(self.checkbox("rescan", "Rescan unchanged files"))
            self.add_group("Generate", SCAN_OPTIONS)
        elif operation in (api.CLEAN, api.CLEAN_GENERATED):
            if operation == api.CLEAN:
                self.body.addWidget(
                    self.checkbox("ignoreZipFileContents", "Ignore ZIP file contents")
                )
                remove = self.checkbox("removeMissing", REMOVE_MISSING)
                remove.setChecked(True)
                self.body.addWidget(remove)
            else:
                self.add_group("Orphaned files", GENERATED_OPTIONS)
                for check in self.checks.values():
                    check.toggled.connect(self.update_submit)
                self.body.addWidget(self.checkbox("dryRun", "Dry run"))
        self.body.addWidget(buttons)
        self.update_submit()
        if self.has_scope:
            self.setEnabled(False)
            query = (
                api.SCAN_SETTINGS
                if operation == api.SCAN and state is None
                else api.LIBRARIES
            )
            self.client.send(url, key, query, {}, self.load_settings)
        else:
            self.restore()

    def show_sent(self, task):
        details = PropertyList("Setting")
        details.set_rows([("Job ID", task["jobId"]), *task_properties(task)])
        self.body.addWidget(details)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        self.body.addWidget(buttons)

    def form_state(self):
        state = self.snapshot()
        if self.has_scope:
            state["scope"] = self.scope.currentIndex()
            state["paths"] = self.selected_paths()
            state["pathText"] = self.path.text()
            state["expanded"] = [
                path for path, item in self.paths.items() if item.isExpanded()
            ]
        return state

    def snapshot(self):
        draft = {
            "title": self.windowTitle(),
            "checks": {
                field: check.isChecked() for field, check in self.checks.items()
            },
        }
        if self.operation == api.CLEAN:
            draft["checks"]["dryRun"] = not draft["checks"].pop("removeMissing")
        if self.template:
            draft["name"] = self.template_name.text()
        if self.has_scope:
            draft["paths"] = self.selected_paths() if self.scope.currentIndex() else []
        if self.operation == api.SCAN:
            draft["time"] = {
                "mode": self.time_mode.currentData(),
                "duration": self.duration.value(),
                "units": self.units.currentIndex(),
                "since": self.since.dateTime().toMSecsSinceEpoch(),
            }
        return draft

    def restore(self):
        if self.state is not None:
            self.restore_fields()
        if self.saved_geometry is not None:
            self.restoreGeometry(self.saved_geometry)

    def restore_fields(self):
        for field, value in form_checks(self.state).items():
            self.checks[field].setChecked(value)
        if self.has_scope:
            self.scope.setCurrentIndex(self.state["scope"])
            self.path.setText(self.state["pathText"])
            for path in self.state["paths"]:
                self.check_path(path)
            for path in self.state["expanded"]:
                if path in self.paths:
                    self.paths[path].setExpanded(True)
        if self.operation == api.SCAN:
            time = self.state["time"]
            self.time_mode.setCurrentIndex(self.time_mode.findData(time["mode"]))
            self.since.setDateTime(QDateTime.fromMSecsSinceEpoch(time["since"]))
            self.duration.setValue(time["duration"])
            self.units.setCurrentIndex(time["units"])

    def checkbox(self, field, text):
        check = QCheckBox(text)
        self.checks[field] = check
        return check

    def add_group(self, title, options):
        group = QGroupBox(title)
        group.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        grid = QGridLayout(group)
        grid.setColumnStretch(2, 1)
        grid.setHorizontalSpacing(24)
        for index, (field, label) in enumerate(options.items()):
            grid.addWidget(self.checkbox(field, label), index // 2, index % 2)
        self.body.addWidget(group)

    def add_time_filter(self):
        row = QHBoxLayout()
        self.time_mode = QComboBox()
        self.time_mode.addItem("Any modification time", 0)
        self.time_mode.addItem("Modified since", 1)
        self.time_mode.addItem("Modified in the last", 2)
        self.since = QDateTimeEdit(QDateTime.currentDateTime())
        self.since.setCalendarPopup(True)
        self.since.setDisplayFormat("yyyy-MM-dd HH:mm:ss")
        self.duration = QSpinBox()
        self.duration.setRange(1, 1000000)
        self.duration.setValue(24)
        self.units = QComboBox()
        self.units.addItems(["Hours", "Minutes", "Days"])
        row.addWidget(self.time_mode, 1)
        for widget in (self.since, self.duration, self.units):
            row.addWidget(widget)
            widget.hide()
        self.time_mode.currentIndexChanged.connect(self.change_time)
        self.body.addLayout(row)

    def change_time(self):
        mode = self.time_mode.currentData()
        self.since.setVisible(mode == 1)
        self.duration.setVisible(mode == 2)
        self.units.setVisible(mode == 2)

    def add_scope(self, window):
        self.dates = window.dates
        self.expiration = self.dates.expires()
        self.scope = QComboBox()
        self.scope.addItems(["All library paths", "Selected paths"])
        self.body.addWidget(self.scope)
        self.picker = QWidget()
        layout = QVBoxLayout(self.picker)
        layout.setContentsMargins(0, 0, 0, 0)
        self.init_tree(checkable=True)
        self.tree.itemChanged.connect(self.update_submit)
        layout.addWidget(self.tree)
        self.favorites = window.settings.value(
            favorite_paths_key(window.instances.currentData()), type=list
        )
        self.select_favorites = QPushButton("Select favorites")
        self.select_favorites.setAutoDefault(False)
        self.select_favorites.setEnabled(bool(self.favorites))
        self.select_favorites.clicked.connect(self.check_favorites)
        modified = QHBoxLayout()
        self.select_modified = QPushButton("Select modified")
        self.deselect_modified = QPushButton("Deselect modified")
        self.select_modified.setAutoDefault(False)
        self.deselect_modified.setAutoDefault(False)
        self.modified_unit = QComboBox()
        self.modified_unit.setAccessibleName("Folder modification age")
        for unit in AGE_UNITS:
            self.modified_unit.addItem(f"{unit.capitalize()}s ago", unit)
        self.modified_scope = QComboBox()
        self.modified_scope.setAccessibleName("Paths to filter by modification age")
        self.modified_scope.addItems(["Visible Paths", "Favourite Paths"])
        self.modified_scope.currentIndexChanged.connect(self.change_modified_scope)
        self.select_modified.clicked.connect(
            lambda: self.check_modified(Qt.CheckState.Checked)
        )
        self.deselect_modified.clicked.connect(
            lambda: self.check_modified(Qt.CheckState.Unchecked)
        )
        modified.addWidget(self.select_favorites)
        modified.addWidget(self.modified_unit, 1)
        modified.addWidget(self.modified_scope, 1)
        modified.addWidget(self.select_modified)
        modified.addWidget(self.deselect_modified)
        layout.addLayout(modified)
        row = QHBoxLayout()
        self.path = QLineEdit()
        self.path.setPlaceholderText("Server path")
        row.addWidget(self.path)
        add = QPushButton("Add path")
        add.setDefault(True)
        add.setEnabled(False)
        self.path.textChanged.connect(lambda text: add.setEnabled(bool(text.strip())))
        add.clicked.connect(self.add_path)
        row.addWidget(add)
        layout.addLayout(row)
        self.body.addWidget(self.picker, 1)
        self.picker.hide()
        self.scope.currentIndexChanged.connect(self.change_scope)

    def load_favorites(self):
        for path in self.favorites:
            if path not in self.paths:
                self.restored_paths.add(path)
                self.add_folder(self.tree, path)

    def check_favorites(self):
        self.load_favorites()
        with QSignalBlocker(self.tree):
            for path in self.favorites:
                self.check_path(path)
        self.update_submit()

    def change_modified_scope(self):
        if self.modified_scope.currentIndex() == 1:
            self.load_favorites()
        self.update_modified_buttons()

    def add_folder(self, parent, path):
        item = super().add_folder(parent, path)
        self.select_modified.setEnabled(False)
        self.deselect_modified.setEnabled(False)
        return item

    def reload_dates(self):
        self.server_stats.clear()
        self.update_modified_buttons()
        super().reload_dates()

    def receive_details(self, context, local):
        super().receive_details(context, local)
        self.update_modified_buttons()

    def update_modified_buttons(self):
        if self.modified_scope.currentIndex() == 0:
            enabled = bool(self.paths) and len(self.server_stats) == len(self.paths)
        else:
            enabled = bool(self.favorites) and all(
                path in self.server_stats for path in self.favorites
            )
        self.select_modified.setEnabled(enabled)
        self.deselect_modified.setEnabled(enabled)

    def check_modified(self, state):
        unit = self.modified_unit.currentData()
        now = datetime.now(UTC)
        favorites_only = self.modified_scope.currentIndex() == 1
        with QSignalBlocker(self.tree):
            for path in self.favorites if favorites_only else self.folder_stats:
                item = self.paths[path]
                if path in self.local_stats:
                    if not self.local_stats[path].matches(unit, now):
                        continue
                elif item.data(1, Qt.ItemDataRole.UserRole) != unit:
                    continue
                if favorites_only:
                    item.setCheckState(0, state)
                    continue
                if item.isHidden():
                    continue
                parent = item.parent()
                while (
                    parent is not None and parent.isExpanded() and not parent.isHidden()
                ):
                    parent = parent.parent()
                if parent is None:
                    item.setCheckState(0, state)
        self.update_submit()

    def change_scope(self, index):
        self.picker.setVisible(index == 1)
        self.set_active(index == 1)
        self.update_submit()
        self.adjustSize()

    def load_settings(self, data):
        config = data["configuration"]
        if self.operation == api.SCAN and self.state is None:
            defaults = config["defaults"]["scan"]
            if defaults is not None:
                for field, check in self.checks.items():
                    check.setChecked(defaults[field] is True)
        for root in config["general"]["stashes"]:
            self.add_folder(self.tree, root["path"])
        if self.state:
            self.expanded_paths = set(self.state["expanded"])
        self.restored_paths = (
            set(self.state["paths"]) - self.paths.keys() if self.state else set()
        )
        self.restore()
        self.setEnabled(True)

    def add_path(self):
        path = self.path.text().strip()
        self.check_path(path)
        self.tree.scrollToItem(self.paths[path])
        self.path.clear()

    def check_path(self, path):
        if path not in self.paths:
            self.add_folder(self.tree, path)
        item = self.paths[path]
        item.setCheckState(0, Qt.CheckState.Checked)

    def selected_paths(self):
        return [
            path
            for path, item in self.paths.items()
            if item.checkState(0) == Qt.CheckState.Checked
        ]

    def update_submit(self):
        if self.operation == api.CLEAN_GENERATED:
            enabled = any(self.checks[field].isChecked() for field in GENERATED_OPTIONS)
        elif self.has_scope:
            enabled = self.scope.currentIndex() == 0 or bool(self.selected_paths())
        else:
            enabled = True
        self.submit.setEnabled(enabled)


def task_options(draft):
    values = draft["checks"].copy()
    if draft.get("paths"):
        values["paths"] = draft["paths"]
    if "time" in draft:
        time = draft["time"]
        if time["mode"] == 1:
            since = QDateTime.fromMSecsSinceEpoch(time["since"])
            values["filter"] = {
                "minModTime": since.toUTC().toString(Qt.DateFormat.ISODate)
            }
        elif time["mode"] == 2:
            minutes = time["duration"] * (60, 1, 1440)[time["units"]]
            values["filter"] = {"minModTime": f"<{minutes}m"}
    return values
