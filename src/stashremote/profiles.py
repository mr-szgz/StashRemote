import json
from uuid import uuid4

import keyring
from platformdirs import user_config_path
from PySide6.QtCore import QSettings, QSignalBlocker
from PySide6.QtWidgets import (
    QAbstractItemDelegate,
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QPushButton,
    QStyledItemDelegate,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

APP = "StashRemote"
MAX_RECENT_PERFORMERS = 100


def recent_performers(settings, uid):
    return json.loads(settings.value(f"instances/{uid}/recentPerformers", "[]"))


def save_recent_performers(settings, uid, performers):
    key = f"instances/{uid}/recentPerformers"
    if performers:
        settings.setValue(key, json.dumps(performers))
    else:
        settings.remove(key)


def trim_recent_performers(settings, limit):
    settings.beginGroup("instances")
    instances = settings.childGroups()
    settings.endGroup()
    for uid in instances:
        save_recent_performers(settings, uid, recent_performers(settings, uid)[:limit])


def trim_path_filters(settings, limit):
    settings.beginGroup("instances")
    instances = settings.childGroups()
    settings.endGroup()
    for uid in instances:
        key = f"instances/{uid}/recentPathFilters"
        if settings.contains(key):
            settings.setValue(key, settings.value(key, type=list)[:limit])


class SessionSettings:
    """Keep this launch's settings and API keys in memory."""

    def __init__(self):
        self.values = {}
        self.prefix = ""

    def beginGroup(self, group):
        self.prefix = group + "/"

    def endGroup(self):
        self.prefix = ""

    def childGroups(self):
        return sorted(
            {
                name.split("/", 1)[0]
                for key in self.values
                if key.startswith(self.prefix)
                and "/" in (name := key[len(self.prefix) :])
            }
        )

    def childKeys(self):
        return [
            key[len(self.prefix) :]
            for key in self.values
            if key.startswith(self.prefix) and "/" not in key[len(self.prefix) :]
        ]

    def contains(self, key):
        return self.prefix + key in self.values

    def value(self, key, default=None, *, type=None):
        if type is list:
            return list(self.values.get(self.prefix + key, ()))
        return self.values.get(self.prefix + key, default)

    def setValue(self, key, value):
        self.values[self.prefix + key] = value

    def remove(self, key):
        path = self.prefix + key
        for name in list(self.values):
            if name == path or name.startswith(path + "/"):
                del self.values[name]

    def sync(self):
        pass


def preferences(no_profile=False):
    if no_profile:
        return SessionSettings()
    return QSettings(
        str(user_config_path(APP, appauthor=False) / "settings.ini"),
        QSettings.Format.IniFormat,
    )


def credentials(settings, uid):
    if isinstance(settings, SessionSettings):
        return settings.value(f"instances/{uid}/apiKey", "")
    token = settings.value(f"instances/{uid}/credential")
    return keyring.get_password(APP, token) if token else ""


def save_instance(settings, uid, url, key):
    path = f"instances/{uid}"
    old = settings.value(path + "/credential")
    if isinstance(settings, SessionSettings):
        settings.setValue(path + "/apiKey", key)
    elif key:
        token = old if old else uuid4().hex
        keyring.set_password(APP, token, key)
        settings.setValue(path + "/credential", token)
    elif old:
        keyring.delete_password(APP, old)
        settings.remove(path + "/credential")
    if settings.value(path + "/url") != url:
        settings.remove(path + "/recentPerformers")
        settings.remove(path + "/recentPathFilters")
        settings.remove(path + "/quickTag")
    settings.setValue(path + "/url", url)
    settings.setValue("current", uid)


class InstanceDelegate(QStyledItemDelegate):
    def createEditor(self, parent, option, index):
        editor = QLineEdit(parent)
        if index.column() == 1:
            editor.setEchoMode(QLineEdit.EchoMode.Password)
        return editor

    def setEditorData(self, editor, index):
        editor.setText(self.parent().key if index.column() else index.data())
        editor.selectAll()

    def setModelData(self, editor, model, index):
        table = self.parent()
        value = editor.text().strip()
        if index.column():
            table.key = value
        elif (url := value.rstrip("/")) != index.data():
            table.key = ""
            model.setData(index, url)


class InstanceTable(QTableWidget):
    def __init__(self, window):
        super().__init__(0, 2)
        self.host = window
        self.setHorizontalHeaderLabels(["Server URL", "API token (optional)"])
        self.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.verticalHeader().hide()
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setItemDelegate(InstanceDelegate(self))

    def closeEditor(self, editor, hint):
        hints = QAbstractItemDelegate.EndEditHint
        row, column = self.currentRow(), self.currentColumn()
        super().closeEditor(editor, hints.NoHint)
        url = self.item(row, 0).text()
        if hint == hints.RevertModelCache or not url:
            self.host.instances_page.reset()
            return
        if (column == 0 and hint == hints.EditNextItem) or (
            column == 1 and hint == hints.EditPreviousItem
        ):
            self.setCurrentCell(row, 1 - column)
            self.editItem(self.currentItem())
            return
        combo = self.host.instances
        new = row == combo.count()
        if new or url != combo.currentText() or self.key != self.host.key:
            uid = uuid4().hex if new else combo.itemData(row)
            save_instance(self.host.settings, uid, url, self.key)
            with QSignalBlocker(combo):
                if new:
                    combo.addItem(url, uid)
                else:
                    combo.setItemText(row, url)
                combo.setCurrentIndex(row)
            self.host.switch()


class Instances(QWidget):
    def __init__(self, window):
        super().__init__()
        self.host = window
        layout = QVBoxLayout(self)
        self.listing = InstanceTable(window)
        self.listing.currentCellChanged.connect(self.select_instance)
        layout.addWidget(self.listing)
        actions = QHBoxLayout()
        layout.addLayout(actions)
        self.add = QPushButton("Add")
        self.add.clicked.connect(self.new_instance)
        self.remove = QPushButton("Remove")
        self.remove.clicked.connect(self.confirm_remove)
        self.confirm = QPushButton("Confirm Removal")
        self.confirm.clicked.connect(window.remove_instance)
        self.cancel = QPushButton("Cancel")
        self.cancel.clicked.connect(self.reset)
        for button in (self.add, self.remove, self.confirm, self.cancel):
            actions.addWidget(button)
        actions.addStretch()
        self.clear_cache = QPushButton("Clear Modification Date Cache")
        self.clear_cache.clicked.connect(window.clear_cache)
        actions.addWidget(self.clear_cache)

    def select_instance(self, row, column, previous, previous_column):
        if row != previous:
            self.host.instances.setCurrentIndex(row)

    def load(self):
        combo = self.host.instances
        table = self.listing
        with QSignalBlocker(table):
            table.setRowCount(combo.count())
            for row in range(combo.count()):
                uid = combo.itemData(row)
                path = f"instances/{uid}"
                has_key = self.host.settings.contains(
                    path + "/credential"
                ) or self.host.settings.value(path + "/apiKey")
                table.setItem(row, 0, QTableWidgetItem(combo.itemText(row)))
                table.setItem(row, 1, QTableWidgetItem("********" if has_key else ""))

    def reset(self):
        combo = self.host.instances
        table = self.listing
        row = combo.currentIndex()
        with QSignalBlocker(table):
            table.setRowCount(combo.count())
            if row >= 0:
                table.key = self.host.key
                table.item(row, 0).setText(combo.currentText())
                table.item(row, 1).setText("********" if table.key else "")
                if table.currentRow() != row:
                    table.setCurrentCell(row, 0)
        self.add.setEnabled(True)
        self.remove.setEnabled(bool(combo.count()))
        self.clear_cache.setEnabled(bool(combo.count()))
        self.remove.show()
        self.confirm.hide()
        self.cancel.hide()

    def new_instance(self):
        table = self.listing
        with QSignalBlocker(table):
            row = table.rowCount()
            table.insertRow(row)
            table.setItem(row, 0, QTableWidgetItem(""))
            table.setItem(row, 1, QTableWidgetItem(""))
            table.key = ""
            table.setCurrentCell(row, 0)
        self.add.setEnabled(False)
        self.remove.setEnabled(False)
        self.clear_cache.setEnabled(False)
        table.setFocus()
        table.editItem(table.currentItem())

    def confirm_remove(self):
        self.remove.hide()
        self.confirm.show()
        self.cancel.show()
