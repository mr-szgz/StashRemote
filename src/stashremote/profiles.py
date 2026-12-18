from uuid import uuid4

import keyring
from platformdirs import user_config_path
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QFormLayout, QLineEdit

APP = "StashRemote"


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
    settings.setValue(path + "/url", url)
    settings.setValue("current", uid)


def edit_instance(parent, settings, uid=None):
    dialog = QDialog(parent)
    dialog.setWindowTitle("Edit instance" if uid else "Add instance")
    form = QFormLayout(dialog)
    url = QLineEdit()
    url.setMinimumWidth(330)
    key = QLineEdit()
    key.setEchoMode(QLineEdit.EchoMode.Password)
    if uid:
        url.setText(settings.value(f"instances/{uid}/url"))
        key.setText(credentials(settings, uid))
        url.textChanged.connect(key.clear)
    form.addRow("Server URL", url)
    form.addRow("API key (optional)", key)
    buttons = QDialogButtonBox(
        QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
    )
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    form.addRow(buttons)
    if dialog.exec():
        save_instance(
            settings,
            uid if uid else uuid4().hex,
            url.text().strip().rstrip("/"),
            key.text().strip(),
        )
        return True
