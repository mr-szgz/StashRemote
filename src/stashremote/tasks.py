from PySide6.QtCore import QDateTime, QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDateTimeEdit,
    QDialog,
    QDialogButtonBox,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from . import api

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
    "blobFiles": "Blob files",
    "sprites": "Sprites and VTT files",
    "screenshots": "Preview files",
    "transcodes": "Transcodes",
    "markers": "Marker files",
    "imageThumbnails": "Image thumbnails and clips",
}


class TaskDialog(QDialog):
    def __init__(self, parent, title, operation, url, key):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle(title)
        self.setMinimumWidth(480)
        self.operation = operation
        self.url = url
        self.key = key
        self.client = api.Stash(self)
        self.checks = {}
        self.paths = {}
        self.body = QVBoxLayout(self)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.submit = buttons.addButton("Queue", QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.confirm)

        if operation != api.CLEAN_GENERATED:
            self.add_scope()
        if operation == api.SCAN:
            self.add_time_filter()
            self.body.addWidget(self.checkbox("rescan", "Rescan unchanged files"))
            self.add_group("Generate", SCAN_OPTIONS)
        else:
            if operation == api.CLEAN:
                self.body.addWidget(
                    self.checkbox("ignoreZipFileContents", "Ignore ZIP file contents")
                )
            else:
                self.add_group("Orphaned files", GENERATED_OPTIONS)
                for check in self.checks.values():
                    check.toggled.connect(self.update_submit)
            dry = self.checkbox("dryRun", "Dry run")
            dry.setChecked(True)
            self.body.addWidget(dry)
        self.body.addWidget(buttons)
        self.update_submit()
        if operation != api.CLEAN_GENERATED:
            self.setEnabled(False)
            query = api.SCAN_SETTINGS if operation == api.SCAN else api.LIBRARIES
            self.client.send(url, key, query, {}, self.load_settings)

    def checkbox(self, field, text):
        check = QCheckBox(text)
        self.checks[field] = check
        return check

    def add_group(self, title, options):
        group = QGroupBox(title)
        grid = QGridLayout(group)
        for index, (field, label) in enumerate(options.items()):
            grid.addWidget(self.checkbox(field, label), index // 2, index % 2)
        self.body.addWidget(group)

    def add_time_filter(self):
        row = QHBoxLayout()
        self.time_mode = QComboBox()
        self.time_mode.addItems(
            ["Any modification time", "Modified since", "Modified in the last"]
        )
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

    def change_time(self, mode):
        self.since.setVisible(mode == 1)
        self.duration.setVisible(mode == 2)
        self.units.setVisible(mode == 2)

    def add_scope(self):
        self.scope = QComboBox()
        self.scope.addItems(["All library paths", "Selected paths"])
        self.body.addWidget(self.scope)
        self.picker = QWidget()
        layout = QVBoxLayout(self.picker)
        layout.setContentsMargins(0, 0, 0, 0)
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setMinimumHeight(160)
        self.tree.setUniformRowHeights(True)
        self.tree.itemExpanded.connect(self.expand_path)
        self.tree.itemChanged.connect(self.update_submit)
        layout.addWidget(self.tree)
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
        self.body.addWidget(self.picker)
        self.picker.hide()
        self.scope.currentIndexChanged.connect(self.change_scope)

    def change_scope(self, index):
        self.picker.setVisible(index == 1)
        self.update_submit()
        self.adjustSize()

    def load_settings(self, data):
        config = data["configuration"]
        if self.operation == api.SCAN:
            defaults = config["defaults"]["scan"]
            if defaults is not None:
                for field, check in self.checks.items():
                    check.setChecked(defaults[field] is True)
        for root in config["general"]["stashes"]:
            self.add_folder(self.tree, root["path"])
        self.setEnabled(True)

    def add_folder(self, parent, path):
        item = QTreeWidgetItem(parent, [path])
        item.setToolTip(0, path)
        item.setChildIndicatorPolicy(QTreeWidgetItem.ChildIndicatorPolicy.ShowIndicator)
        with QSignalBlocker(self.tree):
            item.setCheckState(0, Qt.CheckState.Unchecked)
        self.paths[path] = item
        return item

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
                        self.add_folder(item, path)

            self.client.send(
                self.url, self.key, api.DIRECTORY, {"path": item.text(0)}, populate
            )

    def add_path(self):
        path = self.path.text().strip()
        if path not in self.paths:
            self.add_folder(self.tree, path)
        item = self.paths[path]
        item.setCheckState(0, Qt.CheckState.Checked)
        self.tree.scrollToItem(item)
        self.path.clear()

    def selected_paths(self):
        return [
            path
            for path, item in self.paths.items()
            if item.checkState(0) == Qt.CheckState.Checked
        ]

    def update_submit(self):
        if self.operation == api.CLEAN_GENERATED:
            enabled = any(self.checks[field].isChecked() for field in GENERATED_OPTIONS)
        else:
            enabled = self.scope.currentIndex() == 0 or bool(self.selected_paths())
        self.submit.setEnabled(enabled)

    def options(self):
        values = {field: check.isChecked() for field, check in self.checks.items()}
        if self.operation != api.CLEAN_GENERATED and self.scope.currentIndex() == 1:
            values["paths"] = self.selected_paths()
        if self.operation == api.SCAN:
            if self.time_mode.currentIndex() == 1:
                values["filter"] = {
                    "minModTime": self.since.dateTime()
                    .toUTC()
                    .toString(Qt.DateFormat.ISODate)
                }
            elif self.time_mode.currentIndex() == 2:
                minutes = (
                    self.duration.value() * (60, 1, 1440)[self.units.currentIndex()]
                )
                values["filter"] = {"minModTime": f"<{minutes}m"}
        return values

    def confirm(self):
        if self.operation != api.SCAN and not self.checks["dryRun"].isChecked():
            text = (
                "Delete orphaned generated files?"
                if self.operation == api.CLEAN_GENERATED
                else "Remove library entries for missing files?"
            )
            if (
                QMessageBox.question(
                    self,
                    self.windowTitle(),
                    text,
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                )
                != QMessageBox.StandardButton.Yes
            ):
                return
        self.accept()
