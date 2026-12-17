from uuid import uuid4

import keyring
from platformdirs import user_config_path
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QFormLayout, QLineEdit

APP = "StashRemote"


def preferences():
    return QSettings(
        str(user_config_path(APP, appauthor=False) / "settings.ini"),
        QSettings.Format.IniFormat,
    )


def credentials(settings, uid):
    token = settings.value(f"instances/{uid}/credential")
    return keyring.get_password(APP, token) if token else ""


def save_instance(settings, uid, url, key):
    path = f"instances/{uid}"
    old = settings.value(path + "/credential")
    if key:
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
