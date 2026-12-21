import os
import sys
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QMenu,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from . import api
from .profiles import MAX_RECENT_PERFORMERS, trim_path_filters, trim_recent_performers
from .tasks import SCAN_OPTIONS

NOTIFICATION_SOUNDS = {"System beep": ""}
if sys.platform == "win32":
    import winsound

    NOTIFICATION_SOUNDS.update(
        {
            "Notification": "Windows Notify.wav",
            "Calendar": "Windows Notify Calendar.wav",
            "Email": "Windows Notify Email.wav",
            "Messaging": "Windows Notify Messaging.wav",
            "System": "Windows Notify System Generic.wav",
            "Chimes": "chimes.wav",
            "Ding": "ding.wav",
        }
    )


class ApplicationSettings(QWidget):
    notifications_changed = Signal()

    def __init__(self, settings):
        super().__init__()
        layout = QVBoxLayout(self)
        group = QGroupBox("System Notifications")
        layout.addWidget(group, 0, Qt.AlignmentFlag.AlignLeft)
        rows = QGridLayout(group)
        self.notifications = {}
        self.sounds = {}
        self.sound_choices = {}
        for event, label in (
            ("started", "Task started"),
            ("completed", "Task completed"),
        ):
            row = len(self.notifications)
            check = QCheckBox(label)
            sound = QCheckBox("Sound")
            sound.setAccessibleName(f"{label} sound")
            choice = QComboBox()
            choice.setAccessibleName(f"{label} sound selection")
            choice.addItems(list(NOTIFICATION_SOUNDS))
            sound_key = f"notifications/{event}SoundName"
            choice.setCurrentText(settings.value(sound_key, "System beep"))
            choice.currentTextChanged.connect(
                lambda name, k=sound_key: settings.setValue(k, name)
            )
            test = QPushButton("Test")
            test.setAccessibleName(f"Test {label.lower()} sound")
            test.clicked.connect(lambda checked, e=event: self.play_sound(e))
            self.notifications[event] = check
            self.sounds[event] = sound
            self.sound_choices[event] = choice
            rows.addWidget(check, row, 0)
            controls = QWidget()
            controls_layout = QHBoxLayout(controls)
            controls_layout.setContentsMargins(0, 0, 0, 0)
            controls_layout.addWidget(sound)
            controls_layout.addWidget(choice)
            controls_layout.addWidget(test)
            rows.addWidget(controls, row, 1)
            for box, name in ((check, event), (sound, event + "Sound")):
                key = f"notifications/{name}"
                box.setChecked(settings.value(key, False, type=bool))
                box.toggled.connect(
                    lambda enabled, k=key: settings.setValue(k, enabled)
                )
            controls.setEnabled(check.isChecked())
            check.toggled.connect(controls.setEnabled)
            for widget in (choice, test):
                widget.setEnabled(sound.isChecked())
                sound.toggled.connect(widget.setEnabled)
            check.toggled.connect(self.notifications_changed)

        quick_tag = QGroupBox("Quick Tag Scenes")
        layout.addWidget(quick_tag, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addStretch()
        form = QFormLayout(quick_tag)
        self.recent_limit = QSpinBox()
        self.recent_limit.setRange(0, MAX_RECENT_PERFORMERS)
        self.recent_limit.setKeyboardTracking(False)
        self.recent_limit.setValue(
            settings.value("recentPerformerLimit", MAX_RECENT_PERFORMERS, type=int)
        )
        form.addRow("Recent performers and path filters limit", self.recent_limit)

        def set_limit(limit):
            settings.setValue("recentPerformerLimit", limit)
            trim_recent_performers(settings, limit)
            trim_path_filters(settings, limit)

        self.recent_limit.valueChanged.connect(set_limit)
        self.clear_recent = QPushButton("Clear Recent Performers")
        self.clear_recent.clicked.connect(lambda: trim_recent_performers(settings, 0))
        form.addRow(self.clear_recent)

    def notifications_enabled(self):
        return any(box.isChecked() for box in self.notifications.values())

    def play_sound(self, event):
        filename = NOTIFICATION_SOUNDS[self.sound_choices[event].currentText()]
        if filename:
            path = Path(os.environ["SystemRoot"]) / "Media" / filename
            winsound.PlaySound(
                str(path),
                winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT,
            )
        else:
            QApplication.beep()


class InstanceSettings(QWidget):
    def __init__(self, save):
        super().__init__()
        layout = QVBoxLayout(self)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        content = QWidget()
        groups = QHBoxLayout(content)
        groups.setContentsMargins(0, 0, 0, 0)
        self.generation = GenerationSettings("Scan && Generation")
        self.scan_defaults = ScanDefaults("Scan Defaults")
        self.sections = (self.generation, self.scan_defaults)
        for section in self.sections:
            groups.addWidget(section, 1, Qt.AlignmentFlag.AlignTop)
            for control in section.numbers.values():
                control.valueChanged.connect(self.changed)
            for check in section.flags.values():
                check.toggled.connect(self.changed)
        scroll.setWidget(content)
        layout.addWidget(scroll)
        buttons = QHBoxLayout()
        buttons.addStretch()
        self.reset = QPushButton("Revert")
        self.reset.clicked.connect(self.revert)
        buttons.addWidget(self.reset)
        self.save = QPushButton("Save")
        self.save.clicked.connect(save)
        buttons.addWidget(self.save)
        layout.addLayout(buttons)
        self.changed()

    def revert(self):
        for section in self.sections:
            section.load(section.baseline)
        self.changed()

    def changed(self):
        self.dirty = any(section.changes() for section in self.sections)
        self.save.setEnabled(self.dirty)
        self.reset.setEnabled(self.dirty)


class SettingsSection(QGroupBox):
    def __init__(self, title):
        super().__init__(title)
        self.numbers = {}
        self.flags = {}
        self.build_form()
        self.baseline = self.values()

    def changes(self):
        return {k: v for k, v in self.values().items() if self.baseline[k] != v}

    def load(self, values):
        for key, control in self.numbers.items():
            control.setValue(values[key])
        for key, check in self.flags.items():
            check.setChecked(values is not None and values[key] is True)
        self.baseline = self.values()

    def values(self):
        return {key: control.value() for key, control in self.numbers.items()} | {
            key: check.isChecked() for key, check in self.flags.items()
        }


class GenerationSettings(SettingsSection):
    def build_form(self):
        form = QFormLayout(self)
        parallel = QSpinBox()
        parallel.setRange(0, 2147483647)
        parallel.setSpecialValueText("Automatic")
        segments = QSpinBox()
        segments.setRange(1, 2147483647)
        duration = QDoubleSpinBox()
        duration.setDecimals(3)
        duration.setRange(0.001, 86400)
        duration.setSuffix(" s")
        self.numbers = {
            "parallelTasks": parallel,
            "previewSegments": segments,
            "previewSegmentDuration": duration,
        }
        form.addRow("Parallel tasks", parallel)
        form.addRow("Preview segments", segments)
        form.addRow("Segment duration", duration)
        for field, label in {
            "previewAudio": "Include preview audio",
            "calculateMD5": "Calculate video MD5 checksums",
            "transcodeHardwareAcceleration": "Use hardware acceleration for transcoding",
            "writeImageThumbnails": "Save image thumbnails to disk",
        }.items():
            self.flags[field] = QCheckBox(label)
            form.addRow(self.flags[field])


class ScanDefaults(SettingsSection):
    def build_form(self):
        form = QVBoxLayout(self)
        self.flags["rescan"] = QCheckBox("Rescan unchanged files")
        form.addWidget(self.flags["rescan"])
        for field, label in SCAN_OPTIONS.items():
            self.flags[field] = QCheckBox("Generate " + label[0].lower() + label[1:])
            form.addWidget(self.flags[field])
        form.addStretch()


class Plugins(QWidget):
    def __init__(self, mutate):
        super().__init__()
        self.mutate = mutate
        layout = QVBoxLayout(self)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Filter plugins")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.filter_rows)
        filters = QHBoxLayout()
        layout.addLayout(filters)
        filters.addWidget(self.search, 1)
        self.enabled_filter = QComboBox()
        self.enabled_filter.setAccessibleName("Filter by Enabled")
        self.enabled_filter.setPlaceholderText("Filter by Enabled")
        self.enabled_filter.setMinimumContentsLength(len("Filter by Enabled"))
        self.enabled_filter.addItem("All")
        self.enabled_filter.addItem("Enabled", True)
        self.enabled_filter.addItem("Disabled", False)
        self.enabled_filter.setCurrentIndex(-1)
        self.enabled_filter.currentIndexChanged.connect(self.filter_rows)
        filters.addWidget(self.enabled_filter)
        self.listing = QTreeWidget()
        self.listing.setRootIsDecorated(False)
        self.listing.setHeaderLabels(["Enabled", "Plugin", "Version", "Description"])
        for column in range(3):
            self.listing.header().setSectionResizeMode(
                column, QHeaderView.ResizeMode.ResizeToContents
            )
        self.listing.setSortingEnabled(True)
        self.listing.sortItems(1, Qt.SortOrder.AscendingOrder)
        self.listing.itemChanged.connect(self.toggle_enabled)
        self.listing.itemSelectionChanged.connect(self.selection)
        layout.addWidget(self.listing)
        row = QHBoxLayout()
        layout.addLayout(row)
        reload_button = QPushButton("Reload plugins")
        reload_button.clicked.connect(lambda: mutate(api.RELOAD_PLUGINS, {}))
        row.addWidget(reload_button)
        row.addStretch()
        self.run = QPushButton("Queue task")
        self.run.setMenu(QMenu(self.run))
        row.addWidget(self.run)
        self.selection()

    def load(self, data):
        previous = self.selected()
        self.listing.clear()
        for plugin in data["plugins"]:
            item = QTreeWidgetItem(
                [
                    "",
                    plugin["name"],
                    plugin["version"],
                    plugin["description"],
                ]
            )
            item.setData(0, Qt.ItemDataRole.UserRole, plugin)
            item.setCheckState(
                0,
                Qt.CheckState.Checked if plugin["enabled"] else Qt.CheckState.Unchecked,
            )
            item.setToolTip(1, plugin["id"])
            if plugin["description"]:
                item.setToolTip(3, plugin["description"])
            self.listing.addTopLevelItem(item)
            if previous and previous["id"] == plugin["id"]:
                self.listing.setCurrentItem(item)
        self.filter_rows()

    def filter_rows(self):
        term = self.search.text().casefold()
        enabled = self.enabled_filter.currentData()
        for i in range(self.listing.topLevelItemCount()):
            item = self.listing.topLevelItem(i)
            matches = term in (item.text(1) + " " + item.toolTip(1)).casefold()
            checked = item.checkState(0) == Qt.CheckState.Checked
            item.setHidden(not matches or (enabled is not None and checked != enabled))
            if item.isHidden():
                item.setSelected(False)
        self.selection()

    def selected(self):
        items = self.listing.selectedItems()
        if items:
            return items[0].data(0, Qt.ItemDataRole.UserRole)

    def selection(self):
        plugin = self.selected()
        menu = self.run.menu()
        menu.clear()
        self.run.setEnabled(bool(plugin and plugin["enabled"] and plugin["tasks"]))
        if self.run.isEnabled():
            for task in plugin["tasks"]:
                args = {"id": plugin["id"], "task": task["name"]}
                menu.addAction(
                    task["name"],
                    lambda checked=False, variables=args: self.mutate(
                        api.RUN_PLUGIN, variables
                    ),
                )

    def toggle_enabled(self, item, column):
        plugin = item.data(0, Qt.ItemDataRole.UserRole)
        enabled = item.checkState(0) == Qt.CheckState.Checked
        if column == 0 and enabled != plugin["enabled"]:
            self.mutate(api.SET_PLUGIN, {"enabled": {plugin["id"]: enabled}})
