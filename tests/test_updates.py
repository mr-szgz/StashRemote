import hashlib
import json
import sys
from io import BytesIO

import pytest
from PySide6.QtWidgets import QComboBox, QDialog, QDialogButtonBox

from stashremote import updates
from stashremote.app import Window


@pytest.fixture
def release(monkeypatch, tmp_path):
    name = (
        "StashRemote-Windows-x64-Setup-0.1.10.exe"
        if sys.platform == "win32"
        else "StashRemote-Setup-0.1.10.pyz"
    )
    payload = b"sample installer"
    assets = [
        {"name": name, "size": len(payload), "browser_download_url": "installer"},
        {"name": name + ".sha256", "browser_download_url": "checksum"},
    ]
    responses = {
        updates.RELEASES: json.dumps(
            [
                {"tag_name": "v1.0.0", "draft": True, "prerelease": False},
                {"tag_name": "v0.2.0-beta", "draft": False, "prerelease": True},
                {
                    "tag_name": "v0.1.10",
                    "draft": False,
                    "prerelease": False,
                    "assets": assets,
                },
            ]
        ).encode(),
        "installer": payload,
        "checksum": f"{hashlib.sha256(payload).hexdigest()}  {name}\r\n".encode(),
    }
    monkeypatch.setattr(updates, "fetch", lambda url: BytesIO(responses[url]))
    monkeypatch.setattr(updates, "user_cache_path", lambda *a, **kw: tmp_path)
    monkeypatch.setattr(updates, "version", lambda name: "0.1.9")
    return responses


def test_update_flow(qtbot, release, monkeypatch, tmp_path):
    from PySide6.QtCore import QSettings

    parent = Window(QSettings(str(tmp_path / "test.ini"), QSettings.Format.IniFormat))
    qtbot.addWidget(parent)
    dialog = updates.UpdateDialog(parent)
    qtbot.waitUntil(dialog.download.isEnabled)
    assert "0.1.10" in dialog.status.text()
    dialog.download.click()
    qtbot.waitUntil(dialog.install.isEnabled)
    assert dialog.installer.read_bytes() == release["installer"]
    events = []
    monkeypatch.setattr(updates, "install_after_exit", events.append)
    monkeypatch.setattr(parent, "close", lambda: events.append("close"))
    dialog.install.click()
    assert events == [dialog.installer, "close"]


def test_check_versions_and_checksum(qtbot, release):
    assert updates.check_release("0.1.10")[1] is None
    assert updates.check_release("0.2.0")[1] is None
    release["installer"] = b"changed"
    dialog = updates.UpdateDialog(None)
    qtbot.addWidget(dialog)
    qtbot.waitUntil(dialog.download.isEnabled)
    dialog.download.click()
    qtbot.waitUntil(dialog.check.isEnabled)
    assert not dialog.install.isEnabled()
    assert "mismatch" in dialog.status.text()
    release[updates.RELEASES] = b"[]"
    dialog.check.click()
    qtbot.waitUntil(dialog.check.isEnabled)
    assert not dialog.download.isEnabled()
    assert not dialog.install.isEnabled()


def test_theme_dialog(qtbot, tmp_path):
    from PySide6.QtCore import QSettings

    window = Window(QSettings(str(tmp_path / "test.ini"), QSettings.Format.IniFormat))
    qtbot.addWidget(window)
    window.show_theme()
    dialog = window.findChild(QDialog)
    choices = dialog.findChild(QComboBox)
    assert choices.currentData() == "stash_brown"
    choices.setCurrentIndex(choices.findData("nord"))
    dialog.findChild(QDialogButtonBox).button(
        QDialogButtonBox.StandardButton.Apply
    ).click()
    assert window.settings.value("theme") == "nord"
    dialog.reject()
