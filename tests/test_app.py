import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread

import pytest
import qt_themes
from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QInputDialog, QMessageBox

from stashremote import api, profiles
from stashremote.app import Window
from stashremote.tasks import GENERATED_OPTIONS, SCAN_OPTIONS, TaskDialog

TIME = "2026-12-17T10:20:00Z"
DEFAULTS = {
    field: field in {"scanGenerateCovers", "scanGeneratePhashes"}
    for field in ["rescan", *SCAN_OPTIONS]
}


def job(uid, status):
    return {
        "id": uid,
        "description": "Scan library",
        "status": status,
        "progress": 0.125,
        "subTasks": ["Index files"],
        "addTime": TIME,
    }


@pytest.fixture
def settings(tmp_path):
    return QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)


@pytest.fixture
def server():
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            query = body["query"]
            requests.append(
                (self.path, self.headers.get("ApiKey"), query, body["variables"])
            )
            if query == api.QUEUE:
                data = {
                    "jobQueue": [job("8", "RUNNING"), job("9", "READY")],
                    "configuration": {"general": {"parallelTasks": 0}},
                }
            elif query in (api.SCAN_SETTINGS, api.LIBRARIES):
                data = {
                    "configuration": {
                        "general": {
                            "stashes": [{"path": "/media"}, {"path": "/other"}]
                        },
                        "defaults": {"scan": DEFAULTS},
                    }
                }
            elif query == api.DIRECTORY:
                data = {"directory": {"directories": ["/media/subfolder"]}}
            elif query == api.CLEAN:
                data = {"metadataClean": "11"}
            elif query == api.CLEAN_GENERATED:
                data = {"metadataCleanGenerated": "12"}
            elif query == api.LOGS:
                data = {
                    "logs": [{"time": TIME, "level": "Info", "message": "Scan started"}]
                }
            elif query == api.CONFIGURE:
                data = {
                    "configureGeneral": {"parallelTasks": body["variables"]["count"]}
                }
            elif query == api.STOP:
                data = {"stopJob": True}
            elif query.startswith("mutation StopSelected"):
                data = dict.fromkeys(body["variables"], True)
            else:
                data = {"metadataScan": "10"}
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"data": data}).encode())

    with HTTPServer(("127.0.0.1", 0), Handler) as http:
        thread = Thread(target=http.serve_forever)
        thread.start()
        yield f"http://127.0.0.1:{http.server_port}", requests
        http.shutdown()
        thread.join()


def test_tasks(qtbot, settings, server, monkeypatch):
    url, requests = server
    profiles.save_instance(settings, "local", url, "")
    window = Window(settings)
    qtbot.addWidget(window)
    qtbot.waitUntil(window.poll.isActive)
    assert requests[0] == ("/graphql", None, api.QUEUE, {})
    assert window.queue.topLevelItem(0).text(3) == "12.5%"
    window.queue.setCurrentItem(window.queue.topLevelItem(1))
    assert window.stop.isEnabled()
    window.refresh()
    qtbot.waitUntil(window.poll.isActive)
    assert window.queue.selectedItems()[0].text(0) == "9"
    monkeypatch.setattr(
        QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes
    )
    window.stop.click()
    qtbot.waitUntil(window.poll.isActive)
    assert requests[-2][2:] == (api.STOP, {"id": "9"})
    window.add_task.menu().actions()[4].trigger()
    qtbot.waitUntil(window.poll.isActive)
    assert requests[-2][2:] == (api.TASKS["Generate previews"], {})
    monkeypatch.setattr(QInputDialog, "getInt", lambda *args: (3, True))
    window.parallel.trigger()
    qtbot.waitUntil(window.poll.isActive)
    assert requests[-2][2:] == (api.CONFIGURE, {"count": 3})
    window.tabs.setCurrentIndex(1)
    qtbot.waitUntil(window.poll.isActive)
    assert window.logs.topLevelItem(0).text(2) == "Scan started"
    window.remove()
    assert not window.poll.isActive()
    assert not window.instances.count()


