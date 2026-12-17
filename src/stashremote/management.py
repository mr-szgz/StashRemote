from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDockWidget,
    QDoubleSpinBox,
    QFormLayout,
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
from .tasks import SCAN_OPTIONS


class SettingsDock(QDockWidget):
    def __init__(self, parent, title, name):
        super().__init__(title, parent)
        self.mutate = parent.mutate
        self.setObjectName(name)
        panel = QWidget()
        self.setWidget(panel)
        layout = QVBoxLayout(panel)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        content = QWidget()
        self.numbers = {}
        self.flags = {}
        self.build_form(content)
        content.layout().setContentsMargins(0, 0, 0, 0)
        scroll.setWidget(content)
        layout.addWidget(scroll)
        buttons = QHBoxLayout()
        buttons.addStretch()
        self.reset = QPushButton("Revert")
        self.reset.clicked.connect(self.revert)
        buttons.addWidget(self.reset)
        self.save = QPushButton("Save")
        self.save.clicked.connect(self.submit)
        buttons.addWidget(self.save)
        layout.addLayout(buttons)
        self.baseline = self.values()
        self.changed()
        for control in self.numbers.values():
            control.valueChanged.connect(self.changed)
        for check in self.flags.values():
            check.toggled.connect(self.changed)

    def load(self, values):
        for key, control in self.numbers.items():
            control.setValue(values[key])
        for key, check in self.flags.items():
            check.setChecked(values is not None and values[key] is True)
        self.baseline = self.values()
        self.changed()

    def revert(self):
        self.load(self.baseline)

    def values(self):
        return {key: control.value() for key, control in self.numbers.items()} | {
            key: check.isChecked() for key, check in self.flags.items()
        }

    def changed(self):
        dirty = self.values() != self.baseline
        self.save.setEnabled(dirty)
        self.reset.setEnabled(dirty)


class GenerationDock(SettingsDock):
    def __init__(self, parent):
        super().__init__(parent, "Scan && Generation", "scanGeneration")

    def build_form(self, content):
        form = QFormLayout(content)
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

    def submit(self):
        changes = {k: v for k, v in self.values().items() if self.baseline[k] != v}
        self.mutate(api.CONFIGURE, {"general": changes})


class ScanDefaultsDock(SettingsDock):
    def __init__(self, parent):
        super().__init__(parent, "Scan Defaults", "scanDefaults")

    def build_form(self, content):
        form = QVBoxLayout(content)
        self.flags["rescan"] = QCheckBox("Rescan unchanged files")
        form.addWidget(self.flags["rescan"])
        for field, label in SCAN_OPTIONS.items():
            self.flags[field] = QCheckBox("Generate " + label[0].lower() + label[1:])
            form.addWidget(self.flags[field])
        form.addStretch()

    def submit(self):
        self.mutate(api.CONFIGURE_SCAN, {"scan": self.values()})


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