def test_queue_selection(qtbot, settings, server, monkeypatch):
    url, requests = server
    profiles.save_instance(settings, "local", url, "")
    window = Window(settings)
    qtbot.addWidget(window)
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    window.show()
    qtbot.waitUntil(window.poll.isActive)
    window.poll.stop()
    jobs = [
        job("8", "RUNNING"),
        job("9", "READY") | {"description": "Cleaning..."},
        job("10", "READY"),
        job("11", "FINISHED"),
        job("12", "FAILED"),
        job("13", "CANCELLED"),
        job("14", "STOPPING"),
    ]
    window.show_queue(jobs)
    queue = window.queue

    def selected():
        return {item.text(0) for item in queue.selectedItems()}

    def click(row, modifier=Qt.KeyboardModifier.NoModifier):
        pos = queue.visualItemRect(queue.topLevelItem(row)).center()
        qtbot.mouseClick(queue.viewport(), Qt.MouseButton.LeftButton, modifier, pos=pos)

    assert window.stop.text() == "Cancel selected tasks (0)"
    click(0)
    assert window.stop.text() == "Cancel selected task"
    window.show_queue(jobs)
    click(2, Qt.KeyboardModifier.ShiftModifier)
    assert selected() == {"8", "9", "10"}
    click(1, Qt.KeyboardModifier.ControlModifier)
    assert selected() == {"8", "10"}
    window.show_queue(jobs)
    assert selected() == {"8", "10"}
    window.select_all.click()
    assert len(selected()) == 7
    window.task_type.setCurrentText("Scan library")
    assert queue.topLevelItem(1).isHidden()
    assert "9" not in selected()
    window.select_done.click()
    assert selected() == {"11", "12", "13"}
    assert not window.stop.isEnabled()
    window.select_all.click()
    assert len(selected()) == 6
    assert window.stop.text() == "Cancel selected tasks (2)"
    monkeypatch.setattr(
        QMessageBox, "question", lambda *args: QMessageBox.StandardButton.No
    )
    window.stop.click()
    assert len(requests) == 1
    monkeypatch.setattr(
        QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes
    )
    window.stop.click()
    qtbot.waitUntil(window.poll.isActive)
    assert requests[-2][2:] == api.cancel_jobs(["8", "10"])
    assert requests[-2][3] == {"id0": "8", "id1": "10"}
    assert window.task_type.currentText() == "Scan library"
    assert selected() == {"8"}


def test_instances(qtbot, settings, server, monkeypatch):
    url, requests = server
    vault = {}
    monkeypatch.setattr(
        profiles.keyring,
        "set_password",
        lambda app, token, key: vault.update({token: key}),
    )
    monkeypatch.setattr(
        profiles.keyring, "get_password", lambda app, token: vault[token]
    )
    profiles.save_instance(settings, "a", url, "")
    profiles.save_instance(settings, "b", url + "/second", "sample")
    settings.sync()
    assert "sample" not in Path(settings.fileName()).read_text()
    window = Window(settings)
    qtbot.addWidget(window)
    qtbot.waitUntil(window.poll.isActive)
    assert requests[0][:2] == ("/second/graphql", "sample")
    window.instances.setCurrentIndex(0)
    qtbot.waitUntil(window.poll.isActive)
    assert requests[-1][:2] == ("/graphql", None)
    assert settings.value("current") == "a"


def test_theme(qtbot, settings):
    window = Window(settings)
    qtbot.addWidget(window)
    assert qt_themes.get_theme().primary.name() == "#a08069"
    window.apply_theme("nord")
    reopened = Window(settings)
    qtbot.addWidget(reopened)
    assert qt_themes.get_theme() == qt_themes.get_themes()["nord"]
    reopened.apply_theme("")
    assert qt_themes.get_theme() is None


@pytest.fixture
def task_window(qtbot, settings, server, monkeypatch):
    show_dialog = TaskDialog.open

    def open_hidden(dialog):
        dialog.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        show_dialog(dialog)

    monkeypatch.setattr(TaskDialog, "open", open_hidden)
    url, requests = server
    profiles.save_instance(settings, "local", url, "")
    window = Window(settings)
    qtbot.addWidget(window)
    qtbot.waitUntil(window.poll.isActive)
    window.poll.stop()

    def open_dialog(index):
        window.add_task.menu().actions()[index].trigger()
        dialog = next(d for d in window.findChildren(TaskDialog) if d.isVisible())
        qtbot.waitUntil(dialog.isEnabled)
        return dialog

    return window, requests, open_dialog


def test_scan_options(qtbot, task_window):
    window, requests, open_dialog = task_window
    dialog = open_dialog(0)
    assert requests[-1][2] == api.SCAN_SETTINGS
    assert dialog.options() == DEFAULTS
    dialog.checks["rescan"].click()
    dialog.time_mode.setCurrentIndex(1)
    assert dialog.options()["filter"]["minModTime"].endswith("Z")
    dialog.time_mode.setCurrentIndex(2)
    dialog.duration.setValue(3)
    dialog.units.setCurrentIndex(2)
    dialog.scope.setCurrentIndex(1)
    assert not dialog.submit.isEnabled()
    root = dialog.tree.topLevelItem(0)
    root.setExpanded(True)
    qtbot.waitUntil(lambda: root.childCount() == 1)
    assert requests[-1][2:] == (api.DIRECTORY, {"path": "/media"})
    root.child(0).setCheckState(0, Qt.CheckState.Checked)
    dialog.path.setText("/other/manual")
    qtbot.keyClick(dialog.path, Qt.Key.Key_Return)
    assert dialog.isVisible()
    assert dialog.selected_paths() == ["/media/subfolder", "/other/manual"]
    dialog.submit.click()
    qtbot.waitUntil(window.poll.isActive)
    assert requests[-2][2:] == (
        api.SCAN,
        {
            "input": {
                **DEFAULTS,
                "rescan": True,
                "paths": ["/media/subfolder", "/other/manual"],
                "filter": {"minModTime": "<4320m"},
            }
        },
    )


def test_clean_options(qtbot, task_window, monkeypatch):
    window, requests, open_dialog = task_window
    dialog = open_dialog(1)
    assert dialog.options() == {"dryRun": True, "ignoreZipFileContents": False}
    dialog.scope.setCurrentIndex(1)
    assert not dialog.submit.isEnabled()
    dialog.tree.topLevelItem(1).setCheckState(0, Qt.CheckState.Checked)
    dialog.checks["ignoreZipFileContents"].click()
    dialog.submit.click()
    qtbot.waitUntil(window.poll.isActive)
    assert requests[-2][2:] == (
        api.CLEAN,
        {"input": {"dryRun": True, "ignoreZipFileContents": True, "paths": ["/other"]}},
    )
    for index in (1, 2):
        dialog = open_dialog(index)
        if index == 2:
            assert not dialog.submit.isEnabled()
            for field in GENERATED_OPTIONS:
                dialog.checks[field].click()
        assert dialog.checks["dryRun"].isChecked()
        dialog.checks["dryRun"].click()
        before = len(requests)
        monkeypatch.setattr(
            QMessageBox, "question", lambda *args: QMessageBox.StandardButton.No
        )
        dialog.submit.click()
        assert dialog.isVisible()
        assert len(requests) == before
        monkeypatch.setattr(
            QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes
        )
        dialog.submit.click()
        qtbot.waitUntil(window.poll.isActive)
    assert requests[-2][2:] == (
        api.CLEAN_GENERATED,
        {"input": {**dict.fromkeys(GENERATED_OPTIONS, True), "dryRun": False}},
    )


def test_dismiss_scan(task_window):
    _, requests, open_dialog = task_window
    dialog = open_dialog(0)
    dialog.reject()
    assert [r[2] for r in requests] == [api.QUEUE, api.SCAN_SETTINGS]
