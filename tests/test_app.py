import json
import os
import subprocess
import sys
from datetime import UTC, date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.metadata import version
from pathlib import Path
from threading import Event, Thread
from time import sleep
from unittest.mock import Mock

import pytest
import qt_themes
from PySide6.QtCore import QDate, QEvent, QObject, QPoint, QSettings, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QImage
from PySide6.QtNetwork import QNetworkReply
from PySide6.QtWidgets import (
    QApplication,
    QDialogButtonBox,
    QFileDialog,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSystemTrayIcon,
    QTabBar,
    QTreeWidget,
)

from stashremote import api, date_store, dates, notifications, profiles, windows_files
from stashremote.app import STASH_LOG_LIMIT, AboutDialog, Window, timestamp
from stashremote.dates import ModificationDates
from stashremote.history import TASK_LOG_LIMIT, HistoryStore, log_paths
from stashremote.instance import Instance
from stashremote.paths import PathMappingDialog, folder_path, folder_summary
from stashremote.tasks import (
    GENERATED_OPTIONS,
    SCAN_OPTIONS,
    SmartPathSearch,
    SmartTaskDialog,
    TaskDialog,
    task_options,
)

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
        "startTime": None if status == "READY" else TIME,
        "endTime": None,
        "error": None,
    }


@pytest.fixture
def settings(tmp_path):
    return QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)


def test_no_profile(qtbot, monkeypatch, tmp_path):
    monkeypatch.setattr(profiles, "user_config_path", lambda *a, **kw: tmp_path)
    vault = Mock()
    monkeypatch.setattr(profiles, "keyring", vault)
    saved = profiles.preferences()
    saved.setValue("theme", "modern_dark")
    saved.sync()
    original = (tmp_path / "settings.ini").read_bytes()

    session = profiles.preferences(no_profile=True)
    window = Window(session)
    qtbot.addWidget(window)
    assert session.value("theme") == "stash_brown"
    assert window.instances.count() == 0
    window.history.load("demo", "http://localhost")
    window.show_logs(
        [{"time": TIME, "level": "Info", "message": "Reading /media/a.jpg"}]
    )
    assert len(window.history.rows) == 2
    assert not (tmp_path / "history.sqlite3").exists()
    window.tabs.setCurrentWidget(window.tasks)
    window.close()
    profiles.save_instance(session, "demo", "http://localhost", "secret")
    assert profiles.credentials(session, "demo") == "secret"
    session.beginGroup("instances")
    assert session.childGroups() == ["demo"]
    session.endGroup()
    session.remove("instances/demo")
    assert not session.contains("instances/demo/url")
    assert not vault.mock_calls
    assert not profiles.preferences(no_profile=True).contains("layout/currentTab")
    assert (tmp_path / "settings.ini").read_bytes() == original


@pytest.fixture
def directories():
    return {
        "/media": ["/media/subfolder"],
        "/media/subfolder": ["/media/subfolder/deep"],
        "/other": [],
    }


@pytest.fixture
def server_logs():
    return [{"time": TIME, "level": "Info", "message": "Scan started"}]


@pytest.fixture
def file_delay():
    return 0


@pytest.fixture
def queue_state():
    return [job("8", "RUNNING"), job("9", "READY")], Event()


@pytest.fixture
def performer_data():
    return {}


@pytest.fixture
def server(request, directories, server_logs, file_delay, queue_state, performer_data):
    requests = []
    general = {"parallelTasks": 0}
    scan = DEFAULTS.copy()
    jobs, slow_queue = queue_state
    cast = {"21": {"5"}, "22": set(), "23": {"7"}}
    performer_names = ["Jane Doe Smith", "Alex"]
    created_performers = {}
    if hasattr(request, "param"):
        cast = {str(i): set() for i in range(request.param)}

    class Server(ThreadingHTTPServer):
        request_queue_size = 64

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        wbufsize = -1

        def do_GET(self):
            requests.append((self.path, self.headers.get("ApiKey"), "GET", {}))
            image = b"P6\n1 1\n255\n\xff\x80\x00"
            self.send_response(200)
            self.send_header("Content-Length", str(len(image)))
            self.end_headers()
            self.wfile.write(image)

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            query = body["query"]
            requests.append(
                (self.path, self.headers.get("ApiKey"), query, body["variables"])
            )
            if query == api.QUEUE:
                if slow_queue.is_set():
                    sleep(0.3)
                data = {
                    "jobQueue": jobs,
                }
            elif query in (api.EDIT_PERFORMER, api.UPDATE_PERFORMER):
                tags = [{"id": "31", "name": "Blue"}, {"id": "32", "name": "Red"}]
                if query == api.EDIT_PERFORMER:
                    person = performer_data[body["variables"]["id"]]
                    data = {"findPerformer": person, "findTags": {"tags": tags}}
                else:
                    values = body["variables"]["input"]
                    person = performer_data[values["id"]]
                    person["name"] = values["name"]
                    person["alias_list"] = values["alias_list"]
                    person["tags"] = [t for t in tags if t["id"] in values["tag_ids"]]
                    data = {"performerUpdate": person}
            elif query == api.RECENT_PERFORMERS:
                variables = body["variables"]
                people = []
                for uid in reversed(variables["ids"]):
                    person = {
                        "id": uid,
                        "created_at": "2020-01-02T10:20:00Z",
                        "updated_at": TIME,
                    }
                    if variables["counts"]:
                        person.update(scene_count=int(uid), image_count=0)
                    if uid in performer_data:
                        person.update(performer_data[uid])
                    people.append(person)
                data = {"findPerformers": {"performers": people}}
            elif query == api.PERFORMERS:
                performer = {
                    "id": "7",
                    "name": "Alex",
                    "alias_list": ["A Smith", "Lex"],
                    "disambiguation": "UK",
                    "image_path": "/portrait",
                }
                if body["variables"]["q"] == "":
                    start = (body["variables"]["page"] - 1) * 40
                    order = range(121)
                    if (
                        body["variables"]["sort"] == "name"
                        and body["variables"]["direction"] == "DESC"
                    ):
                        order = order[::-1]
                    matches = [
                        dict(performer, id=str(i), name=f"Person {i}", image_path=None)
                        for i in order[start : start + 40]
                    ]
                    for record in matches:
                        if record["id"] in performer_data:
                            record.update(performer_data[record["id"]])
                    data = {"findPerformers": {"count": 121, "performers": matches}}
                elif body["variables"]["q"] in created_performers:
                    name = body["variables"]["q"]
                    matches = [
                        dict(performer, id=str(i), name=f"{name} {i}", image_path=None)
                        for i in range(40)
                    ]
                    matches.append(dict(created_performers[name], image_path=None))
                    start = (body["variables"]["page"] - 1) * 40
                    data = {
                        "findPerformers": {
                            "count": len(matches),
                            "performers": matches[start : start + 40],
                        }
                    }
                else:
                    data = {"findPerformers": {"count": 1, "performers": [performer]}}
            elif query == api.PERFORMER_IMAGE:
                image = "/portrait" if body["variables"]["id"] == "7" else None
                data = {"findPerformer": {"image_path": image}}
            elif query == api.PERFORMER_NAME:
                name = body["variables"]["name"]
                data = {"findPerformers": {"count": performer_names.count(name)}}
            elif query == api.CREATE_PERFORMER:
                performer = body["variables"]["input"]
                performer_names.append(performer["name"])
                data = {
                    "performerCreate": dict(
                        performer, id="42", disambiguation=None, image_path="/portrait"
                    )
                }
                created_performers[performer["name"]] = data["performerCreate"]
            elif query == api.UNTAGGED_SCENES:
                scenes = [
                    {
                        "id": uid,
                        "created_at": TIME if performers else "2025-12-31T10:20:00Z",
                        "files": [{"path": f"/{uid}.mp4"}],
                        "tags": [{"name": "Outdoor"}, {"name": "HD"}]
                        if performers
                        else [],
                        "performers": [
                            {"id": pid, "name": "Sam", "disambiguation": "UK"}
                            for pid in performers
                        ],
                    }
                    for uid, performers in cast.items()
                    if body["variables"]["performer"] not in performers
                ]
                start = (body["variables"]["page"] - 1) * 250
                data = {
                    "findScenes": {
                        "count": len(scenes),
                        "scenes": scenes[start : start + 250],
                    }
                }
            elif query == api.ADD_PERFORMER:
                ids = body["variables"]["ids"]
                for uid in ids:
                    cast[uid].add(body["variables"]["performer"])
                data = {"bulkSceneUpdate": [{"id": uid} for uid in ids]}
            elif query == api.TASKS["Optimize database"]:
                data = {"optimiseDatabase": "14"}
                jobs.append(
                    job("14", "READY") | {"description": "Optimising database..."}
                )
            elif query in api.TASKS.values():
                data = {"metadataGenerate": "15"}
                jobs[:] = [j for j in jobs if j["id"] != "15"]
                jobs.append(job("15", "READY") | {"description": "Generating..."})
            elif query in (api.SCAN_SETTINGS, api.LIBRARIES):
                data = {
                    "configuration": {
                        "general": {
                            "stashes": [{"path": "/media"}, {"path": "/other"}]
                        },
                        "defaults": {"scan": scan},
                    }
                }
            elif query == api.DIRECTORY:
                data = {
                    "directory": {"directories": directories[body["variables"]["path"]]}
                }
            elif query == api.FILE_DETAILS:
                if file_delay:
                    sleep(file_delay)
                data = {
                    "findFiles": {
                        "files": [
                            {
                                "id": "42",
                                "mod_time": TIME,
                                "size": "12345",
                                "created_at": TIME,
                                "updated_at": TIME,
                            }
                        ]
                    }
                }
            elif query == api.FOLDER_TIMES:
                now = datetime.now(UTC)
                since = datetime.fromisoformat(body["variables"]["since"])
                ages = {
                    "/media": None,
                    "/archive": timedelta(days=50),
                    "/media/subfolder": timedelta(days=3),
                    "/media/subfolder/deep": timedelta(minutes=5),
                    "/other": timedelta(weeks=2),
                }
                data = {
                    "findFolders": {
                        "folders": [
                            {"path": path, "mod_time": (now - age).isoformat()}
                            for path, age in ages.items()
                            if age is not None and now - age > since
                        ]
                    }
                }
            elif query.startswith("query FolderDetails("):
                data = {}
                modified = (
                    datetime.now(UTC) - timedelta(hours=2, minutes=5)
                ).isoformat()
                for i, path in enumerate(body["variables"].values()):
                    folder = {
                        "sub_folders": [{"id": "5"}] if path == "/media" else [],
                    }
                    data[f"modified{i}"] = {
                        "folders": []
                        if path in ("/new", "/media/subfolder/deep")
                        else [{"mod_time": modified}]
                    }
                    data[f"folder{i}"] = {"folders": [] if path == "/new" else [folder]}
                    data[f"files{i}"] = {"count": 3 if path == "/media" else 0}
            elif query == api.CLEAN:
                jid = str(11 + sum(j["description"] == "Cleaning..." for j in jobs))
                data = {"metadataClean": jid}
                jobs.append(job(jid, "READY") | {"description": "Cleaning..."})
            elif query == api.CLEAN_GENERATED:
                data = {"metadataCleanGenerated": "12"}
            elif query == api.LOGS:
                data = {"logs": server_logs}
            elif query == api.SETTINGS:
                data = {
                    "configuration": {
                        "general": {
                            "previewSegments": 12,
                            "previewSegmentDuration": 0.75,
                            "previewAudio": True,
                            "calculateMD5": False,
                            "writeImageThumbnails": True,
                            "transcodeHardwareAcceleration": True,
                            **general,
                        },
                        "defaults": {"scan": scan},
                    }
                }
            elif query == api.CONFIGURE_SCAN:
                scan.update(body["variables"]["scan"])
                data = {"configureDefaults": {"scan": {"rescan": scan["rescan"]}}}
            elif query == api.CONFIGURE:
                general.update(body["variables"]["general"])
                data = {"configureGeneral": {"parallelTasks": general["parallelTasks"]}}
            elif query == api.PLUGINS:
                data = {
                    "plugins": [
                        {
                            "id": "test",
                            "name": "Demo",
                            "version": "1",
                            "description": "Demo plugin",
                            "enabled": True,
                            "tasks": [{"name": "Index"}],
                        },
                        {
                            "id": "a",
                            "name": "Another",
                            "version": None,
                            "description": None,
                            "enabled": False,
                            "tasks": None,
                        },
                    ]
                }
            elif query == api.SET_PLUGIN:
                data = {"setPluginsEnabled": True}
            elif query == api.RUN_PLUGIN:
                data = {"runPluginTask": "13"}
            elif query == api.RELOAD_PLUGINS:
                data = {"reloadPlugins": True}
            elif query == api.STOP:
                data = {"stopJob": True}
                jobs[:] = [j for j in jobs if j["id"] != body["variables"]["id"]]
            elif query.startswith("mutation StopSelected"):
                data = dict.fromkeys(body["variables"], True)
            else:
                data = {"metadataScan": "10"}
            payload = json.dumps({"data": data}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    with Server(("127.0.0.1", 0), Handler) as http:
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
    qtbot.waitUntil(window.instance_settings.isEnabled)
    assert ("/graphql", None, api.QUEUE, {}) in requests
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
    window.tabs.setCurrentWidget(window.tasks)
    window.tasks.buttons["Generate previews"].click()
    window.tasks.queue_button.click()
    qtbot.waitUntil(window.poll.isActive)
    assert requests[-2][2:] == (api.TASKS["Generate previews"], {})
    window.instances_action.trigger()
    window.instances_page.remove.click()
    window.instances_page.confirm.click()
    assert not window.poll.isActive()
    assert not window.instances.count()


def test_second_launch_restores_window(qtbot, settings, monkeypatch, tmp_path):
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", lambda: True)
    instance = Instance("StashRemoteTest", tmp_path)
    assert instance.isListening()
    assert instance.lock.tryLock(0)
    window = Window(settings)
    qtbot.addWidget(window)
    instance.activated.connect(window.restore_from_tray)
    monkeypatch.setattr(window.tray, "show", Mock())
    monkeypatch.setattr(window.tray, "hide", Mock())
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    window.showMaximized()
    window.showMinimized()
    QApplication.sendPostedEvents(window, QEvent.Type.MetaCall)
    assert window.isHidden()

    subprocess.run(
        [
            sys.executable,
            "-c",
            """
import sys
from pathlib import Path
from stashremote import app

app.APP = "StashRemoteTest"
app.user_runtime_path = lambda *a, **kw: Path(sys.argv[1])
raise SystemExit(app.main())
""",
            str(tmp_path),
        ],
        check=True,
        timeout=10,
    )
    qtbot.waitUntil(window.isVisible)
    assert window.isMaximized() and not window.isMinimized()
    window.tray.hide.assert_called_once()


def test_minimize_to_tray(qtbot, settings, monkeypatch):
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", lambda: True)
    quit_app = Mock()
    monkeypatch.setattr(QApplication, "quit", quit_app)
    window = Window(settings)
    qtbot.addWidget(window)
    monkeypatch.setattr(window.tray, "show", Mock())
    monkeypatch.setattr(window.tray, "hide", Mock())
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    window.showMaximized()
    show, quit_action = window.tray.contextMenu().actions()

    def minimize():
        window.showMinimized()
        QApplication.sendPostedEvents(window, QEvent.Type.MetaCall)
        assert window.isHidden()

    minimize()
    window.tray.show.assert_called_once()
    assert not settings.contains("layout/geometry")
    window.tray.activated.emit(QSystemTrayIcon.ActivationReason.Trigger)
    assert window.isVisible() and window.isMaximized()
    assert not window.isMinimized()
    window.tray.hide.assert_called_once()
    window.showNormal()
    minimize()
    show.trigger()
    assert window.isVisible() and not window.isMinimized()
    minimize()
    quit_action.trigger()
    quit_app.assert_called_once()
    assert settings.contains("layout/geometry")
    assert window.tray.hide.call_count == 3


def test_minimize_to_tray_preference(qtbot, settings, monkeypatch):
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", lambda: True)
    window = Window(settings)
    qtbot.addWidget(window)
    assert window.minimize_to_tray_action.isChecked()
    window.minimize_to_tray_action.trigger()
    window.close()

    reopened = Window(QSettings(settings.fileName(), QSettings.Format.IniFormat))
    qtbot.addWidget(reopened)
    assert not reopened.minimize_to_tray_action.isChecked()
    monkeypatch.setattr(reopened.tray, "show", Mock())
    reopened.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    reopened.show()
    reopened.showMinimized()
    QApplication.sendPostedEvents(reopened, QEvent.Type.MetaCall)
    assert reopened.isVisible() and reopened.isMinimized()
    reopened.tray.show.assert_not_called()

    reopened.showNormal()
    reopened.minimize_to_tray_action.trigger()
    reopened.showMinimized()
    QApplication.sendPostedEvents(reopened, QEvent.Type.MetaCall)
    reopened.tray.show.assert_called_once()
    assert reopened.isHidden()


def test_close_before_tray_minimize(qtbot, settings, monkeypatch):
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", lambda: True)
    window = Window(settings)
    qtbot.addWidget(window)
    monkeypatch.setattr(window.tray, "show", Mock())
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    window.show()
    window.showMinimized()
    window.close()
    QApplication.sendPostedEvents(window, QEvent.Type.MetaCall)
    window.tray.show.assert_not_called()
    assert settings.contains("layout/geometry")


def test_about(qtbot, settings):
    window = Window(settings)
    qtbot.addWidget(window)
    help_menu = window.menuBar().actions()[-1].menu()
    assert help_menu.title() == "&Help"
    about = help_menu.actions()[-1]
    assert about.text() == "&About"
    about.trigger()
    dialog = window.findChild(AboutDialog)
    assert dialog.isVisible()
    labels = dialog.findChildren(QLabel)
    assert any(
        f"StashRemote {version('stashremote')}" in label.text() for label in labels
    )
    assert any(
        "https://github.com/mr-szgz/StashRemote" in label.text() for label in labels
    )
    credits = dialog.findChild(QTreeWidget)
    assert credits.topLevelItemCount() == 4
    for index, name in enumerate(("PySide6", "qt-themes", "platformdirs", "keyring")):
        item = credits.topLevelItem(index)
        assert item.text(0) == name
        assert item.text(1) == version(name)
        assert item.text(2) and item.text(3)
        link = credits.itemWidget(item, 4)
        assert link.openExternalLinks() and "https://github.com/" in link.text()
    dialog.findChild(QDialogButtonBox).button(
        QDialogButtonBox.StandardButton.Close
    ).click()
    assert not dialog.isVisible()


def test_application_settings(qtbot, settings, monkeypatch):
    monkeypatch.setattr(QSystemTrayIcon, "show", Mock())
    window = Window(settings)
    qtbot.addWidget(window)
    file_menu = window.menuBar().actions()[0].menu()
    assert file_menu.title() == "&File"
    assert file_menu.actions()[0].text() == "Application Settings"
    file_menu.actions()[0].trigger()
    page = window.app_settings
    assert window.tabs.currentWidget() == page
    for event in ("started", "completed"):
        assert not page.notifications[event].isChecked()
        assert not page.sounds[event].isHidden()
        assert not page.sounds[event].isEnabled()
        assert not page.sound_choices[event].isEnabled()
    page.notifications["completed"].click()
    assert page.sounds["completed"].isEnabled()
    assert not page.sounds["started"].isEnabled()
    assert not page.sound_choices["completed"].isEnabled()
    page.sounds["completed"].click()
    assert page.sound_choices["completed"].isEnabled()
    page.close_button.click()
    assert window.tabs.indexOf(page) == -1
    window.close()
    reopened = Window(QSettings(settings.fileName(), QSettings.Format.IniFormat))
    qtbot.addWidget(reopened)
    reopened.app_settings_action.trigger()
    page = reopened.app_settings
    assert page.notifications["completed"].isChecked()
    assert page.sounds["completed"].isChecked()
    assert not page.notifications["started"].isChecked()
    page.notifications["completed"].click()
    assert not page.sounds["completed"].isEnabled()
    assert not page.sound_choices["completed"].isEnabled()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows system sounds")
def test_notification_sounds(qtbot, settings, monkeypatch):
    import winsound

    play = Mock()
    monkeypatch.setattr(winsound, "PlaySound", play)
    monkeypatch.setattr(QSystemTrayIcon, "show", Mock())
    monkeypatch.setattr(notifications.Notifications, "show", Mock())
    window = Window(settings)
    qtbot.addWidget(window)
    window.app_settings_action.trigger()
    page = window.app_settings
    for event, name in (("started", "Calendar"), ("completed", "Email")):
        choice = page.sound_choices[event]
        test = choice.parentWidget().findChild(QPushButton)
        page.notifications[event].click()
        assert not test.isEnabled()
        page.sounds[event].click()
        choice.setCurrentText(name)
        test.click()
        path = Path(os.environ["SystemRoot"]) / "Media" / f"Windows Notify {name}.wav"
        play.assert_called_once_with(
            str(path),
            winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT,
        )
        play.reset_mock()
    window.close()
    reopened = Window(QSettings(settings.fileName(), QSettings.Format.IniFormat))
    qtbot.addWidget(reopened)
    for event, name in (("started", "Calendar"), ("completed", "Email")):
        assert reopened.app_settings.sound_choices[event].currentText() == name
        reopened.notify_task(event, job("8", "RUNNING"))
        assert Path(play.call_args.args[0]).name == f"Windows Notify {name}.wav"


class QueueReply(QObject):
    finished = Signal()


def mock_queue(monkeypatch, window, jobs):
    def respond(url, key, query, variables, receive):
        assert query == api.QUEUE
        receive({"jobQueue": jobs})
        reply = Mock()
        reply.finished.connect.side_effect = lambda slot: slot()
        return reply

    monkeypatch.setattr(window.client, "send", respond)


def test_task_notifications(qtbot, settings, server, monkeypatch):
    profiles.save_instance(settings, "local", server[0], "")
    window = Window(settings)
    qtbot.addWidget(window)
    qtbot.waitUntil(window.poll.isActive)
    qtbot.waitUntil(window.instance_settings.isEnabled)
    message = Mock()
    beep = Mock()
    monkeypatch.setattr(window.tray, "show", Mock())
    monkeypatch.setattr(window.notifications, "show", message)
    monkeypatch.setattr(QApplication, "beep", beep)
    window.app_settings_action.trigger()
    page = window.app_settings
    page.notifications["started"].click()
    page.notifications["completed"].click()
    page.sounds["completed"].click()
    qtbot.waitUntil(window.poll.isActive)
    message.assert_not_called()
    jobs = [job("8", "RUNNING"), job("9", "RUNNING")]

    mock_queue(monkeypatch, window, jobs)
    window.tabs.setCurrentWidget(window.tasks)
    message.assert_called_once_with(
        ("local", server[0], "9", TIME), "Scan library started", server[0]
    )
    beep.assert_not_called()
    window.poll.timeout.emit()
    assert message.call_count == 1
    jobs[1]["status"] = "FINISHED"
    window.poll.timeout.emit()
    message.assert_called_with(
        ("local", server[0], "9", TIME), "Scan library completed", server[0]
    )
    beep.assert_called_once()
    window.poll.timeout.emit()
    assert message.call_count == 2
    jobs.append(job("11", "FINISHED"))
    window.poll.timeout.emit()
    assert message.call_count == 4
    assert beep.call_count == 2
    window.app_settings_action.trigger()
    page.notifications["completed"].click()
    page.sounds["started"].click()
    jobs.append(job("10", "RUNNING"))
    jobs[0]["status"] = "FINISHED"
    window.poll.timeout.emit()
    assert message.call_count == 5
    message.assert_called_with(
        ("local", server[0], "10", TIME), "Scan library started", server[0]
    )
    assert beep.call_count == 3
    page.notifications["started"].click()
    assert window.poll.isActive()


def test_tools_tabs(qtbot, settings, server):
    url, _ = server
    profiles.save_instance(settings, "local", url, "")
    window = Window(settings)
    qtbot.addWidget(window)
    qtbot.waitUntil(window.poll.isActive)
    tabs = window.tabs
    actions = {action.text(): action for action in window.tools.actions()}
    for title, page in (
        ("Plugins", window.plugins),
        ("Paths", window.paths),
        ("Performers", window.performers),
    ):
        action = actions[title]
        action.trigger()
        qtbot.waitUntil(page.isEnabled)
        if page == window.paths:
            qtbot.waitUntil(lambda: "/media" in window.paths.folder_stats)
        tabs.tabBar().moveTab(tabs.indexOf(page), 0)
        tabs.setCurrentWidget(window.tasks)
        action.trigger()
        qtbot.waitUntil(page.isEnabled)
        assert tabs.currentWidget() == page
        assert tabs.tabText(0) == title
        assert tabs.count() == 3
        page.close_button.click()
        assert tabs.indexOf(page) == -1
        action.trigger()
        qtbot.waitUntil(page.isEnabled)
        assert tabs.currentWidget() == page
        page.close_button.click()
        assert tabs.count() == 2
    tabs.setCurrentWidget(window.queue_page)
    qtbot.waitUntil(window.poll.isActive)


def test_layout_persists_on_close(qtbot, settings, server):
    url, _ = server
    profiles.save_instance(settings, "local", url, "")
    window = Window(settings)
    qtbot.addWidget(window)
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    window.show()
    qtbot.waitUntil(window.poll.isActive)
    window.resize(1150, 800)
    window.settings_button.click()
    window.activity_tabs.tabBar().moveTab(2, 0)
    window.activity_tabs.tabBar().moveTab(2, 1)
    window.activity.close()
    window.tabs.tabBar().moveTab(1, 0)
    window.plugins_action.trigger()
    qtbot.waitUntil(lambda: window.plugins.listing.topLevelItemCount() == 2)
    window.plugins.listing.sortItems(2, Qt.SortOrder.DescendingOrder)
    header = window.queue.header()
    window.task_output.logs.header().moveSection(0, 1)
    window.history.table.header().moveSection(0, 3)
    window.history.table.setColumnWidth(2, 412)
    window.stash_output.logs.setColumnWidth(4, 275)
    header.moveSection(0, 2)
    header.resizeSection(4, 308)
    window.queue.sortItems(3, Qt.SortOrder.DescendingOrder)
    image = QImage(100, 100, QImage.Format.Format_RGB32)
    image.fill(Qt.GlobalColor.white)
    window.details.show_preview(window.details.serial, image)
    splitter = window.details.widget()
    qtbot.waitUntil(splitter.handle(1).isVisible)
    splitter.setSizes([500, 200])
    preview_sizes = splitter.sizes()
    window.details.media.hide()
    size = window.size()
    window.close()

    reopened = Window(QSettings(settings.fileName(), QSettings.Format.IniFormat))
    qtbot.addWidget(reopened)
    reopened.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    reopened.show()
    assert reopened.size() == size
    assert reopened.tabs.indexOf(reopened.instance_settings) == -1
    assert reopened.activity.isHidden()
    assert [reopened.activity_tabs.widget(i) for i in range(4)] == [
        reopened.history,
        reopened.task_output,
        reopened.stash_output,
        reopened.error_output,
    ]
    assert reopened.tabs.widget(0) == reopened.tasks
    assert reopened.tabs.currentWidget() == reopened.queue_page
    assert reopened.tabs.count() == 2
    qtbot.waitUntil(reopened.poll.isActive)
    reopened.plugins_action.trigger()
    assert reopened.tabs.currentWidget() == reopened.plugins
    qtbot.waitUntil(lambda: reopened.plugins.listing.topLevelItemCount() == 2)
    assert reopened.plugins.listing.sortColumn() == 2
    header = reopened.queue.header()
    assert header.visualIndex(0) == 2
    assert reopened.task_output.logs.header().visualIndex(0) == 1
    assert reopened.stash_output.logs.header().visualIndex(0) == 0
    assert reopened.history.table.header().visualIndex(0) == 3
    assert reopened.history.table.columnWidth(2) == 412
    assert reopened.stash_output.logs.columnWidth(4) == 275
    for view in (
        reopened.stash_output.logs,
        reopened.task_output.logs,
        reopened.history.table,
    ):
        columns = view.header()
        assert columns.sectionsMovable() and columns.isFirstSectionMovable()
        assert not columns.stretchLastSection()
        for index in range(columns.count()):
            assert (
                columns.sectionResizeMode(index) == QHeaderView.ResizeMode.Interactive
            )
    assert header.sectionSize(4) == 308
    assert header.sortIndicatorSection() == 3
    assert header.sortIndicatorOrder() == Qt.SortOrder.DescendingOrder
    reopened.details.show_preview(reopened.details.serial, image)
    qtbot.waitUntil(reopened.details.widget().handle(1).isVisible)
    assert reopened.details.widget().sizes() == preview_sizes


def test_queue_columns(qtbot, settings, server):
    url, _ = server
    profiles.save_instance(settings, "local", url, "")
    window = Window(settings)
    qtbot.addWidget(window)
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    window.show()
    qtbot.waitUntil(window.log_poll.isActive)
    qtbot.waitUntil(window.poll.isActive)
    qtbot.waitUntil(window.instance_settings.isEnabled)
    window.poll.stop()
    jobs = [job("10", "READY"), job("9", "RUNNING") | {"progress": 0.9}]
    window.show_queue(jobs)
    header = window.queue.header()
    viewport = header.viewport()
    button = Qt.MouseButton.LeftButton

    def ids():
        return [item.text(0) for item in window.rows()]

    def center(column):
        x = header.sectionViewportPosition(column) + header.sectionSize(column) // 2
        return QPoint(x, viewport.height() // 2)

    def drag(start, end):
        qtbot.mousePress(viewport, button, pos=start)
        qtbot.mouseMove(viewport, start + QPoint(20, 0))
        qtbot.mouseMove(viewport, end)
        qtbot.mouseRelease(viewport, button, pos=end)

    assert ids() == ["9", "10"]
    width = header.sectionSize(0)
    edge = QPoint(width - 1, viewport.height() // 2)
    drag(edge, edge + QPoint(30, 0))
    assert header.sectionSize(0) == width + 30
    drag(center(0), center(1) + QPoint(30, 0))
    assert header.visualIndex(0) == 1
    qtbot.mouseClick(viewport, button, pos=center(3))
    assert ids() == ["10", "9"]
    qtbot.mouseClick(viewport, button, pos=center(3))
    assert ids() == ["9", "10"]
    window.queue.topLevelItem(0).setSelected(True)
    jobs[1]["progress"] = 0.05
    window.show_queue(jobs)
    assert ids() == ["10", "9"]
    assert window.queue.selectedItems()[0].text(0) == "9"
    assert header.visualIndex(0) == 1
    assert header.sectionSize(0) == width + 30


def test_task_details(qtbot, settings, server):
    url, _ = server
    profiles.save_instance(settings, "local", url, "")
    window = Window(settings)
    qtbot.addWidget(window)
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    window.show()
    qtbot.waitUntil(window.poll.isActive)
    window.poll.stop()
    dock = window.details
    assert window.dockWidgetArea(dock) == Qt.DockWidgetArea.RightDockWidgetArea
    assert window.queue.headerItem().text(6) == "Duration"
    jobs = [job("1", "READY"), job("2", "RUNNING")]
    window.show_queue(jobs)
    ready, running = window.rows()
    assert ready.text(6) == ""
    duration = running.text(6)
    assert duration
    qtbot.mouseClick(
        window.queue.viewport(),
        Qt.MouseButton.LeftButton,
        pos=window.queue.visualItemRect(running).center(),
    )
    assert [dock.properties.topLevelItem(i).text(1) for i in (1, 2, 3)] == [
        "Scan library",
        "Running",
        "12.5%",
    ]
    qtbot.waitUntil(lambda: running.text(6) != duration)
    jobs[1].update(status="FAILED", endTime="2026-12-18T11:22:03Z", error="Scan failed")
    window.show_queue(jobs)
    assert running.text(6) == "25:02:03"
    assert not window.duration_timer.isActive()
    assert dock.properties.topLevelItem(2).text(1) == "Failed"
    properties = dock.properties
    assert [
        properties.topLevelItem(i).text(0)
        for i in range(properties.topLevelItemCount())
    ] == [
        "ID",
        "Task",
        "Status",
        "Progress",
        "Added",
        "Started",
        "Ended",
        "Recent Logs",
        "Error",
    ]
    assert properties.topLevelItem(8).text(1) == "Scan failed"
    jobs[1]["subTasks"] = ["Index files", "Generate covers, previews"]
    window.show_queue(jobs)
    assert running.text(5) == "Index files (+1)"
    group = properties.topLevelItem(7)
    assert group.text(1) == "2"
    assert not group.isExpanded()
    assert group.child(0).toolTip(1) == "Generate covers, previews"
    assert group.child(1).text(1) == "Index files"
    assert properties.topLevelItem(8).text(0) == "Error"
    group.setExpanded(True)
    jobs[1]["subTasks"] = [f"Log {i}" for i in range(2000)]
    window.show_queue(jobs)
    assert group.isExpanded()
    assert group.childCount() == 10
    assert [group.child(i).text(1) for i in range(10)] == [
        f"Log {i}" for i in range(1999, 1989, -1)
    ]
    window.queue.setCurrentItem(ready)
    assert not properties.topLevelItem(5).isExpanded()
    window.queue.setCurrentItem(running)
    assert not properties.topLevelItem(7).isExpanded()
    jobs[1]["subTasks"] = None
    window.show_queue(jobs)
    assert running.text(5) == running.toolTip(5) == ""
    assert properties.topLevelItemCount() == 8
    assert properties.topLevelItem(7).text(0) == "Error"
    assert properties.topLevelItem(7).childCount() == 0
    window.show_queue([])
    assert properties.topLevelItemCount() == 0


def test_performer_pages(qtbot, settings, server):
    url, requests = server
    profiles.save_instance(settings, "local", url, "")
    window = Window(settings)
    qtbot.addWidget(window)
    page = window.performers
    page.grid.setFixedSize(540, 440)
    window.show()
    window.performers_action.trigger()

    def searches():
        return [args for _, _, query, args in requests if query == api.PERFORMERS]

    qtbot.waitUntil(lambda: page.grid.count() == 40)
    bar = page.grid.verticalScrollBar()
    page.grid.scrollToBottom()
    assert bar.value() == bar.maximum() > 0
    assert page.more.isVisible() and page.more.isEnabled()
    page.more.click()
    assert not page.more.isEnabled()
    qtbot.waitUntil(lambda: page.grid.count() == 80)
    page.grid.scrollToBottom()
    qtbot.waitUntil(lambda: page.grid.count() == 120)
    page.grid.scrollToBottom()
    qtbot.waitUntil(lambda: page.grid.count() == 121)
    assert page.more.isHidden()
    assert searches() == [
        {"q": "", "sort": "updated_at", "direction": "DESC", "page": i}
        for i in range(1, 5)
    ]
    page.sort.setCurrentText("Name")
    page.direction.setCurrentText("Ascending")
    qtbot.waitUntil(lambda: page.grid.count() == 40)
    qtbot.waitUntil(lambda: not window.client.network.findChildren(QNetworkReply))
    page.grid.scrollToBottom()
    assert page.more.isEnabled()
    assert page.grid.item(0).data(Qt.ItemDataRole.UserRole)["id"] == "0"
    assert {"q": "", "sort": "name", "direction": "ASC", "page": 1} in searches()


def test_new_performer(qtbot, task_window):
    window, requests, _ = task_window
    window.performers_action.trigger()
    page = window.performers
    qtbot.waitUntil(lambda: page.grid.count() == 40)
    row = page.layout().itemAt(0).layout()
    assert row.itemAt(0).widget() == page.search
    assert row.itemAt(1).widget() == page.new
    assert not page.new.isEnabled()
    page.search.setText("Jane Doe")
    page.new.click()
    assert not page.new.isEnabled()
    page.new.click()
    qtbot.waitUntil(lambda: bool(page.grid.selectedItems()))
    assert window.tabs.currentWidget() == page
    assert page.grid.count() == 41
    assert page.grid.currentItem().data(Qt.ItemDataRole.UserRole)["id"] == "42"
    assert page.grid.currentItem().text() == page.search.text() == "Jane Doe"
    assert page.more.isHidden()
    page.new.click()
    qtbot.waitUntil(lambda: page.status.text() == "Performer already exists")
    assert page.grid.currentRow() == 40
    assert page.new.isEnabled()
    assert [
        args for _, _, query, args in requests if query == api.CREATE_PERFORMER
    ] == [{"input": {"name": "Jane Doe", "alias_list": ["Jane_Doe", "JaneDoe"]}}]
    page.search.clear()
    assert not page.new.isEnabled()
    assert page.status.text() == "41 of 41 performers"


def test_recent_performers_follow_server(settings):
    profiles.save_instance(settings, "local", "http://first", "")
    profiles.save_recent_performers(settings, "local", [{"id": "7"}])
    profiles.save_instance(settings, "local", "http://first", "")
    assert profiles.recent_performers(settings, "local") == [{"id": "7"}]
    profiles.save_instance(settings, "local", "http://second", "")
    assert profiles.recent_performers(settings, "local") == []


def test_history_quick_tag(qtbot, settings, server, monkeypatch):
    profiles.save_instance(settings, "local", server[0], "")
    sam = {"id": "8", "name": "Sam", "alias_list": [], "disambiguation": None}
    alex = {
        "id": "7",
        "name": "Alex",
        "alias_list": ["A Smith"],
        "disambiguation": "UK",
    }
    profiles.save_recent_performers(settings, "local", [sam, alex])
    window = Window(settings)
    qtbot.addWidget(window)
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    window.show()
    qtbot.waitUntil(window.log_poll.isActive)
    history = window.history
    window.activity_tabs.setCurrentWidget(history)
    monkeypatch.setattr(history.menu, "popup", Mock())
    menu = history.quick_tag_menu

    def right_click(path):
        history.observe(TIME, f"Scanning folder {path}")
        item = history.rows[folder_path(path)]
        history.table.scrollToItem(item)
        history.context_menu(history.table.visualItemRect(item).center())

    right_click("/media/Sam")
    assert [a.text() for a in menu.actions()] == ["Sam"]
    right_click("/media/Other")
    assert not menu.menuAction().isVisible()
    assert not history.open_performer_menu.menuAction().isVisible()
    history.performer_filter.setCurrentIndex(1)
    right_click("/media/SAM and a smith")
    assert menu.menuAction().isVisible()
    assert menu.title() == "Quick Tag"
    assert [a.data() for a in history.open_performer_menu.actions()] == [sam, alex]
    assert [a.text() for a in menu.actions()] == ["Sam", "Alex (UK)"]
    menu.actions()[1].trigger()
    tag = window.tabs.currentWidget()
    assert window.tabs.currentWidget() == tag
    assert tag.performer == alex
    assert tag.search.text() == '"Alex" OR "A Smith"'
    qtbot.waitUntil(tag.select_all.isEnabled)


def test_independent_quick_tag_tabs(qtbot, task_window, monkeypatch):
    window, _, _ = task_window
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    window.show()
    tabs = window.tabs
    window.quick_tag_action.trigger()
    first = tabs.currentWidget()
    first.select_performer(
        {"id": "8", "name": "Sam", "alias_list": [], "disambiguation": None}
    )
    first.search.setText("first search")
    first.search.returnPressed.emit()
    qtbot.waitUntil(first.select_all.isEnabled)
    first.scenes.setCurrentItem(first.scenes.topLevelItem(0))
    selected = first.scenes.currentItem()

    window.performers_action.trigger()
    page = window.performers
    page.search.setText("Alex")
    page.search.returnPressed.emit()
    qtbot.waitUntil(lambda: page.grid.count() == 1)
    monkeypatch.setattr(page.menu, "popup", Mock())
    page.context_menu(page.grid.visualItemRect(page.grid.item(0)).center())
    page.menu.actions()[0].trigger()
    middle = tabs.currentWidget()
    qtbot.waitUntil(middle.select_all.isEnabled)
    middle.scenes.setCurrentItem(middle.scenes.topLevelItem(0))
    middle.select_all.click()

    history = window.history
    window.activity_tabs.setCurrentWidget(history)
    history.observe(TIME, "Scanning folder /media/Alex")
    item = history.rows[folder_path("/media/Alex")]
    history.table.scrollToItem(item)
    monkeypatch.setattr(history.menu, "popup", Mock())
    history.context_menu(history.table.visualItemRect(item).center())
    history.quick_tag_menu.actions()[0].trigger()
    last = tabs.currentWidget()
    assert window.quick_tags == [first, middle, last]
    qtbot.waitUntil(last.select_all.isEnabled)
    assert last.performer["id"] == middle.performer["id"] == "7"
    assert not last.scenes.selectedItems()
    last.scenes.setCurrentItem(last.scenes.topLevelItem(1))
    last_selected = last.scenes.currentItem()
    for tab in (first, middle, last):
        tabs.setCurrentWidget(tab)
        assert window.details.properties.topLevelItem(0).text(0) == "Scene ID"
    assert len(middle.scenes.selectedItems()) == 2
    middle.close_button.click()
    assert tabs.currentWidget() == last
    assert window.quick_tags == [first, last]
    assert last.scenes.selectedItems() == [last_selected]
    assert last.search.text() == '"Alex" OR "A Smith" OR "Lex"'
    tabs.setCurrentWidget(first)
    assert first.picker.text() == "Sam"
    assert first.search.text() == "first search"
    assert first.scenes.selectedItems() == [selected]
    assert first.scenes.topLevelItemCount() == 3
    window.quick_tag_action.trigger()
    fresh = tabs.currentWidget()
    assert fresh not in (first, last)
    assert not fresh.picker.text() and not fresh.search.isEnabled()
    assert not fresh.scenes.topLevelItemCount()
    qtbot.waitUntil(lambda: not window.client.network.findChildren(QNetworkReply))
    window.instances.setCurrentIndex(-1)
    assert not window.quick_tags


def test_quick_tag_path_filter(qtbot, task_window, monkeypatch, settings):
    window, _, _ = task_window
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    window.show()
    pending = []
    send = window.client.send

    def capture(*args):
        if args[2] == api.RECENT_PERFORMERS:
            return send(*args)
        pending.append(args)

    monkeypatch.setattr(window.client, "send", capture)
    sam = {
        "id": "8",
        "name": "Sam",
        "alias_list": [],
        "disambiguation": None,
        "image_path": None,
    }
    window.open_quick_tag(sam)
    tag = window.tabs.currentWidget()
    field = tag.path_filter
    query = tag.search.text()

    def deliver(uid, paths):
        scene = {
            "id": uid,
            "created_at": TIME,
            "files": [{"path": p} for p in paths],
            "tags": [],
            "performers": [],
        }
        pending.pop()[-1]({"findScenes": {"count": 2, "scenes": [scene]}})

    deliver("1", ["/media/no.mp4"])
    field.setText("/archive/2025")
    assert tag.scenes.topLevelItem(0).isHidden()
    deliver("2", ["/media/main.mp4", "/Archive/2025/second.mp4"])
    tag.select_all.click()
    assert len(tag.scenes.selectedItems()) == 1
    assert tag.status.text() == "1 of 1 scenes selected"
    field.clear()
    tag.select_all.click()
    assert len(tag.scenes.selectedItems()) == 2
    qtbot.keyClicks(field, "/Archive/2025")
    assert not settings.value(tag.filter_key, type=list)
    field.editingFinished.emit()
    qtbot.waitUntil(
        lambda: settings.value(tag.filter_key, type=list) == ["/Archive/2025"]
    )
    assert not pending and tag.search.text() == query
    tag.add.click()
    assert pending.pop()[3]["ids"] == ("2",)


def test_path_filter_recents(qtbot, task_window, settings):
    window, _, _ = task_window
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    window.show()
    window.open_quick_tag(
        {
            "id": "8",
            "name": "Sam",
            "alias_list": [],
            "disambiguation": None,
            "image_path": None,
        }
    )
    first = window.tabs.currentWidget()
    qtbot.waitUntil(first.select_all.isEnabled)
    window.app_settings.recent_limit.setValue(2)
    for text in ("old", "/21", "/22"):
        first.path_filter.setText(text)
        first.path_filter.editingFinished.emit()
        qtbot.waitUntil(
            lambda text=text: settings.value(first.filter_key, type=list)[:1] == [text]
        )
    window.open_quick_tag(first.performer)
    second = window.tabs.currentWidget()
    qtbot.waitUntil(second.select_all.isEnabled)
    field = second.path_filter
    qtbot.mouseClick(field, Qt.MouseButton.LeftButton)
    popup = second.suggestions.popup()
    qtbot.waitUntil(popup.isVisible)
    assert second.fragments.stringList() == ["/22", "/21"]
    qtbot.keyClicks(field, "21")
    assert popup.model().rowCount() == 1
    popup.setCurrentIndex(popup.model().index(0, 0))
    qtbot.keyClick(popup, Qt.Key.Key_Return)
    assert field.text() == "/21"
    assert first.path_filter.text() == "/22"
    assert second.visible_count == 1
    settings.sync()
    reopened = QSettings(settings.fileName(), QSettings.Format.IniFormat)
    assert reopened.value(first.filter_key, type=list) == ["/21", "/22"]
    window.app_settings.clear_recent.click()
    assert settings.value(first.filter_key, type=list) == ["/21", "/22"]


def test_quick_tag_pending_search_on_close(qtbot, task_window, monkeypatch):
    window, _, _ = task_window
    performer = {
        "id": "8",
        "name": "Sam",
        "alias_list": [],
        "disambiguation": None,
        "image_path": None,
    }
    pending = []
    send = window.client.send

    def capture(url, key, query, variables, receive):
        if query == api.UNTAGGED_SCENES:
            pending.append(receive)
        else:
            return send(url, key, query, variables, receive)

    monkeypatch.setattr(window.client, "send", capture)
    window.open_quick_tag(performer)
    first = window.tabs.currentWidget()
    window.open_quick_tag(performer)
    second = window.tabs.currentWidget()
    assert first is not second
    assert not first.progress.isHidden() and not second.progress.isHidden()
    destroyed = Event()
    first.destroyed.connect(destroyed.set)
    first.close_button.click()
    qtbot.waitUntil(destroyed.is_set)
    empty = {"findScenes": {"count": 0, "scenes": []}}
    pending[0](empty)
    assert not second.progress.isHidden()
    assert second.status.text() == "Searching…"
    pending[1](empty)
    assert second.progress.isHidden()
    assert second.status.text() == "No matching scenes"


def test_search_in_performers(qtbot, task_window):
    window, requests, _ = task_window
    page = window.performers
    for name in ("Jane Doe", "Sam"):
        window.open_quick_tag()
        tag = window.tabs.currentWidget()
        tag.picker.setText(name)
        tag.search.setText('"different" OR "terms"')
        tag.search_performers.click()
        assert window.tabs.currentWidget() == page
        assert page.search.text() == name
        qtbot.waitUntil(lambda: page.grid.count() == 1)
    assert [args["q"] for _, _, query, args in requests if query == api.PERFORMERS] == [
        "Jane Doe",
        "Sam",
    ]
    assert not any(r[2] == api.CREATE_PERFORMER for r in requests)


def test_recent_performers(qtbot, settings, server, monkeypatch):
    url, _ = server
    profiles.save_instance(settings, "local", url, "")
    window = Window(settings)
    qtbot.addWidget(window)
    window.show()
    prefs = window.app_settings
    assert prefs.recent_limit.value() == prefs.recent_limit.maximum() == 100
    alex = {"id": "7", "name": "Alex", "alias_list": ["Smith"], "disambiguation": "UK"}
    sam = {"id": "8", "name": "Sam", "alias_list": [], "disambiguation": None}
    for performer in (sam, alex, sam):
        window.open_quick_tag(performer)
        tag = window.tabs.currentWidget()
        qtbot.waitUntil(tag.select_all.isEnabled)
    qtbot.mouseClick(tag.picker, Qt.MouseButton.LeftButton)
    popup = tag.completer.popup()
    qtbot.waitUntil(popup.isVisible)
    assert tag.names.stringList() == ["Sam", "Alex (UK)"]
    clipboard, browser = Mock(), Mock()
    monkeypatch.setattr(QApplication, "clipboard", lambda: clipboard)
    monkeypatch.setattr(QDesktopServices, "openUrl", browser)
    pos = popup.visualRect(popup.model().index(1, 0)).center()
    qtbot.mouseClick(popup.viewport(), Qt.MouseButton.RightButton, pos=pos)
    assert tag.recent_menu.isVisible()
    open_browser, copy_name, copy_search, edit = tag.recent_menu.actions()
    assert edit.text() == "Edit Performer"
    open_browser.trigger()
    browser.assert_called_once_with(QUrl(f"{url}/performers/7"))
    copy_name.trigger()
    clipboard.setText.assert_called_with("Alex")
    copy_search.trigger()
    clipboard.setText.assert_called_with('"Alex" OR "Smith"')
    assert tag.performer == sam
    tag.recent_menu.hide()
    qtbot.keyClicks(tag.picker, "sMi")
    assert tag.names.stringList() == ["Alex (UK)"]
    qtbot.waitUntil(lambda: "A Smith" in tag.matches[0]["alias_list"])
    assert tag.names.stringList() == ["Alex (UK)"]
    popup.setCurrentIndex(popup.model().index(0, 0))
    qtbot.keyClick(popup, Qt.Key.Key_Return)
    qtbot.waitUntil(tag.select_all.isEnabled)
    assert tag.performer["id"] == "7"
    history = window.history
    combo = history.performer_filter
    assert [combo.itemText(i) for i in range(3)] == [
        "All Performers",
        "Alex (UK)",
        "Sam",
    ]
    history.observe(TIME, "Reading /media/ALEX/photo.jpg")
    history.observe(TIME, "Reading /media/Sam.mp4")
    combo.setCurrentIndex(1)
    history.observe(TIME, "Reading /media/a smith clip.mp4")
    history.observe(TIME, "Reading /media/other.jpg")

    def visible():
        return {item.text(1) for item in history.rows.values() if not item.isHidden()}

    assert visible() == {
        "/media/ALEX/photo.jpg",
        "/media/ALEX",
        "/media/a smith clip.mp4",
    }
    assert history.clear_button.isEnabled()
    history.filter.setCurrentText("Videos")
    assert visible() == {"/media/a smith clip.mp4"}
    prefs.recent_limit.setValue(1)
    assert combo.count() == 2 and combo.currentIndex() == 1
    combo.setCurrentIndex(0)
    assert visible() == {"/media/a smith clip.mp4", "/media/Sam.mp4"}
    assert history.clear_button.isEnabled()
    window.close()
    reopened = Window(QSettings(settings.fileName(), QSettings.Format.IniFormat))
    qtbot.addWidget(reopened)
    reopened.show()
    assert reopened.app_settings.recent_limit.value() == 1
    qtbot.waitUntil(reopened.poll.isActive)
    reopened.open_quick_tag()
    tag = reopened.tabs.currentWidget()
    qtbot.waitUntil(tag.picker.hasFocus)
    qtbot.mouseClick(tag.picker, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(tag.completer.popup().isVisible)
    assert tag.names.stringList() == ["Alex (UK)"]
    qtbot.keyClick(tag.completer.popup(), Qt.Key.Key_Escape)
    reopened.app_settings.clear_recent.click()
    qtbot.mouseClick(tag.picker, Qt.MouseButton.LeftButton)
    assert tag.names.rowCount() == 0
    assert not tag.completer.popup().isVisible()
    assert reopened.history.performer_filter.count() == 1


@pytest.mark.parametrize(
    "name, aliases",
    [
        ("Jane Doe", ["Jane_Doe", "JaneDoe"]),
        ("Jo  Ann Lee", ["Jo__Ann_Lee", "JoAnnLee"]),
    ],
)
def test_new_quick_tag_performer(qtbot, task_window, name, aliases):
    window, requests, _ = task_window
    window.open_quick_tag()
    tag = window.tabs.currentWidget()
    assert not tag.new.isEnabled()
    qtbot.keyClicks(tag.picker, name)
    tag.new.click()
    assert not tag.new.isEnabled()
    tag.new.click()
    qtbot.waitUntil(lambda: tag.scenes.topLevelItemCount() == 3)
    assert tag.picker.text() == name
    assert tag.performer["id"] == "42"
    qtbot.waitUntil(lambda: not window.details.preview.isHidden())
    assert tag.search.text() == " OR ".join(f'"{s}"' for s in [name, *aliases])
    assert not tag.new.isEnabled()
    tag.picker.selectAll()
    qtbot.keyClicks(tag.picker, name)
    tag.new.click()
    qtbot.waitUntil(lambda: tag.status.text() == "Performer already exists")
    assert tag.new.isEnabled()
    assert [args for _, _, query, args in requests if query == api.PERFORMER_NAME] == [
        {"name": name},
        {"name": name},
    ]
    assert [
        args for _, _, query, args in requests if query == api.CREATE_PERFORMER
    ] == [{"input": {"name": name, "alias_list": aliases}}]


def test_quick_tag(qtbot, settings, server, monkeypatch):
    url, requests = server
    profiles.save_instance(settings, "local", url, "")
    window = Window(settings)
    qtbot.addWidget(window)
    window.show()
    tabs = window.tabs
    page = window.performers
    window.performers_action.trigger()
    page.search.setText("Al")
    page.search.returnPressed.emit()
    qtbot.waitUntil(
        lambda: bool(page.grid.count()) and not page.grid.item(0).icon().isNull()
    )
    args = {"q": "Al", "page": 1, "sort": "updated_at", "direction": "DESC"}
    assert ("/graphql", None, api.PERFORMERS, args) in requests
    assert page.grid.item(0).text() == "Alex (UK)"

    monkeypatch.setattr(page.menu, "popup", Mock())
    page.context_menu(page.grid.visualItemRect(page.grid.item(0)).center())
    qtbot.waitUntil(window.details.preview.isVisible)
    properties = window.details.properties
    assert [properties.topLevelItem(i).text(1) for i in range(1, 5)] == [
        "Alex (UK)",
        "2",
        "A Smith",
        "Lex",
    ]
    action, open_browser, copy_name, copy_search, edit = page.menu.actions()
    assert edit.text() == "Edit Performer"
    assert [a.text() for a in (open_browser, copy_name, copy_search)] == [
        "Open in Browser",
        "Copy Name",
        "Copy Search",
    ]
    clipboard = Mock()
    monkeypatch.setattr(QApplication, "clipboard", lambda: clipboard)
    copy_search.trigger()
    clipboard.setText.assert_called_once_with('"Alex" OR "A Smith" OR "Lex"')
    assert action.text() == "Quick Tag Performer"
    action.trigger()
    tag = window.tabs.currentWidget()
    assert tabs.currentWidget() == tag
    assert tabs.tabText(tabs.indexOf(tag)) == "Quick Tag Scenes (0)"
    assert tag.search.text() == '"Alex" OR "A Smith" OR "Lex"'
    qtbot.waitUntil(lambda: tag.scenes.topLevelItemCount() == 2)
    assert tabs.tabText(tabs.indexOf(tag)) == "Quick Tag Scenes (2)"
    qtbot.waitUntil(window.details.preview.isVisible)
    header = tag.scenes.header()
    assert header.sectionsMovable() and header.isFirstSectionMovable()
    assert tag.scenes.isSortingEnabled()
    assert [tag.scenes.headerItem().text(i) for i in range(4)] == [
        "Path",
        "Date Added",
        "Tags",
        "Performers",
    ]
    first = tag.scenes.topLevelItem(0)
    assert first.text(0) == "/21.mp4"
    assert (
        first.data(1, Qt.ItemDataRole.DisplayRole).toSecsSinceEpoch()
        == datetime.fromisoformat(TIME).timestamp()
    )
    assert first.text(2) == "Outdoor (+1)"
    assert first.toolTip(2) == "Outdoor\nHD"
    assert first.text(3) == "Sam (UK)"
    header.moveSection(0, 3)
    assert header.visualIndex(0) == 3
    for column in (1, 2, 3):
        tag.scenes.sortItems(column, Qt.SortOrder.AscendingOrder)
        assert tag.scenes.topLevelItem(0).text(0) == "/22.mp4"
    tag.scenes.sortItems(0, Qt.SortOrder.AscendingOrder)
    assert tag.scenes.topLevelItem(0) == first
    assert not tag.add.isEnabled()
    tag.scenes.setCurrentItem(tag.scenes.topLevelItem(0))
    assert [properties.topLevelItem(i).text(1) for i in range(2, 7)] == [
        "/21.mp4",
        "2",
        "Outdoor",
        "HD",
        "Sam (UK)",
    ]
    assert tag.add.isEnabled()
    tag.search.setText('"Other Name"')
    assert not tag.add.isEnabled()
    tag.search.returnPressed.emit()
    qtbot.waitUntil(lambda: tag.scenes.topLevelItemCount() == 2)
    tag.select_all.click()
    tag.add.click()
    qtbot.waitUntil(lambda: tag.status.text() == "No matching scenes")
    assert not tag.add.isEnabled()
    assert (
        "/graphql",
        None,
        api.ADD_PERFORMER,
        {"ids": ["21", "22"], "performer": "7"},
    ) in requests
    assert (
        requests.count(
            (
                "/graphql",
                None,
                api.UNTAGGED_SCENES,
                {"q": '"Other Name"', "performer": "7", "page": 1},
            )
        )
        == 1
    )
    tabs.tabBar().tabButton(tabs.indexOf(tag), QTabBar.ButtonPosition.RightSide).click()
    assert tabs.count() == 3
    window.quick_tag_action.trigger()
    assert tabs.currentWidget() is not tag
    tag = tabs.currentWidget()
    assert not tag.search.isEnabled()
    qtbot.keyClicks(tag.picker, "Lex")
    qtbot.waitUntil(lambda: tag.names.rowCount() == 1)
    tag.completer.complete()
    popup = tag.completer.popup()
    popup.setCurrentIndex(popup.model().index(0, 0))
    qtbot.keyClick(popup, Qt.Key.Key_Return)
    assert tag.search.isEnabled()
    qtbot.waitUntil(lambda: tag.status.text() == "No matching scenes")
    window.close()
    reopened = Window(settings)
    qtbot.addWidget(reopened)
    assert reopened.quick_tags == [reopened.tabs.currentWidget()]
    assert reopened.quick_tags[0].performer["id"] == "7"
    assert reopened.quick_tags[0].search.text() == tag.search.text()
    qtbot.waitUntil(lambda: not reopened.client.network.findChildren(QNetworkReply))


@pytest.mark.parametrize("server", [501], indirect=True)
def test_paginated_tagging(qtbot, settings, server):
    url, requests = server
    profiles.save_instance(settings, "local", url, "")
    window = Window(settings)
    qtbot.addWidget(window)
    window.open_quick_tag(
        {"id": "7", "name": "Alex", "alias_list": [], "disambiguation": None}
    )
    tag = window.tabs.currentWidget()
    qtbot.waitUntil(tag.select_all.isEnabled)
    assert [r[3]["page"] for r in requests if r[2] == api.UNTAGGED_SCENES] == [1, 2, 3]
    tag.select_all.click()
    tag.add.click()
    assert tag.progress.maximum() == 501
    assert not tag.progress.isHidden()
    qtbot.waitUntil(lambda: tag.status.text() == "No matching scenes")
    batches = [r[3]["ids"] for r in requests if r[2] == api.ADD_PERFORMER]
    assert [len(batch) for batch in batches] == [100] * 5 + [1]
    assert sum(r[2] == api.UNTAGGED_SCENES for r in requests) == 3
    assert tag.progress.isHidden()


def test_unsaved_settings(qtbot, settings, server, monkeypatch):
    url, requests = server
    profiles.save_instance(settings, "local", url, "")
    window = Window(settings)
    qtbot.addWidget(window)
    window.settings_button.click()
    page = window.instance_settings
    qtbot.waitUntil(page.isEnabled)
    button = QMessageBox.StandardButton
    prompt = Mock(
        side_effect=[button.Cancel, button.Cancel, button.Discard, button.Save]
    )
    monkeypatch.setattr(QMessageBox, "question", prompt)
    parallel = page.generation.numbers["parallelTasks"]
    parallel.setValue(3)
    assert not window.close()
    page.close_button.click()
    assert window.tabs.currentWidget() == page
    assert parallel.value() == 3
    page.close_button.click()
    assert window.tabs.indexOf(page) == -1
    window.settings_button.click()
    assert parallel.value() == 0
    assert not page.dirty
    parallel.setValue(3)
    page.close_button.click()
    assert window.tabs.currentWidget() == page
    qtbot.waitUntil(lambda: window.tabs.indexOf(page) == -1)
    assert [r[3] for r in requests if r[2] == api.CONFIGURE] == [
        {"general": {"parallelTasks": 3}}
    ]
    assert not any(r[2] == api.CONFIGURE_SCAN for r in requests)
    qtbot.waitUntil(page.isEnabled)
    window.settings_button.click()
    page.scan_defaults.flags["rescan"].click()
    quit_app = Mock()
    monkeypatch.setattr(QApplication, "quit", quit_app)
    prompt.side_effect = [button.Cancel, button.Save]
    quit_action = window.menuBar().actions()[0].menu().actions()[-1]
    assert quit_action.text() == "&Quit"
    quit_action.trigger()
    quit_app.assert_not_called()
    quit_action.trigger()
    qtbot.waitUntil(lambda: quit_app.called)
    assert [r[3] for r in requests if r[2] == api.CONFIGURE_SCAN] == [
        {"scan": DEFAULTS | {"rescan": True}}
    ]


def test_management(qtbot, settings, server):
    url, requests = server
    profiles.save_instance(settings, "local", url, "")
    window = Window(settings)
    qtbot.addWidget(window)
    qtbot.waitUntil(window.poll.isActive)
    tabs = window.tabs
    assert tabs.isMovable()
    assert [tabs.tabText(i) for i in range(tabs.count())] == [
        "Queue",
        "Tasks",
    ]
    tabs.tabBar().moveTab(1, 0)
    window.settings_button.click()
    window.settings_button.click()
    page = window.instance_settings
    assert tabs.tabText(tabs.currentIndex()) == "Instance Settings"
    assert tabs.currentWidget() == page
    assert tabs.count() == 3
    qtbot.waitUntil(page.isEnabled)
    general, defaults = page.sections
    assert defaults.values() == DEFAULTS
    parallel = general.numbers["parallelTasks"]
    parallel.setValue(3)
    defaults.flags["rescan"].click()
    assert page.save.isEnabled()
    page.reset.click()
    assert parallel.value() == 0
    assert defaults.values() == DEFAULTS
    assert not page.save.isEnabled()
    parallel.setValue(3)
    defaults.flags["rescan"].click()
    page.save.click()
    qtbot.waitUntil(page.isEnabled)
    assert [r[2:] for r in requests if r[2] in (api.CONFIGURE, api.CONFIGURE_SCAN)] == [
        (api.CONFIGURE, {"general": {"parallelTasks": 3}}),
        (api.CONFIGURE_SCAN, {"scan": DEFAULTS | {"rescan": True}}),
    ]
    assert not page.save.isEnabled()
    assert parallel.value() == 3
    assert defaults.flags["rescan"].isChecked()
    page.close_button.click()
    assert tabs.indexOf(page) == -1
    plugins = window.plugins
    window.plugins_action.trigger()
    qtbot.waitUntil(plugins.isEnabled)
    listing = plugins.listing
    assert listing.headerItem().text(0) == "Enabled"
    disabled, enabled = (listing.topLevelItem(i) for i in range(2))
    assert disabled.checkState(0) == Qt.CheckState.Unchecked
    assert enabled.checkState(0) == Qt.CheckState.Checked
    combo = plugins.enabled_filter
    assert combo.placeholderText() == "Filter by Enabled"
    assert combo.currentIndex() == -1
    assert not disabled.isHidden() and not enabled.isHidden()
    combo.setCurrentText("Disabled")
    assert not disabled.isHidden() and enabled.isHidden()
    plugins.search.setText("Demo")
    assert disabled.isHidden() and enabled.isHidden()
    combo.setCurrentText("Enabled")
    assert disabled.isHidden() and not enabled.isHidden()
    combo.setCurrentText("All")
    plugins.search.clear()
    assert not disabled.isHidden() and not enabled.isHidden()
    assert not any(r[2] == api.SET_PLUGIN for r in requests)
    listing.setCurrentItem(enabled)
    plugins.run.menu().actions()[0].trigger()
    qtbot.waitUntil(plugins.isEnabled)
    assert requests[-2][2:] == (api.RUN_PLUGIN, {"id": "test", "task": "Index"})
    listing.topLevelItem(0).setCheckState(0, Qt.CheckState.Checked)
    qtbot.waitUntil(plugins.isEnabled)
    assert requests[-2][2:] == (api.SET_PLUGIN, {"enabled": {"a": True}})
    listing.topLevelItem(1).setCheckState(0, Qt.CheckState.Unchecked)
    qtbot.waitUntil(plugins.isEnabled)
    assert requests[-2][2:] == (api.SET_PLUGIN, {"enabled": {"test": False}})


def test_activity_dock(qtbot, settings, server, server_logs):
    url, requests = server
    profiles.save_instance(settings, "local", url, "")
    window = Window(settings)
    qtbot.addWidget(window)
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    window.show()
    dock = window.activity
    assert window.dockWidgetArea(dock) == Qt.DockWidgetArea.BottomDockWidgetArea
    assert dock.widget().isAncestorOf(window.stash_output.logs)
    qtbot.waitUntil(window.poll.isActive)
    qtbot.waitUntil(window.log_poll.isActive)
    assert window.queue.isVisible() and window.stash_output.logs.isVisible()
    assert window.stash_output.logs.topLevelItem(0).text(2) == "Scan started"
    logs = window.stash_output.logs
    selected = logs.topLevelItem(0)
    logs.setCurrentItem(selected)
    window.show_logs(server_logs)
    assert logs.currentItem() is selected
    window.stash_output.clear_output.click()
    window.show_logs(server_logs)
    assert logs.topLevelItemCount() == 0
    window.stash_output.refresh_output.click()
    qtbot.waitUntil(window.log_poll.isActive)
    assert [r[2] for r in requests].count(api.LOGS) == 2
    assert window.stash_output.logs.topLevelItem(0).text(2) == "Scan started"
    dock.close()
    assert window.log_poll.isActive()
    server_logs.insert(0, server_logs[0] | {"message": "Reading /media/a.jpg"})
    window.log_poll.setInterval(50)
    qtbot.waitUntil(lambda: folder_path("/media/a.jpg") in window.history.rows)
    dock.toggleViewAction().trigger()
    assert window.stash_output.logs.topLevelItem(0).text(2) == "Reading /media/a.jpg"


@pytest.mark.parametrize(
    "message,expected",
    [
        (
            r'error processing "D:\\Photo Album\\One.JPG": missing',
            [("Image", r"D:\Photo Album\One.JPG"), ("Folder", r"D:\Photo Album")],
        ),
        (
            r"Queueing file \\nas\media\some films\1.wEbM for scanning",
            [
                ("Video", r"\\nas\media\some films\1.wEbM"),
                ("Folder", r"\\nas\media\some films"),
            ],
        ),
        (
            "/media/old moved to /media/new. Updating path...",
            [("Folder", "/media/old"), ("Folder", "/media/new")],
        ),
        (
            "Skipping directory /media/S1.01 as it matches video excludes",
            [("Folder", "/media/S1.01")],
        ),
        (
            "/media/Photos doesn't exist. Creating new folder entry...",
            [("Folder", "/media/Photos")],
        ),
        (
            'Marking contained folder "/media/Photo Album" to clean',
            [("Folder", "/media/Photo Album")],
        ),
        ("Processing /media/track.srt", []),
        ("GET /graphql 200", []),
        ("Downloading https://example.org/cover.jpg", []),
        ("Processing /media/../other/cover.jpg", []),
    ],
)
def test_log_paths(message, expected):
    assert [(kind, str(path)) for kind, path in log_paths(message)] == expected


def test_history_windows_paths(qtbot, settings):
    window = Window(settings)
    qtbot.addWidget(window)
    history = window.history
    history.set_mappings({"C:/Media": r"\\nas\share"})
    history.observe(TIME, r"Processing queued file c:\media\Album, Vol 1\Clip.mp4")
    history.observe(TIME, "Processing queued file C:/MEDIA/Album, Vol 1/clip.MP4")
    assert len(history.rows) == 2
    assert {row.text(2) for row in history.rows.values()} == {
        r"\\nas\share\Album, Vol 1",
        r"\\nas\share\Album, Vol 1\Clip.mp4",
    }


def test_performer_preview_changes(qtbot, task_window):
    window, _, _ = task_window
    dock = window.details
    alex = {"id": "7", "name": "Alex", "alias_list": [], "disambiguation": None}
    window.open_quick_tag(alex)
    qtbot.waitUntil(lambda: not dock.preview.isHidden())
    assert dock.properties.topLevelItem(1).text(1) == "Alex"
    assert dock.preview.source.width() == 1
    tag = window.tabs.currentWidget()
    qtbot.waitUntil(tag.select_all.isEnabled)
    tag.scenes.setCurrentItem(tag.scenes.topLevelItem(0))
    assert dock.preview.isHidden()
    tag.scenes.clearSelection()
    qtbot.waitUntil(lambda: not dock.preview.isHidden())
    window.open_quick_tag(dict(alex, id="8", name="Sam"))
    qtbot.waitUntil(lambda: not window.client.network.findChildren(QNetworkReply))
    assert dock.preview.isHidden()
    assert dock.properties.topLevelItem(1).text(1) == "Sam"
    window.tabs.currentWidget().reset()
    assert dock.properties.topLevelItemCount() == 0
    assert dock.preview.isHidden()


def test_late_folder_artwork(qtbot, task_window, tmp_path, monkeypatch):
    window, _, _ = task_window
    dock = window.details
    window.history.set_mappings({"/media": str(tmp_path)})
    (tmp_path / "folder.jpg").touch()
    entered, resume = Event(), Event()

    def delayed(path):
        entered.set()
        resume.wait(5)
        return QImage(20, 10, QImage.Format.Format_RGB32)

    monkeypatch.setattr(windows_files, "artwork", delayed)
    stash, task = window.stash_output, window.task_output
    stash.insert_log(0, TIME, "Info", "Scanning /media/")
    task.insert_log(0, TIME, "8", "Scan", "Scanning /unmapped/")
    window.activity_tabs.setCurrentWidget(stash)
    stash.logs.setCurrentItem(stash.logs.topLevelItem(0))
    qtbot.waitUntil(entered.is_set)
    window.activity_tabs.setCurrentWidget(task)
    task.logs.setCurrentItem(task.logs.topLevelItem(0))
    with qtbot.waitSignal(dock.preview_ready):
        resume.set()
    qtbot.waitUntil(lambda: not window.client.network.findChildren(QNetworkReply))
    assert dock.preview.isHidden()
    assert dock.properties.topLevelItem(1).text(1) == "/unmapped/"


def test_folder_artwork(qtbot, task_window, tmp_path):
    window, _, _ = task_window
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    window.show()
    dock = window.details
    image = QImage(60, 90, QImage.Format.Format_RGB32)
    image.fill(Qt.GlobalColor.red)
    nested = tmp_path / "subfolder"
    nested.mkdir()
    assert image.save(str(nested / "FOLDER.jpeg"))
    assert image.save(str(tmp_path / "cover.jpg"))
    (tmp_path / "folder.png").write_bytes(b"not an image")
    window.history.set_mappings({"/media": str(tmp_path)})
    window.paths_action.trigger()
    page = window.paths
    qtbot.waitUntil(lambda: "/media" in page.paths)
    root = page.paths["/media"]
    page.tree.setCurrentItem(root)
    qtbot.waitUntil(
        lambda: bool(dock.local_rows) and not dock.worker.activeThreadCount()
    )
    assert dock.preview.isHidden()
    root.setExpanded(True)
    qtbot.waitUntil(lambda: bool(root.childCount()))
    page.tree.setCurrentItem(root.child(0))
    qtbot.waitUntil(dock.preview.isVisible)
    assert dock.preview.source.size() == image.size()
    assert image.save(str(tmp_path / "Folder.png"))
    history = window.history
    history.observe(TIME, "Scanning /media/")
    window.activity_tabs.setCurrentWidget(history)
    history.table.setCurrentItem(history.rows[folder_path("/media")])
    qtbot.waitUntil(dock.preview.isVisible)
    assert dock.local_path == str(tmp_path)
    for panel, values in (
        (window.stash_output, ("Info",)),
        (window.task_output, ("8", "Scan")),
    ):
        window.activity_tabs.setCurrentWidget(panel)
        for i, path in enumerate(("/media/subfolder/", "/other/")):
            panel.insert_log(i, TIME, *values, f"Scanning {path}")
        panel.logs.setCurrentItem(panel.logs.topLevelItem(0))
        qtbot.waitUntil(dock.preview.isVisible)
        assert dock.local_path == str(nested)
        panel.logs.setCurrentItem(panel.logs.topLevelItem(1))
        assert dock.preview.isHidden()
        assert dock.properties.topLevelItem(1).text(1) == "/other/"
    qtbot.waitUntil(lambda: not window.client.network.findChildren(QNetworkReply))


def test_shared_details(qtbot, settings, server, directories):
    directories["/media"] = ["/media/screenshots"]
    profiles.save_instance(settings, "local", server[0], "")
    assets = Path(__file__).parents[1] / "assets"
    settings.setValue("instances/local/pathMappings", {"/media": str(assets)})
    window = Window(settings)
    qtbot.addWidget(window)
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    window.show()
    qtbot.waitUntil(window.poll.isActive)
    qtbot.waitUntil(window.log_poll.isActive)
    window.poll.stop()
    window.log_poll.stop()
    dock = window.details
    assert dock.windowTitle() == "Details"
    assert not dock.widget().findChildren(QPushButton)

    def properties():
        table = dock.properties
        return {
            table.topLevelItem(i).text(0): table.topLevelItem(i).text(1)
            for i in range(table.topLevelItemCount())
        }

    window.queue.setCurrentItem(window.queue.topLevelItem(0))
    assert "ID" in properties()
    history = window.history
    window.activity_tabs.setCurrentWidget(history)
    path = "/media/stashremote-clean.png"
    entry = {"time": TIME, "level": "Info", "message": f"Processing queued file {path}"}
    window.show_logs([entry])
    image = history.rows[folder_path(path)]
    history.table.setCurrentItem(image)
    window.show_queue([job("8", "RUNNING")])
    qtbot.waitUntil(dock.preview.isVisible)
    assert dock.preview.height() >= 64
    assert not dock.preview.pixmap().isNull()
    splitter = dock.widget()
    assert splitter.orientation() == Qt.Orientation.Vertical
    assert splitter.handle(1).isVisible()
    portrait = QImage(100, 200, QImage.Format.Format_RGB32)
    portrait.fill(Qt.GlobalColor.white)
    dock.show_preview(dock.serial, portrait)
    splitter.setSizes([80, 500])
    small = dock.preview.pixmap().height()
    splitter.setSizes([240, 340])
    size = dock.preview.pixmap().size()
    assert size.height() > small
    assert size == portrait.size().scaled(
        dock.preview.size(), Qt.AspectRatioMode.KeepAspectRatio
    )
    qtbot.waitUntil(lambda: "Server size" in properties())
    assert {
        "Type": "Image",
        "Server Path": path,
        "Mapped Path": str(assets / "stashremote-clean.png"),
        "Last Seen": timestamp(TIME),
        "Server size": "12,345 bytes",
        "Server modified": timestamp(TIME),
        "Local size": f"{(assets / 'stashremote-clean.png').stat().st_size:,} bytes",
        "Local modified": datetime.fromtimestamp(
            (assets / "stashremote-clean.png").stat().st_mtime
        ).strftime("%x %X"),
    }.items() <= properties().items()
    later = "2026-12-17T10:23:01Z"
    window.show_logs([entry | {"time": later}])
    assert properties()["Last Seen"] == timestamp(later)
    history.table.setCurrentItem(history.rows[folder_path("/media")])
    assert properties()["Type"] == "Folder"
    qtbot.waitUntil(
        lambda: "Server files" in properties() and "Local items" in properties()
    )
    assert properties()["Server files"] == "3"
    assert properties()["Server subfolders"] == "1"
    assert properties()["Local items"] == str(len(list(assets.iterdir())))
    assert "Latest file change" in properties()
    dock.show_preview(dock.serial - 1, QImage(12, 12, QImage.Format.Format_RGB32))
    assert dock.preview.isHidden()
    assert dock.properties.height() == splitter.height()
    window.activity_tabs.setCurrentIndex(0)
    assert properties()["ID"] == "8"
    window.paths_action.trigger()
    qtbot.waitUntil(lambda: "/media" in window.paths.folder_stats)
    window.paths.tree.setCurrentItem(window.paths.paths["/media"])
    assert properties()["Server Path"] == "/media"
    qtbot.waitUntil(lambda: "Local items" in properties())
    assert properties()["Server files"] == "3"
    assert properties()["Mapped Path"] == str(assets)
    assert properties()["Local items"] == str(len(list(assets.iterdir())))
    window.activity_tabs.setCurrentWidget(history)
    assert properties()["Type"] == "Folder"
    history.filter.setCurrentText("Videos")
    assert properties()["Server Path"] == "/media"


@pytest.mark.parametrize("source", ["stash_output", "task_output"])
def test_log_media_previews(qtbot, settings, server, directories, source):
    directories["/assets"] = ["/assets/screenshots"]
    directories["/media"] = []
    profiles.save_instance(settings, "local", server[0], "")
    assets = Path(__file__).parents[1] / "assets"
    media = Path(__file__).parent / "media"
    settings.setValue(
        "instances/local/pathMappings", {"/assets": str(assets), "/media": str(media)}
    )
    window = Window(settings)
    qtbot.addWidget(window)
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    window.show()
    qtbot.waitUntil(window.poll.isActive)
    qtbot.waitUntil(window.log_poll.isActive)
    window.poll.stop()
    window.log_poll.stop()
    panel = getattr(window, source)
    window.activity_tabs.setCurrentWidget(panel)
    values = ("Info",) if panel == window.stash_output else ("8", "Scan")
    panel.insert_log(0, TIME, *values, "Reading /assets/stashremote-clean.png")
    panel.insert_log(1, TIME, *values, "Moved /old/a.mp4 to /media/preview.mp4")
    panel.insert_log(2, TIME, *values, "Done")
    dock = window.details
    panel.logs.setCurrentItem(panel.logs.topLevelItem(0))
    qtbot.waitUntil(dock.preview.isVisible)
    assert dock.local_path == str(assets / "stashremote-clean.png")
    panel.logs.setCurrentItem(panel.logs.topLevelItem(1))
    assert dock.preview.isHidden()
    qtbot.waitUntil(lambda: dock.video is not None and dock.video.isVisible())
    assert dock.local_path == str(media / "preview.mp4")
    panel.logs.setCurrentItem(panel.logs.topLevelItem(2))
    assert dock.video.isHidden()


def test_history_video_preview(qtbot, settings, server, directories):
    directories["/media"] = []
    profiles.save_instance(settings, "local", server[0], "")
    media = Path(__file__).parent / "media"
    settings.setValue("instances/local/pathMappings", {"/media": str(media)})
    window = Window(settings)
    qtbot.addWidget(window)
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    window.show()
    qtbot.waitUntil(window.poll.isActive)
    window.poll.stop()
    qtbot.waitUntil(window.log_poll.isActive)
    window.log_poll.stop()
    history = window.history
    window.activity_tabs.setCurrentWidget(history)
    history.observe(TIME, "Processing queued file /media/preview.mp4")
    history.table.setCurrentItem(history.rows[folder_path("/media/preview.mp4")])
    dock = window.details
    qtbot.waitUntil(lambda: not window.paths.mappings.pending)
    assert dock.local_path == str(media / "preview.mp4")
    qtbot.waitUntil(lambda: dock.video is not None)
    video = dock.video
    player = video.player
    qtbot.waitUntil(lambda: player.videoSink().videoFrame().isValid())
    assert video.isVisible() and not player.isPlaying()
    splitter = dock.widget()
    splitter.setSizes([120, 480])
    small = player.videoOutput().height()
    splitter.setSizes([300, 300])
    assert player.videoOutput().height() > small
    assert video.slider.isVisible()
    assert video.slider.maximum() == player.duration() == 4000
    video.toggle.click()
    qtbot.waitUntil(lambda: video.slider.value() > 0)
    assert video.toggle.text() == "Pause"
    history.observe("2026-12-17T10:23:01Z", "Processing queued file /media/preview.mp4")
    window.update_details()
    qtbot.waitUntil(lambda: bool(dock.local_rows))
    assert player.isPlaying()
    video.toggle.click()
    assert not player.isPlaying()
    assert video.toggle.text() == "Play"
    qtbot.keyClick(video.slider, Qt.Key.Key_End)
    qtbot.waitUntil(lambda: player.position() == 4000)
    qtbot.keyClick(video.slider, Qt.Key.Key_Home)
    video.toggle.click()
    history.table.setCurrentItem(history.rows[folder_path("/media")])
    assert video.isHidden() and player.source().isEmpty()
    assert not player.isPlaying()


def test_activity_history(qtbot, settings, server, monkeypatch, tmp_path, directories):
    media = tmp_path / "Media"
    album = tmp_path / "My Album"
    (media / "subfolder").mkdir(parents=True)
    album.mkdir()
    directories["/media/Album"] = []
    monkeypatch.setattr(
        "stashremote.windows_files.thumbnail",
        lambda *_: QImage(10, 10, QImage.Format.Format_RGB32),
    )
    profiles.save_instance(settings, "local", server[0], "")
    settings.setValue(
        "instances/local/pathMappings",
        {"/media": str(media), "/media/Album": str(album)},
    )
    window = Window(settings)
    qtbot.addWidget(window)
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    window.show()
    qtbot.waitUntil(window.log_poll.isActive)
    window.log_poll.stop()
    tabs = window.activity_tabs
    assert [tabs.tabText(i) for i in range(tabs.count())] == [
        "Stash Logs",
        "Task Logs",
        "History",
        "Errors",
    ]
    assert tabs.isMovable()
    tabs.tabBar().moveTab(2, 0)
    assert tabs.widget(0) == window.history
    history = window.history
    tabs.setCurrentWidget(history)
    table = history.table
    assert table.isVisible() and not window.stash_output.logs.isVisible()
    later = "2026-12-17T10:23:01Z"

    def entry(message, time=TIME):
        return {"time": time, "level": "Info", "message": message}

    clip = entry("Processing queued file /media/Album/My clip.mp4")
    entries = [
        clip,
        entry("Calculating fingerprints for /media/Album/image.jpg ..."),
        entry("Scanning folder /media2/Photos"),
        clip,
    ]
    window.show_logs(entries)
    assert table.topLevelItemCount() == 4
    video = history.rows[folder_path("/media/Album/My clip.mp4")]
    folder = history.rows[folder_path("/media/Album")]
    unmapped = history.rows[folder_path("/media2/Photos")]
    qtbot.waitUntil(lambda: not window.paths.mappings.pending)
    assert video.text(2) == str(album / "My clip.mp4")
    assert folder.text(2) == str(album)
    assert unmapped.text(2) == ""
    history.filter.setCurrentText("Videos")
    assert not video.isHidden() and folder.isHidden()
    window.show_logs([clip | {"time": later}, *entries])
    window.show_logs([clip])
    assert table.topLevelItemCount() == 4
    assert video.text(3) == folder.text(3) == timestamp(later)
    window.stash_output.clear_output.click()
    assert table.topLevelItemCount() == 4
    history.filter.setCurrentIndex(0)
    monkeypatch.setattr(history.menu, "popup", Mock())
    launch = Mock()
    clipboard = Mock()
    monkeypatch.setattr(QApplication, "clipboard", lambda: clipboard)
    monkeypatch.setattr("stashremote.paths.subprocess.Popen", launch)
    for item in (unmapped, folder, video):
        table.scrollToItem(item)
        history.context_menu(table.visualItemRect(item).center())
        copies = history.path_actions.copy.actions()
        copies[0].trigger()
        clipboard.setText.assert_called_with(item.text(1))
        assert len(copies) == (2 if item.text(2) else 1)
        assert history.path_actions.open.isVisible() == bool(item.text(2))
        if item is not unmapped:
            history.path_actions.open.trigger()
            args = ["/select,"] if item is video else []
            launch.assert_called_with(["explorer.exe", *args, item.text(2)])
    qtbot.waitUntil(lambda: ("File ID", "42") in window.details.server_rows)
    window.paths_action.trigger()
    mappings = window.paths.mappings
    mappings.table.setCurrentItem(
        mappings.table.findItems("/media/Album", Qt.MatchFlag.MatchExactly)[0]
    )
    mappings.remove_button.click()
    assert video.text(2) == str(media / "Album" / "My clip.mp4")
    profiles.save_instance(settings, "another", server[0], "")
    window.load_instances()
    assert table.topLevelItemCount() == 0
    qtbot.waitUntil(lambda: "/media" in window.paths.folder_stats)
    qtbot.waitUntil(window.log_poll.isActive)
    qtbot.waitUntil(window.instance_settings.isEnabled)


def test_clear_performer_history(qtbot, settings):
    alex = {
        "id": "7",
        "name": "Alex",
        "alias_list": ["A Smith"],
        "disambiguation": None,
    }
    window = Window(settings)
    qtbot.addWidget(window)
    profiles.save_recent_performers(settings, "demo", [alex])
    history = window.history
    history.load("demo", "http://localhost")
    history.observe(TIME, "Reading /media/Alex/photo.jpg")
    history.observe(TIME, "Reading C:/Alex/clip.mp4")
    assert history.rows[folder_path("C:/Alex/clip.mp4")].text(1) == "C:/Alex/clip.mp4"
    history.observe(TIME, "Reading /media/A Smith.mp4")
    history.observe(TIME, "Reading /media/Sam.mp4")
    history.flush()
    history.performer_filter.setCurrentIndex(1)
    history.filter.setCurrentText("Videos")
    history.observe(TIME, "Reading /media/Alex clip.mp4")
    history.clear_button.click()
    assert not history.clear_button.isEnabled()
    assert set(history.rows) == {
        folder_path("/media"),
        folder_path("/media/Sam.mp4"),
        folder_path("/media/Alex"),
        folder_path("/media/Alex/photo.jpg"),
        folder_path("C:/Alex"),
    }
    history.filter.setCurrentIndex(0)
    history.clear_button.click()
    assert not history.clear_button.isEnabled()
    history.flush()
    history.reset()
    history.load("demo", "http://localhost")
    history.performer_filter.setCurrentIndex(1)
    for name in ("Alex/photo.jpg", "A Smith.mp4", "Alex clip.mp4", "Other.jpg"):
        history.observe(TIME, f"Reading /media/{name}")
    assert set(history.rows) == {
        folder_path("/media"),
        folder_path("/media/Sam.mp4"),
        folder_path("/media/Other.jpg"),
    }
    assert not history.clear_button.isEnabled()
    history.observe("2026-12-17T10:31:00Z", "Reading /media/A Smith.mp4")
    assert history.clear_button.isEnabled()
    assert folder_path("/media/A Smith.mp4") in history.rows


def test_clear_folder_history(qtbot, settings):
    window = Window(settings)
    qtbot.addWidget(window)
    history = window.history
    history.load("demo", "http://localhost")
    history.observe(TIME, "Reading /media/a.jpg")
    history.observe(TIME, "Reading /clips/b.mp4")
    history.filter.setCurrentText("Folders")
    history.clear_button.click()
    assert not history.clear_button.isEnabled()
    history.observe(TIME, "Reading /media/c.jpg")
    assert not history.clear_button.isEnabled()
    history.flush()
    history.reset()
    history.load("demo", "http://localhost")
    history.observe(TIME, "Reading /clips/b.mp4")
    assert set(history.rows) == {
        folder_path("/media/a.jpg"),
        folder_path("/media/c.jpg"),
        folder_path("/clips/b.mp4"),
    }
    assert history.clear_button.isEnabled()
    history.filter.setCurrentText("Folders")
    assert not history.clear_button.isEnabled()
    history.observe("2026-12-17T10:31:00Z", "Reading /clips/b.mp4")
    assert history.clear_button.isEnabled()
    assert folder_path("/clips") in history.rows


def test_persistent_history(qtbot, settings, server, tmp_path):
    old = tmp_path / "Old"
    new = tmp_path / "New"
    for root in (old, new):
        (root / "subfolder").mkdir(parents=True)
    profiles.save_instance(settings, "first", server[0], "")
    settings.setValue("instances/first/pathMappings", {"/media": str(old)})
    settings.sync()
    photo = {"time": TIME, "level": "Info", "message": "Reading /media/a.jpg"}
    video = {"time": TIME, "level": "Info", "message": "Reading /media/b.mp4"}
    later = "2026-12-17T10:30:00Z"
    latest = "2026-12-17T10:31:00Z"

    def wait_for_instance(window):
        qtbot.waitUntil(lambda: not window.paths.mappings.pending)
        qtbot.waitUntil(window.poll.isActive)
        qtbot.waitUntil(window.instance_settings.isEnabled)
        window.poll.stop()

    def launch():
        window = Window(QSettings(settings.fileName(), QSettings.Format.IniFormat))
        qtbot.addWidget(window)
        wait_for_instance(window)
        return window

    first = launch()
    first.show_logs([photo, video])
    first.show_logs([photo | {"time": later}, photo])
    first.instances_action.trigger()
    first.instances_page.clear_cache.click()
    first.stash_output.clear_output.click()
    assert len(first.history.rows) == 3
    first.close()
    settings.setValue("instances/first/pathMappings", {"/media": str(new)})
    settings.sync()
    second = launch()
    history = second.history
    assert len(history.rows) == 3
    assert history.rows[folder_path("/media/a.jpg")].text(2) == str(new / "a.jpg")
    assert history.rows[folder_path("/media")].text(3) == timestamp(later)
    second.show_logs([photo, video])
    assert history.rows[folder_path("/media/a.jpg")].text(3) == timestamp(later)
    profiles.save_instance(second.settings, "other", server[0], "")
    second.load_instances()
    wait_for_instance(second)
    assert not history.rows and not history.clear_button.isEnabled()
    second.show_logs([video])
    second.instances.setCurrentIndex(second.instances.findData("first"))
    wait_for_instance(second)
    assert len(history.rows) == 3
    second.show_logs([photo, video])
    history.filter.setCurrentText("Images")
    history.clear_button.click()
    remaining = {folder_path("/media"), folder_path("/media/b.mp4")}
    assert set(history.rows) == remaining
    assert not history.clear_button.isEnabled()
    assert second.stash_output.logs.topLevelItemCount() == 2
    second.instances.setCurrentIndex(second.instances.findData("other"))
    wait_for_instance(second)
    assert len(history.rows) == 2
    second.instances.setCurrentIndex(second.instances.findData("first"))
    wait_for_instance(second)
    second.close()
    third = launch()
    third.show_logs([photo, video, photo | {"time": later}])
    assert set(third.history.rows) == remaining
    third.history.clear_button.click()
    assert not third.history.rows
    third.show_logs([photo | {"time": latest}])
    assert len(third.history.rows) == 2
    assert third.history.rows[folder_path("/media/a.jpg")].text(3) == timestamp(latest)
    third.history.store.remove("first")
    cutoffs, rows = third.history.store.load("first", server[0])
    assert not cutoffs and not list(rows)


def test_task_log_storage(settings):
    store = HistoryStore(settings)
    store.load("local", "http://first")
    snapshot = {("1", TIME): ["Scan"]}
    store.save_tasks(
        snapshot,
        [(TIME, "1", TIME, "Scan", str(i)) for i in range(TASK_LOG_LIMIT + 1)],
    )
    rows = list(store.task_logs())
    assert len(rows) == TASK_LOG_LIMIT
    assert rows[0][-1] == str(TASK_LOG_LIMIT)
    assert rows[-1][-1] == "1"
    store.load("local", "http://second")
    assert not list(store.task_logs()) and not store.task_snapshot()
    store.load("other", "http://first")
    assert not list(store.task_logs()) and not store.task_snapshot()
    store.remove("local")
    store.load("local", "http://first")
    assert not list(store.task_logs()) and not store.task_snapshot()


def test_task_poll_survives_tab_change(qtbot, settings, server, monkeypatch):
    profiles.save_instance(settings, "local", server[0], "")
    window = Window(settings)
    qtbot.addWidget(window)
    qtbot.waitUntil(window.poll.isActive)
    qtbot.waitUntil(window.log_poll.isActive)
    send = Mock(return_value=QueueReply())
    monkeypatch.setattr(window.client, "send", send)
    window.refresh_queue()
    receive = send.call_args.args[-1]
    window.tabs.setCurrentWidget(window.tasks)
    receive({"jobQueue": [job("8", "RUNNING") | {"subTasks": ["Short update"]}]})
    send.return_value.finished.emit()
    assert window.task_output.logs.topLevelItem(0).text(3) == "Short update"
    assert window.poll.isActive()


def test_task_logs(qtbot, settings, server, monkeypatch):
    url, _ = server
    profiles.save_instance(settings, "local", url, "")
    window = Window(settings)
    qtbot.addWidget(window)
    qtbot.waitUntil(window.poll.isActive)
    qtbot.waitUntil(window.log_poll.isActive)
    assert window.queue.headerItem().text(5) == "Recent Log"
    panel = window.task_output
    logs = panel.logs
    assert logs.topLevelItemCount() == 2
    window.tabs.setCurrentWidget(window.tasks)
    window.activity_tabs.setCurrentWidget(panel)
    assert window.poll.isActive()
    jobs = [job("8", "RUNNING"), job("9", "READY")]
    message = "Reading /media/quiet.mp4"
    jobs[0]["subTasks"].append(message)

    mock_queue(monkeypatch, window, jobs)
    window.poll.timeout.emit()
    window.poll.timeout.emit()
    assert logs.topLevelItemCount() == 3
    item = logs.topLevelItem(0)
    assert [item.text(i) for i in range(1, 4)] == ["8", "Scan library", message]
    assert folder_path("/media/quiet.mp4") in window.history.rows
    clipboard = Mock()
    monkeypatch.setattr(QApplication, "clipboard", lambda: clipboard)
    panel.copy_output.click()
    assert clipboard.setText.call_args.args[0].splitlines()[0] == (
        f"{item.text(0)}\t8\tScan library\t{message}\t/media/quiet.mp4\t"
    )
    panel.clear_output.click()
    assert window.stash_output.logs.topLevelItem(0).text(2) == "Scan started"
    jobs[0]["subTasks"] = None
    window.poll.timeout.emit()
    assert logs.topLevelItemCount() == 0
    jobs[0]["subTasks"] = ["Index files"]
    window.poll.timeout.emit()
    assert logs.topLevelItemCount() == 1
    panel.refresh_output.click()
    assert logs.topLevelItemCount() == 4
    window.poll.stop()
    window.close()
    reopened = Window(settings)
    qtbot.addWidget(reopened)
    reopened.tabs.setCurrentWidget(reopened.queue_page)
    qtbot.waitUntil(reopened.poll.isActive)
    assert reopened.task_output.logs.topLevelItemCount() == 4
    assert reopened.task_output.logs.topLevelItem(1).text(3) == message
    assert reopened.task_output.logs.topLevelItem(1).text(4) == "/media/quiet.mp4"
    assert folder_path("/media/quiet.mp4") in reopened.history.rows


@pytest.mark.parametrize("source", ["task_output", "stash_output"])
def test_log_menu(qtbot, settings, server, monkeypatch, source):
    profiles.save_instance(settings, "local", server[0], "")
    alex = {
        "id": "7",
        "name": "Alex",
        "alias_list": ["A Smith"],
        "disambiguation": None,
    }
    sam = {"id": "8", "name": "Sam", "alias_list": [], "disambiguation": None}
    profiles.save_recent_performers(settings, "local", [alex, sam])
    window = Window(settings)
    qtbot.addWidget(window)
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    window.show()
    qtbot.waitUntil(window.poll.isActive)
    qtbot.waitUntil(window.log_poll.isActive)
    window.poll.stop()
    window.log_poll.stop()
    history = window.history
    history.set_mappings({"/media": "C:/Media"})
    panel = getattr(window, source)
    window.activity_tabs.setCurrentWidget(panel)
    logs = panel.logs
    combo = panel.performer_filter
    assert combo.currentText() == "All Performers"
    assert combo.itemData(1) == alex
    combo.setCurrentIndex(1)
    assert history.performer_filter.currentIndex() == 0
    messages = [
        "Reading /media/A Smith.mp4",
        "Moved /media/a.jpg to /media/b.jpg",
        "Done",
    ]
    if panel == window.task_output:
        window.observe_tasks(
            [job("8", "RUNNING") | {"subTasks": list(reversed(messages))}]
        )
    else:
        window.show_logs(
            [{"time": TIME, "level": "Info", "message": m} for m in messages]
        )
    launch = Mock()
    monkeypatch.setattr("stashremote.paths.subprocess.Popen", launch)
    monkeypatch.setattr(panel.menu, "popup", Mock())

    def right_click(index):
        item = logs.topLevelItem(index)
        logs.scrollToItem(item)
        logs.customContextMenuRequested.emit(logs.visualItemRect(item).center())
        panel.menu.popup.assert_called()
        return {a.text(): a for a in panel.menu.actions() if a.isVisible()}

    server_column = logs.columnCount() - 2
    local_column = server_column + 1
    assert logs.headerItem().text(server_column) == "Server Path"
    assert logs.headerItem().text(local_column) == "Mapped Path"
    first = logs.topLevelItem(0)
    assert not first.isHidden()
    assert logs.topLevelItem(1).isHidden()
    assert logs.topLevelItem(2).isHidden()
    clipboard = Mock()
    monkeypatch.setattr(QApplication, "clipboard", lambda: clipboard)
    panel.copy_output.click()
    assert clipboard.setText.call_args.args[0].splitlines() == [
        "\t".join(first.text(i) for i in range(logs.columnCount()))
    ]
    combo.setCurrentIndex(0)
    assert not logs.topLevelItem(2).isHidden()
    assert first.text(server_column) == "/media/A Smith.mp4"
    assert first.text(local_column) == r"C:\Media\A Smith.mp4"
    assert logs.topLevelItem(1).text(server_column) == "/media/a.jpg, /media/b.jpg"
    assert logs.topLevelItem(1).toolTip(local_column).splitlines() == [
        r"C:\Media\a.jpg",
        r"C:\Media\b.jpg",
    ]
    assert logs.topLevelItem(2).text(server_column) == ""
    assert logs.topLevelItem(2).text(local_column) == ""
    actions = right_click(0)
    assert list(actions) == [
        "Copy Path…",
        "Open in Explorer",
        "Quick Tag",
        "Open in Performers",
        "Edit Performer",
        "Refresh",
        "Copy Output",
        "Clear Output",
        "Follow",
    ]
    assert actions["Quick Tag"].menu().actions()[0].data() == alex
    assert actions["Open in Performers"].menu().actions()[0].data() == alex
    server_copy, mapped_copy = actions["Copy Path…"].menu().actions()
    assert server_copy.text() == "Copy Server Path"
    assert mapped_copy.text() == "Copy Mapped Path"
    mapped_copy.trigger()
    clipboard.setText.assert_called_with(r"C:\Media\A Smith.mp4")
    actions["Open in Explorer"].trigger()
    launch.assert_called_once_with(
        ["explorer.exe", "/select,", r"C:\Media\A Smith.mp4"]
    )
    actions = right_click(1)
    assert "Quick Tag" not in actions
    assert "Open in Performers" not in actions
    choices = actions["Open in Explorer"].menu().actions()
    assert len(choices) == 2
    choices[1].trigger()
    launch.assert_called_with(["explorer.exe", "/select,", r"C:\Media\b.jpg"])
    actions = right_click(2)
    assert "Open in Explorer" not in actions and "Copy Path…" not in actions
    panel.insert_log(
        0,
        TIME,
        *(["8", "Scan"] if panel == window.task_output else ["Info"]),
        "Moved /media/a.jpg to /other/a.jpg",
    )
    mixed = right_click(0)
    one, two = mixed["Copy Path…"].menu().actions()
    assert [one.text(), two.text()] == ["/media/a.jpg", "/other/a.jpg"]
    assert len(two.menu().actions()) == 1
    two.menu().actions()[0].trigger()
    clipboard.setText.assert_called_with("/other/a.jpg")
    one.menu().actions()[1].trigger()
    clipboard.setText.assert_called_with(r"C:\Media\a.jpg")
    mixed["Open in Explorer"].trigger()
    launch.assert_called_with(["explorer.exe", "/select,", r"C:\Media\a.jpg"])
    logs.takeTopLevelItem(0)
    combo.setCurrentIndex(1)
    history.set_mappings({"/media": "D:/Alex"})
    assert not logs.topLevelItem(1).isHidden()
    assert first.text(local_column) == r"D:\Alex\A Smith.mp4"
    assert right_click(1)["Quick Tag"].menu().actions()[0].data() == alex
    history.set_mappings({"/media": "D:/Sam"})
    for action in ("Quick Tag", "Open in Performers", "Edit Performer"):
        assert [a.data() for a in right_click(0)[action].menu().actions()] == [
            alex,
            sam,
        ]
    history.set_mappings({})
    assert logs.topLevelItem(1).isHidden()
    window.app_settings.clear_recent.click()
    assert combo.count() == 1
    assert not logs.topLevelItem(1).isHidden()
    assert first.text(server_column) == "/media/A Smith.mp4"
    assert first.text(local_column) == first.toolTip(local_column) == ""
    assert "Open in Explorer" not in right_click(0)
    actions["Clear Output"].trigger()
    assert logs.topLevelItemCount() == 0
    actions["Refresh"].trigger()
    qtbot.waitUntil(lambda: logs.topLevelItemCount() > 0)


def test_task_log_scroll(qtbot, settings, server):
    profiles.save_instance(settings, "local", server[0], "")
    window = Window(settings)
    qtbot.addWidget(window)
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    window.show()
    qtbot.waitUntil(window.poll.isActive)
    panel = window.task_output
    window.activity_tabs.setCurrentWidget(panel)
    window.observe_tasks(
        [job("8", "RUNNING") | {"subTasks": [str(i) for i in range(80)]}]
    )
    scroll = panel.logs.verticalScrollBar()
    qtbot.waitUntil(lambda: scroll.maximum() > 10)
    scroll.setValue(10)
    panel.refresh_output.click()
    qtbot.waitUntil(window.poll.isActive)
    assert scroll.value() == 10
    panel.follow.click()
    assert scroll.value() == 0


def test_activity_actions(qtbot, settings, monkeypatch):
    window = Window(settings)
    assert not window.stash_output.refresh_output.isEnabled()
    qtbot.addWidget(window)
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    window.show()
    entries = [
        {"time": TIME, "level": "Info", "message": f"Line {i}"} for i in range(50)
    ]
    window.show_logs(entries)
    scroll = window.stash_output.logs.verticalScrollBar()
    qtbot.waitUntil(lambda: scroll.maximum() > 0)
    window.stash_output.logs.scrollToBottom()
    assert scroll.value() > scroll.minimum()
    window.stash_output.follow.click()
    assert scroll.value() == scroll.minimum()

    clipboard = Mock()
    monkeypatch.setattr(QApplication, "clipboard", lambda: clipboard)
    window.stash_output.copy_output.click()
    time = window.stash_output.logs.topLevelItem(0).text(0)
    clipboard.setText.assert_called_once_with(
        "\n".join(f"{time}\tInfo\tLine {i}\t\t" for i in range(50))
    )
    window.stash_output.clear_output.click()
    assert window.stash_output.logs.topLevelItemCount() == 0
    window.show_logs([*entries, entries[-1]])
    assert window.stash_output.logs.topLevelItemCount() == 1
    assert window.stash_output.logs.topLevelItem(0).text(2) == "Line 49"


def test_queue_selection(qtbot, settings, server, monkeypatch):
    url, requests = server
    profiles.save_instance(settings, "local", url, "")
    window = Window(settings)
    qtbot.addWidget(window)
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    window.activity.hide()
    window.show()
    qtbot.waitUntil(window.log_poll.isActive)
    qtbot.waitUntil(window.poll.isActive)
    qtbot.waitUntil(window.instance_settings.isEnabled)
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

    assert window.stop.text() == "Cancel"
    assert not window.stop.isEnabled()
    click(0)
    assert window.stop.text() == "Cancel"
    assert window.stop.isEnabled()
    window.show_queue(jobs)
    click(2, Qt.KeyboardModifier.ShiftModifier)
    assert selected() == {"8", "9", "10"}
    click(1, Qt.KeyboardModifier.ControlModifier)
    assert selected() == {"8", "10"}
    assert window.stop.text() == "Cancel (2)"
    window.show_queue(jobs)
    assert selected() == {"8", "10"}
    window.select_all.click()
    assert len(selected()) == 7
    window.task_type.setCurrentText("Scan library")
    assert queue.topLevelItem(1).isHidden()
    assert "9" not in selected()
    window.select_done.click()
    assert selected() == {"11", "12", "13"}
    assert window.stop.text() == "Cancel (3)"
    assert not window.stop.isEnabled()
    window.select_all.click()
    assert len(selected()) == 6
    assert window.stop.text() == "Cancel (6)"
    monkeypatch.setattr(
        QMessageBox, "question", lambda *args: QMessageBox.StandardButton.No
    )
    window.stop.click()
    expected = sorted([api.QUEUE, api.SETTINGS, api.LOGS])
    assert sorted(r[2] for r in requests) == expected
    window.select_done.click()
    window.cancel_all.click()
    assert selected() == {"8", "10", "11", "12", "13", "14"}
    assert sorted(r[2] for r in requests) == expected
    window.select_done.click()
    monkeypatch.setattr(
        QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes
    )
    window.cancel_all.click()
    qtbot.waitUntil(window.poll.isActive)
    assert requests[-2][2:] == api.cancel_jobs(["8", "10"])
    assert requests[-2][3] == {"id0": "8", "id1": "10"}
    assert window.task_type.currentText() == "Scan library"
    assert selected() == {"8"}
    window.show_queue(jobs[3:])
    assert not window.cancel_all.isEnabled()


def test_queue_path_counts(task_window):
    window, _, _ = task_window
    jobs = [job(str(i), "READY") for i in range(5)]
    window.tasks.sent["0", TIME] = {"paths": ["a"] * 12}
    window.tasks.sent["1", TIME] = {"paths": []}
    window.tasks.sent["2", TIME] = {"paths": ["a", "b", "c"]}
    window.tasks.sent["3", TIME] = {"title": "Generate"}
    window.tasks.sent["4", "2026-12-16T10:20:00Z"] = {"paths": ["old"]}
    window.show_queue(jobs)
    assert window.queue.headerItem().text(4) == "Paths"
    assert [item.text(4) for item in window.rows()] == ["12", "0", "3", "", ""]
    window.queue.sortItems(4, Qt.SortOrder.AscendingOrder)
    assert [item.text(4) for item in window.rows()] == ["", "", "0", "3", "12"]


def test_running_task_dock(task_window, qtbot, monkeypatch):
    window, _, _ = task_window
    window.tabs.setCurrentWidget(window.tasks)
    tracker = window.running_task
    later = job("1", "RUNNING")
    first = job("2", "RUNNING") | {
        "startTime": "2026-12-17T11:00:00+01:00",
        "progress": 0.75,
        "subTasks": ["old", "latest"],
    }
    jobs = [later, first]

    mock_queue(monkeypatch, window, jobs)
    window.refresh_queue()
    assert not tracker.isHidden()
    assert tracker.bar.text().startswith("75.0% ")
    assert tracker.log.text() == "latest"
    initial = tracker.bar.text()
    assert initial
    qtbot.waitUntil(lambda: tracker.bar.text() != initial)
    first.update(progress=0.88, subTasks=["next"])
    window.refresh_queue()
    assert tracker.bar.text().startswith("88.0% ")
    assert tracker.log.text() == "next"
    first.update(status="FINISHED", endTime=TIME)
    window.refresh_queue()
    assert tracker.bar.text().startswith("12.5% ")
    assert tracker.log.text() == "Index files"
    later.update(progress=None, subTasks=[])
    window.refresh_queue()
    assert tracker.bar.maximum() == 0
    tracker.tick(tracker.started + timedelta(seconds=198))
    assert tracker.bar.text() == "00:03:18"
    assert tracker.log.text() == ""
    jobs.clear()
    window.refresh_queue()
    assert tracker.isHidden()
    assert tracker.bar.text() == ""
    assert not window.duration_timer.isActive()
    jobs.append(job("3", "RUNNING"))
    window.refresh_queue()
    assert tracker.bar.text().startswith("12.5% ")
    window.instances.setCurrentIndex(-1)
    assert tracker.isHidden()
    assert tracker.log.text() == ""


def test_queue_settings_filters(task_window):
    window, _, _ = task_window
    combo = window.task_type
    assert combo.currentText() == "All Tasks"
    jobs = [job("8", "READY"), job("9", "READY")]
    window.tasks.sent["8", TIME] = {"title": "Scan library", "checks": {}}
    window.tasks.sent["9", "2026-12-16T10:20:00Z"] = {
        "title": "Scan library",
        "checks": {},
    }
    window.show_queue(jobs)

    def visible():
        return {item.text(0) for item in window.rows() if not item.isHidden()}

    window.select_all.click()
    combo.setCurrentText("Server Only Tasks")
    assert visible() == {"9"}
    assert [item.text(0) for item in window.queue.selectedItems()] == ["9"]
    window.show_queue([*jobs, job("10", "READY") | {"description": "Cleaning..."}])
    assert visible() == {"9", "10"}
    combo.setCurrentText("No Server Tasks")
    assert visible() == {"8"}
    assert not window.queue.selectedItems()
    window.show_queue(jobs)
    assert visible() == {"8"}
    window.tasks.sent.clear()
    window.show_queue(jobs)
    assert not visible()
    assert not window.select_all.isEnabled()
    combo.setCurrentText("All Tasks")
    assert visible() == {"8", "9"}


def test_instances_tab(qtbot, server):
    url, _ = server
    settings = profiles.SessionSettings()
    window = Window(settings)
    qtbot.addWidget(window)
    dock = window.instance_dock
    assert window.dockWidgetArea(dock) == Qt.DockWidgetArea.TopDockWidgetArea
    assert dock.isAncestorOf(window.instances)
    controls = dock.widget().layout()
    row = controls.itemAt(0).layout()
    assert row.itemAt(0).widget() == window.instances
    assert row.itemAt(1).widget() == window.launch_button
    assert row.itemAt(2).widget() == window.settings_button
    assert controls.itemAt(1).widget() == window.running_task
    assert window.running_task.isHidden()
    assert window.settings_button.text() == "Instance Settings"
    assert all("Settings" not in action.text() for action in window.tools.actions())
    page = window.instances_page
    assert window.tabs.currentWidget() == page
    assert not page.clear_cache.isEnabled()
    assert not window.launch_button.isEnabled()
    assert not window.settings_button.isEnabled()
    page.close_button.click()
    assert window.tabs.indexOf(page) == -1
    assert not window.queue_page.isEnabled()
    window.instances_action.trigger()
    window.instances_action.trigger()
    assert window.tabs.count() == 3
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    window.show()
    table = page.listing

    def editor():
        return next(item for item in table.findChildren(QLineEdit) if item.isVisible())

    def edit(row, column):
        pos = table.visualItemRect(table.item(row, column)).center()
        qtbot.mouseClick(table.viewport(), Qt.MouseButton.LeftButton, pos=pos)
        qtbot.mouseDClick(table.viewport(), Qt.MouseButton.LeftButton, pos=pos)
        return editor()

    page.add.click()
    assert table.rowCount() == 1 and not window.instances.count()
    qtbot.keyClicks(editor(), url + "/")
    qtbot.keyClick(editor(), Qt.Key.Key_Tab)
    assert editor().echoMode() == QLineEdit.EchoMode.Password
    qtbot.keyClicks(editor(), "sample")
    qtbot.keyClick(editor(), Qt.Key.Key_Tab)
    qtbot.waitUntil(window.instance_settings.isEnabled)
    first = window.instances.currentData()
    assert table.item(0, 0).text() == url
    assert table.item(0, 1).text() and "sample" not in table.item(0, 1).text()
    assert profiles.credentials(settings, first) == "sample"
    assert window.queue_page.isEnabled()
    assert page.clear_cache.isEnabled()
    field = edit(0, 0)
    field.selectAll()
    qtbot.keyClicks(field, url + "/second")
    qtbot.keyClick(field, Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: window.instances.currentText() == url + "/second")
    qtbot.waitUntil(window.instance_settings.isEnabled)
    assert window.instances.currentData() == first
    assert profiles.credentials(settings, first) == ""
    page.add.click()
    qtbot.keyClick(editor(), Qt.Key.Key_Escape)
    assert table.rowCount() == 1
    page.add.click()
    qtbot.keyClicks(editor(), url)
    qtbot.keyClick(editor(), Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: window.instances.count() == 2)
    qtbot.waitUntil(window.instance_settings.isEnabled)
    field = edit(0, 1)
    qtbot.keyClicks(field, "newkey")
    qtbot.keyClick(field, Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: profiles.credentials(settings, first) == "newkey")
    assert window.instances.currentData() == first
    window.instances.setCurrentIndex(1)
    assert table.currentRow() == 1
    page.remove.click()
    page.cancel.click()
    assert window.instances.count() == 2
    page.remove.click()
    page.confirm.click()
    assert window.instances.currentData() == first
    assert page.listing.currentIndex().data() == url + "/second"
    page.remove.click()
    page.confirm.click()
    assert not window.instances.count()
    assert not settings.contains("current")
    assert table.rowCount() == 0
    assert page.add.isEnabled()
    qtbot.waitUntil(lambda: not window.client.network.findChildren(QNetworkReply))
    window.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, dock)
    window.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, window.tasks.templates)
    window.close()
    reopened = Window(settings)
    qtbot.addWidget(reopened)
    assert (
        reopened.dockWidgetArea(reopened.tasks.templates)
        == Qt.DockWidgetArea.LeftDockWidgetArea
    )
    assert (
        reopened.dockWidgetArea(reopened.instance_dock)
        == Qt.DockWidgetArea.LeftDockWidgetArea
    )


def test_instances(qtbot, settings, server, monkeypatch):
    url, requests = server
    open_url = Mock()
    monkeypatch.setattr(QDesktopServices, "openUrl", open_url)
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
    window.launch_button.click()
    open_url.assert_called_once_with(QUrl(url + "/second"))
    window.instances.setCurrentIndex(0)
    window.launch_button.click()
    open_url.assert_called_with(QUrl(url))
    qtbot.waitUntil(window.poll.isActive)
    qtbot.waitUntil(window.instance_settings.isEnabled)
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
    qtbot.waitUntil(window.log_poll.isActive)
    qtbot.waitUntil(window.poll.isActive)
    qtbot.waitUntil(window.instance_settings.isEnabled)
    window.poll.stop()

    def open_dialog(index):
        window.tabs.setCurrentWidget(window.tasks)
        if index is None:
            window.tasks.edit_button.click()
        else:
            list(window.tasks.buttons.values())[index].click()
        dialog = next(d for d in window.findChildren(TaskDialog) if d.isVisible())
        qtbot.waitUntil(dialog.isEnabled)
        return dialog

    return window, requests, open_dialog


@pytest.mark.parametrize(
    "button,title,operation,checks",
    [
        ("Smart Scan Library", "Scan library", api.SCAN, DEFAULTS),
        (
            "Smart Clean",
            "Clean library",
            api.CLEAN,
            {"dryRun": False, "ignoreZipFileContents": False},
        ),
    ],
)
def test_smart_task(qtbot, task_window, button, title, operation, checks):
    window, requests, open_dialog = task_window
    tasks = window.tasks
    window.tabs.setCurrentWidget(tasks)
    tasks.buttons[button].click()
    dialog = window.findChild(SmartTaskDialog)
    assert dialog.isVisible()
    assert not dialog.findChildren(QTreeWidget)
    today = QDate.currentDate()
    dialog.start.setDate(today.addDays(-60))
    dialog.end.setDate(today.addDays(-30))
    dialog.submit.click()
    qtbot.waitUntil(dialog.submit.isEnabled)
    assert dialog.status.text() == "No matching folders"
    assert tasks.drafts.topLevelItemCount() == 0
    dialog.start.setDate(today.addDays(-14))
    assert not dialog.submit.isEnabled()
    dialog.end.setDate(today.addDays(-3))
    dialog.submit.click()
    qtbot.waitUntil(lambda: tasks.drafts.topLevelItemCount() == 1)
    paths = ["/media/subfolder", "/other"]
    draft = tasks.drafts.currentItem().task
    assert draft["title"] == title
    assert draft["paths"] == paths
    edit = open_dialog(None)
    assert set(edit.selected_paths()) == set(paths)
    edit.reject()
    tasks.queue_button.click()
    qtbot.waitUntil(window.poll.isActive)
    assert [r[3] for r in requests if r[2] == operation] == [
        {"input": checks | {"paths": paths}}
    ]


@pytest.mark.parametrize(
    "button,operation", [("Smart Scan Library", api.SCAN), ("Smart Clean", api.CLEAN)]
)
def test_smart_mapped_files(
    qtbot, task_window, tmp_path, button, operation, directories
):
    window, requests, _ = task_window
    directories["/media"].extend(["/media/New Folder", "/media/excluded"])
    directories["/media/subfolder/deep"] = ["/media/subfolder/deep/nested"]
    directories["/archive"] = [
        "/archive/" + Path(path).name for path in directories["/media"]
    ]
    root = tmp_path / "mapped"
    override = tmp_path / "override"
    override.mkdir()
    today = QDate.currentDate()
    start = today.addDays(-14)
    end = today.addDays(-3)
    first = start.startOfDay().toMSecsSinceEpoch() * 1_000_000
    stop = end.addDays(1).startOfDay().toMSecsSinceEpoch() * 1_000_000

    def write(path, modified):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"test")
        os.utime(path, ns=(modified, modified))

    write(root / "subfolder" / "old.jpg", first - 100)
    write(root / "subfolder" / "deep" / "shadowed.jpg", first)
    write(root / "New Folder" / "first.mp4", first)
    write(root / "New Folder" / "last.jpg", stop - 100)
    write(root / "New Folder" / "newer.mp4", stop)
    write(root / "excluded" / "late.mp4", stop)
    write(override / "nested" / "image.png", stop - 100)
    window.settings.setValue(
        "instances/local/pathMappings",
        {
            "/media": str(root),
            "/media/subfolder/deep": str(override),
            "/archive": str(root),
        },
    )
    window.paths.mappings.load("local")
    qtbot.waitUntil(lambda: not window.paths.mappings.pending)
    tasks = window.tasks
    window.tabs.setCurrentWidget(tasks)
    tasks.buttons[button].click()
    dialog = window.findChild(SmartTaskDialog)
    dialog.start.setDate(start)
    dialog.end.setDate(end)
    dialog.submit.click()
    qtbot.waitUntil(lambda: tasks.drafts.topLevelItemCount() == 1)
    paths = ["/media/New Folder", "/media/subfolder/deep/nested", "/other"]
    assert tasks.drafts.currentItem().task["paths"] == paths
    tasks.queue_button.click()
    qtbot.waitUntil(window.poll.isActive)
    assert [r[3]["input"]["paths"] for r in requests if r[2] == operation] == [paths]


@pytest.mark.parametrize("button", ["Smart Scan Library", "Smart Clean"])
def test_smart_progress(qtbot, task_window, monkeypatch, button):
    window, _, _ = task_window
    window.tasks.buttons[button].click()
    dialog = window.findChild(SmartTaskDialog)
    requests = []
    monkeypatch.setattr(dialog.client, "send", lambda *args: requests.append(args))
    dialog.submit.click()
    assert dialog.progress.isVisible() and dialog.progress.maximum() == 0
    assert "Loading libraries" in dialog.status.text()
    requests.pop()[-1](
        {"configuration": {"general": {"stashes": [{"path": "/media"}]}}}
    )
    assert "Retrieving folder dates" in dialog.status.text()

    class SlowFolders(list):
        def __iter__(self):
            for folder in super().__iter__():
                sleep(0.025)
                yield folder

    def tree(roots, cancelled, checking):
        path = folder_path("/media/old")
        checking(path)
        sleep(0.3)
        yield path, Mock(in_range=Mock(return_value=False))
        checking("/media/next")
        sleep(0.3)

    monkeypatch.setattr(dialog.dates, "tree", tree)
    now = datetime.now(UTC).isoformat()
    folders = SlowFolders([{"path": "/media/old", "mod_time": now}] * 60)
    folders.append({"path": "/media/new", "mod_time": now})
    requests.pop()[-1]({"findFolders": {"folders": folders}})
    assert "0 matches" in dialog.status.text()
    qtbot.waitUntil(lambda: "left" in dialog.status.text())
    assert 0 < dialog.progress.value() < dialog.progress.maximum() == 61
    assert "1 match" in dialog.status.text()
    dialog.pause.click()
    frozen = dialog.status.text()
    assert dialog.submit.isEnabled() and dialog.pause.text() == "Resume"
    qtbot.wait(150)
    assert dialog.status.text() == frozen
    dialog.pause.click()
    assert not dialog.submit.isEnabled()
    qtbot.waitUntil(lambda: dialog.progress.maximum() == 0)
    assert "2 matches" in dialog.status.text()
    qtbot.waitUntil(lambda: "/media/next" in dialog.status.text())
    assert "1 match" in dialog.status.text()
    qtbot.waitUntil(lambda: window.tasks.drafts.topLevelItemCount() == 1)
    assert window.tasks.drafts.currentItem().task["paths"] == ["/media/new"]


@pytest.mark.parametrize("button", ["Smart Scan Library", "Smart Clean"])
def test_smart_partial_save(qtbot, task_window, monkeypatch, button):
    window, _, _ = task_window
    window.tasks.buttons[button].click()
    dialog = window.findChild(SmartTaskDialog)
    assert dialog.submit.text() == "Save" and not dialog.pause.isEnabled()
    requests = []
    monkeypatch.setattr(dialog.client, "send", lambda *args: requests.append(args))
    dialog.submit.click()
    dialog.pause.click()
    requests.pop()[-1](
        {"configuration": {"general": {"stashes": [{"path": "/media"}]}}}
    )
    assert not requests
    dialog.pause.click()

    def tree(roots, cancelled, checking):
        for index in range(100):
            path = folder_path(f"/media/{index:02}")
            checking(path)
            if cancelled.wait(0.02):
                return
            yield path, Mock(in_range=Mock(return_value=True))

    monkeypatch.setattr(dialog.dates, "tree", tree)
    requests.pop()[-1]({"findFolders": {"folders": []}})
    qtbot.waitUntil(lambda: dialog.worker.progress[2] >= 3)
    dialog.pause.click()
    worker = dialog.worker
    snapshot = worker.progress
    count = snapshot[2]
    assert 3 <= count < 100
    qtbot.wait(150)
    assert worker.progress == snapshot
    assert f"{count} matches" in dialog.status.text()
    dialog.submit.click()
    assert worker.cancelled.is_set()
    assert not requests
    assert window.tasks.drafts.currentItem().task["paths"] == [
        f"/media/{i:02}" for i in range(count)
    ]


def test_smart_empty_pause(qtbot, task_window, monkeypatch):
    window, _, _ = task_window
    window.tasks.buttons["Smart Clean"].click()
    dialog = window.findChild(SmartTaskDialog)
    requests = []
    monkeypatch.setattr(dialog.client, "send", lambda *args: requests.append(args))
    dialog.submit.click()
    dialog.pause.click()
    dialog.submit.click()
    assert dialog.status.text() == "No matching folders"
    assert dialog.submit.isEnabled() and not dialog.pause.isEnabled()
    dialog.submit.click()
    requests[0][-1]({"configuration": {"general": {"stashes": []}}})
    assert len(requests) == 2
    dialog.pause.click()
    dialog.reject()
    assert not window.tasks.drafts.topLevelItemCount()


def test_smart_cancel(qtbot, task_window):
    window, _, _ = task_window
    window.tasks.buttons["Smart Clean"].click()
    dialog = window.findChild(SmartTaskDialog)
    dialog.submit.click()
    dialog.reject()
    assert not dialog.timer.isActive()
    assert dialog.progress.isHidden()
    assert not dialog.status.text()
    assert not window.tasks.drafts.topLevelItemCount()


def test_smart_windows_subtree(tmp_path):
    nested = tmp_path / "Albums" / "New Folder"
    nested.mkdir(parents=True)
    (nested / "new.jpg").write_bytes(b"new")
    (tmp_path / "ignored.mp4").write_bytes(b"other library")
    today = QDate.currentDate()
    search = SmartPathSearch(
        [folder_path("D:/Library/Albums")],
        ModificationDates({"d:/library": str(tmp_path)}),
        [],
        today,
        today,
    )
    paths = []
    search.completed.connect(paths.extend)
    search.run()
    assert paths == [r"D:\Library\Albums\New Folder"]


def test_smart_empty_and_unavailable_mappings(
    qtbot, task_window, tmp_path, directories
):
    directories["/media/subfolder"] = []
    window, _, _ = task_window
    window.settings.setValue(
        "instances/local/pathMappings",
        {
            "/media/subfolder": str(tmp_path),
            "/other": str(tmp_path / "offline"),
        },
    )
    window.paths.mappings.load("local")
    qtbot.waitUntil(lambda: not window.paths.mappings.pending)
    window.tasks.buttons["Smart Clean"].click()
    dialog = window.findChild(SmartTaskDialog)
    assert set(dialog.dates.mappings) == {folder_path("/media/subfolder")}
    dialog.start.setDate(QDate.currentDate().addDays(-16))
    dialog.end.setDate(QDate.currentDate().addDays(-2))
    dialog.submit.click()
    qtbot.waitUntil(lambda: window.tasks.drafts.topLevelItemCount() == 1)
    assert window.tasks.drafts.currentItem().task["paths"] == ["/other"]


@pytest.mark.parametrize("submitted", [False, True])
def test_duplicate_on_tasks(qtbot, task_window, submitted, monkeypatch):
    monkeypatch.setattr("stashremote.tasks.time_ns", lambda: 123456789)
    window, requests, open_dialog = task_window
    tasks = window.tasks
    assert not tasks.duplicate_button.isEnabled()
    dialog = open_dialog(1)
    dialog.checks["removeMissing"].click()
    expected = dialog.snapshot()
    dialog.submit.click()
    if submitted:
        tasks.queue_button.click()
        qtbot.waitUntil(window.poll.isActive)
        window.tabs.setCurrentWidget(tasks)
        tasks.show_server.setChecked(True)
        tasks.drafts.setCurrentItem(tasks.drafts.topLevelItem(0))
    original = tasks.drafts.currentItem().task.copy()
    before = requests.copy()
    changed = Mock()
    window.tabs.currentChanged.connect(changed)
    tasks.duplicate_button.click()
    changed.assert_not_called()
    assert requests == before
    assert tasks.drafts.topLevelItemCount() == 2
    assert tasks.drafts.topLevelItem(0).task == original
    copy = tasks.drafts.topLevelItem(1)
    assert tasks.drafts.selectedItems() == [copy]
    assert copy.task == expected
    assert tasks.edit_button.text() == "Edit"
    assert tasks.edit_button.isEnabled()
    tasks.drafts.clearSelection()
    assert not tasks.duplicate_button.isEnabled()


def test_task_menu_and_delete(task_window, monkeypatch):
    monkeypatch.setattr("stashremote.tasks.time_ns", lambda: 123456789)
    window, requests, open_dialog = task_window
    tasks = window.tasks
    assert not tasks.delete_button.isEnabled()
    dialog = open_dialog(1)
    dialog.submit.click()
    tasks.buttons["Generate covers"].click()
    drafts = tasks.drafts
    before = requests.copy()
    confirm = Mock(
        side_effect=[QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes]
    )
    monkeypatch.setattr(QMessageBox, "question", confirm)

    monkeypatch.setattr(tasks.menu, "popup", Mock())
    drafts.customContextMenuRequested.emit(
        drafts.visualItemRect(drafts.topLevelItem(0)).center()
    )
    actions = tasks.menu.actions()
    assert [action.text() for action in actions] == [
        "Edit",
        "Duplicate",
        "Delete",
        "Save as Task Template",
    ]
    assert actions[0].isEnabled()
    actions[1].trigger()
    assert drafts.topLevelItemCount() == 3
    assert drafts.currentItem().text(0) == "Clean library"
    tasks.delete_button.click()
    assert drafts.topLevelItemCount() == 3
    drafts.customContextMenuRequested.emit(
        drafts.visualItemRect(drafts.currentItem()).center()
    )
    tasks.menu.actions()[2].trigger()
    assert confirm.call_count == 2
    assert drafts.topLevelItemCount() == 2
    assert not tasks.delete_button.isEnabled()
    assert not window.details.properties.topLevelItemCount()
    assert requests == before


@pytest.mark.parametrize("index", [0, 1, 2])
def test_template_round_trip(task_window, index):
    window, _, open_dialog = task_window
    dialog = open_dialog(index)
    if index in (0, 1):
        dialog.scope.setCurrentIndex(1)
        dialog.check_path("/media/subfolder")
    if index == 0:
        dialog.time_mode.setCurrentIndex(1)
        dialog.since.setDateTime(dialog.since.dateTime().addDays(-7))
        dialog.checks["rescan"].click()
    elif index == 1:
        dialog.checks["removeMissing"].click()
    else:
        dialog.checks["sprites"].click()
    original = dialog.snapshot()
    dialog.submit.click()
    templates = window.tasks.templates
    templates.save_template(dict(original, jobId="123", addTime=TIME))
    templates.load("local")
    templates.listing.setCurrentItem(templates.listing.topLevelItem(0))
    templates.create_button.click()
    assert window.tasks.drafts.currentItem().task == original
    editor = open_dialog(None)
    assert editor.snapshot() == original
    editor.reject()


def test_task_templates(qtbot, task_window, monkeypatch):
    window, _, open_dialog = task_window
    tasks = window.tasks
    templates = tasks.templates
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    window.show()
    assert templates.windowTitle() == "Task Templates"
    dialog = open_dialog(0)
    assert window.dockWidgetArea(templates) == Qt.DockWidgetArea.RightDockWidgetArea
    assert templates.listing.headerItem().text(0) == "Task"
    assert templates.create_button.y() > templates.listing.geometry().bottom()
    templates.close()
    assert templates.isHidden()
    templates.toggleViewAction().trigger()
    assert templates.isVisible()
    assert not templates.grab().isNull()
    dialog.scope.setCurrentIndex(1)
    dialog.path.setText("/media/subfolder")
    dialog.add_path()
    dialog.time_mode.setCurrentIndex(1)
    original = dialog.snapshot()
    dialog.submit.click()
    monkeypatch.setattr(tasks.menu, "popup", Mock())
    monkeypatch.setattr(templates.menu, "popup", Mock())
    tasks.task_menu(tasks.drafts.visualItemRect(tasks.drafts.currentItem()).center())
    tasks.menu.actions()[-1].trigger()
    listing = templates.listing
    assert window.focusWidget() == listing
    item = listing.currentItem()
    name = f"Scan library - {date.today()}"
    assert item.text(0) == name
    assert item.template == dict(original, name=name)
    listing.itemDoubleClicked.emit(item, 0)
    editor = next(d for d in window.findChildren(TaskDialog) if d.isVisible())
    qtbot.waitUntil(editor.isEnabled)
    assert editor.snapshot() == item.template
    editor.template_name.setText("Recent scans")
    editor.time_mode.setCurrentIndex(editor.time_mode.findData(2))
    editor.duration.setValue(5)
    editor.checks["rescan"].click()
    editor.submit.click()
    templates.load("other")
    assert listing.topLevelItemCount() == 0
    templates.load("local")
    assert listing.topLevelItem(0).text(0) == "Recent scans"
    window.tabs.setCurrentWidget(window.queue_page)
    assert listing.isVisibleTo(window)
    templates.template_menu(listing.visualItemRect(listing.topLevelItem(0)).center())
    create, edit, delete = templates.menu.actions()
    edit.trigger()
    editor = next(d for d in window.findChildren(TaskDialog) if d.isVisible())
    qtbot.waitUntil(editor.isEnabled)
    assert editor.duration.value() == 5
    editor.reject()
    create.trigger()
    assert window.tabs.currentWidget() == tasks
    assert window.focusWidget() == tasks.drafts
    assert tasks.drafts.selectedItems() == [tasks.drafts.topLevelItem(1)]
    assert tasks.drafts.topLevelItem(0).task == original
    draft = tasks.drafts.currentItem().task
    assert draft["paths"] == original["paths"]
    assert task_options(draft)["filter"] == {"minModTime": "<300m"}
    assert draft["checks"]["rescan"] != original["checks"]["rescan"]
    assert "name" not in draft
    templates.save_template(dict(original, jobId="123", addTime=TIME))
    assert "jobId" not in listing.currentItem().template
    assert "addTime" not in listing.currentItem().template
    templates.save_template(original)
    assert listing.currentItem().text(0) == f"{name} 2"
    listing.selectAll()
    templates.template_menu(listing.visualItemRect(listing.topLevelItem(0)).center())
    assert not create.isEnabled() and not edit.isEnabled()
    confirm = Mock(
        side_effect=[QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes]
    )
    monkeypatch.setattr(QMessageBox, "question", confirm)
    templates.delete_button.click()
    assert listing.topLevelItemCount() == 3
    delete.trigger()
    assert listing.topLevelItemCount() == 0
    templates.load("local")
    assert listing.topLevelItemCount() == 0
    assert tasks.drafts.topLevelItemCount() == 2


def test_delete_saved_job(qtbot, task_window, monkeypatch):
    window, requests, open_dialog = task_window
    tasks = window.tasks
    open_dialog(1).submit.click()
    tasks.queue_button.click()
    qtbot.waitUntil(window.poll.isActive)
    window.tabs.setCurrentWidget(tasks)
    tasks.show_server.click()
    tasks.drafts.setCurrentItem(tasks.drafts.topLevelItem(0))
    before = requests.copy()
    confirm = Mock(return_value=QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(QMessageBox, "question", confirm)
    tasks.delete_button.click()
    assert "local settings" in confirm.call_args.args[2]
    assert not tasks.sent
    assert tasks.drafts.topLevelItemCount() == 0
    assert requests == before


def test_duplicate_saved_job(qtbot, task_window):
    window, requests, open_dialog = task_window
    tasks = window.tasks
    dialog = open_dialog(1)
    dialog.checks["removeMissing"].click()
    dialog.checks["ignoreZipFileContents"].click()
    dialog.scope.setCurrentIndex(1)
    dialog.check_path("/media")
    expected = dialog.snapshot()
    dialog.submit.click()
    tasks.queue_button.click()
    qtbot.waitUntil(window.poll.isActive)
    tasks.show_server.setChecked(True)
    item = next(row for row in window.rows() if row.text(0) == "11")
    window.queue.setCurrentItem(item)
    before = requests.copy()
    window.duplicate.click()
    assert window.tabs.currentWidget() == tasks
    assert requests == before
    assert tasks.drafts.topLevelItemCount() == 2
    draft = tasks.drafts.topLevelItem(1)
    assert tasks.drafts.selectedItems() == [draft]
    assert tasks.queue_button.isEnabled()
    key = draft.data(0, Qt.ItemDataRole.UserRole)
    assert json.loads(tasks.settings.value(f"{tasks.group}/{key}")) == expected
    assert tasks.config_for(item.job) == expected | {"jobId": "11", "addTime": TIME}
    assert open_dialog(None).snapshot() == expected


@pytest.mark.parametrize("title", api.TASKS)
def test_duplicate_submitted_task(qtbot, task_window, title):
    window, requests, _ = task_window
    tasks = window.tasks
    window.tabs.setCurrentWidget(tasks)
    tasks.buttons[title].click()
    tasks.queue_button.click()
    qtbot.waitUntil(window.poll.isActive)
    window.switch()
    qtbot.waitUntil(window.poll.isActive)
    uid = "14" if title == "Optimize database" else "15"
    window.queue.setCurrentItem(
        next(row for row in window.rows() if row.text(0) == uid)
    )
    window.duplicate.click()
    assert window.tabs.currentWidget() == tasks
    assert tasks.drafts.currentItem().text(0) == title
    assert not any(r[2] == api.STOP for r in requests)


@pytest.mark.parametrize(
    ("description", "title"),
    [
        ("Scanning...", "Scan library"),
        ("Cleaning...", "Clean library"),
        ("Cleaning generated files...", "Clean generated files"),
        ("Optimising database...", "Optimize database"),
    ],
)
def test_duplicate_default_task(task_window, description, title):
    window, requests, open_dialog = task_window
    tasks = window.tasks
    window.show_queue([job("21", "FINISHED") | {"description": description}])
    window.queue.setCurrentItem(window.queue.topLevelItem(0))
    before = requests.copy()
    window.duplicate.click()
    assert window.tabs.currentWidget() == tasks
    assert requests == before
    assert tasks.drafts.selectedItems() == [tasks.drafts.currentItem()]
    assert tasks.drafts.currentItem().text(0) == title
    if title == "Optimize database":
        assert tasks.queue_button.isEnabled()
        return
    dialog = open_dialog(None)
    draft = dialog.snapshot()
    if title == "Scan library":
        assert draft["checks"] == DEFAULTS
        assert draft["paths"] == []
        assert draft["time"]["mode"] == 0
    elif title == "Clean library":
        assert draft["checks"] == {"ignoreZipFileContents": False, "dryRun": False}
        assert draft["paths"] == []
    else:
        assert not any(draft["checks"].values())
        assert not tasks.queue_button.isEnabled()
        dialog.checks["sprites"].click()
        dialog.submit.click()
        assert tasks.queue_button.isEnabled()


def test_duplicate_selection(task_window):
    window, _, _ = task_window
    assert not window.duplicate.isEnabled()
    window.queue.selectAll()
    assert not window.duplicate.isEnabled()
    window.show_queue([job("21", "READY") | {"description": "Generating..."}])
    window.queue.setCurrentItem(window.queue.topLevelItem(0))
    assert not window.duplicate.isEnabled()


def test_instance_task_drafts(qtbot, task_window):
    window, requests, _ = task_window
    drafts = window.tasks.drafts
    window.tabs.setCurrentWidget(window.tasks)
    assert not window.tasks.queue_button.isEnabled()
    for title, query in api.TASKS.items():
        window.tabs.setCurrentWidget(window.tasks)
        window.tasks.buttons[title].click()
        assert drafts.topLevelItemCount() == 1
        assert drafts.currentItem().text(0) == title
        assert not window.tasks.edit_button.isEnabled()
        assert not any(r[2] == query for r in requests)
        window.tasks.queue_button.click()
        qtbot.waitUntil(window.poll.isActive)
        assert drafts.topLevelItemCount() == 0
        assert [r[3] for r in requests if r[2] == query] == [{}]


def test_server_jobs(qtbot, task_window):
    window, requests, open_dialog = task_window
    tasks = window.tasks
    dialog = open_dialog(1)
    dialog.checks["removeMissing"].click()
    dialog.checks["ignoreZipFileContents"].click()
    dialog.scope.setCurrentIndex(1)
    dialog.check_path("/media")
    dialog.submit.click()
    tasks.queue_button.click()
    qtbot.waitUntil(window.poll.isActive)
    assert tasks.drafts.topLevelItemCount() == 0
    assert not tasks.show_server.isChecked()
    window.switch()
    qtbot.waitUntil(window.poll.isActive)
    item = next(row for row in window.rows() if row.text(0) == "11")
    window.queue.setCurrentItem(item)
    properties = window.details.properties

    def settings_rows():
        return {
            properties.topLevelItem(i).text(0): properties.topLevelItem(i).text(1)
            for i in range(properties.topLevelItemCount())
        }

    expected = {
        "Path": "/media",
        "Remove library entries for missing files": "No",
        "Ignore ZIP file contents": "Yes",
    }
    assert expected.items() <= settings_rows().items()

    def check_details():
        shown = next(d for d in window.findChildren(TaskDialog) if d.isVisible())
        assert shown.windowTitle() == "Clean library"
        details = shown.findChild(QTreeWidget)
        rows = {
            details.topLevelItem(i).text(0): details.topLevelItem(i).text(1)
            for i in range(details.topLevelItemCount())
        }
        assert rows == {"Job ID": "11", **expected}
        shown.reject()

    window.show_queue(
        [
            row.job | {"addTime": "2026-12-18T10:00:00Z"} if row is item else row.job
            for row in window.rows()
        ]
    )
    assert settings_rows()["ID"] == "11"
    assert expected.keys().isdisjoint(settings_rows())
    window.tabs.setCurrentWidget(tasks)
    assert not settings_rows()
    tasks.show_server.click()
    assert tasks.drafts.topLevelItemCount() == 1
    sent = tasks.drafts.topLevelItem(0)
    assert sent.text(2) == "11"
    tasks.drafts.setCurrentItem(sent)
    assert settings_rows() == {"Task": "Clean library", "Job ID": "11", **expected}
    window.tabs.setCurrentWidget(window.queue_page)
    assert settings_rows()["ID"] == "11"
    window.tabs.setCurrentWidget(tasks)
    assert settings_rows() == {"Task": "Clean library", "Job ID": "11", **expected}
    assert not tasks.queue_button.isEnabled()
    tasks.edit_button.click()
    check_details()
    tasks.buttons["Generate covers"].click()
    assert tasks.drafts.topLevelItemCount() == 2
    assert settings_rows() == {"Task": "Generate covers"}
    tasks.drafts.clearSelection()
    assert not settings_rows()
    tasks.show_server.click()
    assert tasks.drafts.topLevelItemCount() == 1
    assert tasks.drafts.topLevelItem(0).text(0) == "Generate covers"
    assert sum(r[2] == api.CLEAN for r in requests) == 1


def test_scan_draft(qtbot, task_window):
    window, requests, open_dialog = task_window
    tasks = window.tasks
    dialog = open_dialog(0)
    dialog.scope.setCurrentIndex(1)
    dialog.path.setText("/media/subfolder")
    dialog.add_path()
    dialog.time_mode.setCurrentIndex(2)
    dialog.duration.setValue(3)
    dialog.units.setCurrentIndex(2)
    dialog.checks["rescan"].click()
    expected = task_options(dialog.snapshot())
    assert dialog.submit.text() == "Save"
    dialog.submit.click()
    assert tasks.drafts.topLevelItemCount() == 1
    assert tasks.drafts.columnCount() == 2
    assert tasks.drafts.headerItem().text(0) == "Task"
    assert tasks.drafts.headerItem().text(1) == "Paths"
    assert tasks.drafts.currentItem().text(1) == "/media/subfolder"
    properties = window.details.properties
    assert properties.topLevelItem(1).text(1) == "/media/subfolder"
    assert properties.topLevelItem(2).text(1) == "3 days"
    assert not any(query == api.SCAN for _, _, query, _ in requests)
    tasks.load("other")
    assert tasks.drafts.topLevelItemCount() == 0
    tasks.load("local")
    tasks.drafts.setCurrentItem(tasks.drafts.topLevelItem(0))
    dialog = open_dialog(None)
    assert task_options(dialog.snapshot()) == expected
    assert dialog.units.currentText() == "Days"
    dialog.time_mode.setCurrentIndex(1)
    updated = task_options(dialog.snapshot())
    dialog.submit.click()
    assert tasks.drafts.topLevelItemCount() == 1
    tasks.drafts.setCurrentItem(tasks.drafts.topLevelItem(0))
    dialog = open_dialog(None)
    assert task_options(dialog.snapshot()) == updated
    dialog.reject()
    tasks.queue_button.click()
    qtbot.waitUntil(window.poll.isActive)
    assert requests[-2][2:] == (api.SCAN, {"input": updated})
    assert window.tabs.currentWidget() == window.queue_page
    assert tasks.drafts.topLevelItemCount() == 0


def test_cleanup_draft(task_window, monkeypatch):
    window, requests, open_dialog = task_window
    dialog = open_dialog(2)
    dialog.checks["sprites"].click()
    assert not dialog.checks["dryRun"].isChecked()
    confirmations = []

    def decline(*args):
        confirmations.append(args[2])
        return QMessageBox.StandardButton.No

    monkeypatch.setattr(QMessageBox, "question", decline)
    dialog.submit.click()
    assert not confirmations
    drafts = window.tasks.drafts
    drafts.setCurrentItem(drafts.topLevelItem(0))
    dialog = open_dialog(None)
    assert dialog.checks["sprites"].isChecked()
    dialog.submit.click()
    window.tasks.queue_button.click()
    assert confirmations == ["Delete orphaned generated files?"]
    assert drafts.topLevelItemCount() == 1
    assert not any(query == api.CLEAN_GENERATED for _, _, query, _ in requests)


def test_folder_summary():
    assert folder_summary(0, 20) == "(0 items, modified just now)"
    assert folder_summary(1, 60) == "(1 item, modified 1 minute ago)"
    assert folder_summary(2, 120) == "(2 items, modified 2 minutes ago)"
    assert folder_summary(3, 86400) == "(3 items, modified 1 day ago)"
    assert folder_summary(4, 14 * 86400) == "(4 items, modified 2 weeks ago)"
    assert folder_summary(5, 90 * 86400) == "(5 items, modified 3 months ago)"


@pytest.mark.parametrize("index", [0, 1])
def test_folder_details(qtbot, task_window, index):
    _, requests, open_dialog = task_window
    dialog = open_dialog(index)
    dialog.scope.setCurrentIndex(1)
    root = dialog.paths["/media"]
    qtbot.waitUntil(lambda: bool(root.text(1)))
    assert root.text(1) == "(4 items, modified 2 hours ago)"
    assert root.foreground(1) != root.foreground(0)
    assert dialog.paths["/other"].text(1) == "(0 items, modified 2 hours ago)"
    assert requests[-1][2:] == api.folder_details(["/media", "/other"])
    root.setExpanded(True)
    qtbot.waitUntil(lambda: root.childCount() == 1 and bool(root.child(0).text(1)))
    assert root.child(0).text(1) == "(0 items, modified 2 hours ago)"
    dialog.path.setText("/new")
    dialog.add_path()
    qtbot.waitUntil(lambda: dialog.paths["/new"].text(1) == "(not indexed)")
    assert task_options(dialog.snapshot())["paths"] == ["/new"]
    dialog.reject()


@pytest.mark.parametrize("index", [0, 1])
def test_select_favorites(qtbot, task_window, index):
    window, _, open_dialog = task_window
    favorites = ["/media", "/media/subfolder"]
    window.settings.setValue("instances/local/favoritePaths", favorites)
    dialog = open_dialog(index)
    dialog.scope.setCurrentIndex(1)
    dialog.check_path("/other")
    dialog.select_favorites.click()
    assert set(dialog.selected_paths()) == {*favorites, "/other"}
    root = dialog.paths["/media"]
    root.setExpanded(True)
    qtbot.waitUntil(lambda: root.childCount() == 1)
    assert root.child(0).checkState(0) == Qt.CheckState.Checked
    assert dialog.tree.topLevelItemCount() == 2
    dialog.reject()


@pytest.mark.parametrize("index", [0, 1])
def test_modified_favorites(qtbot, task_window, index):
    window, _, open_dialog = task_window
    window.settings.setValue(
        "instances/local/favoritePaths", ["/media", "/media/subfolder", "/new"]
    )
    dialog = open_dialog(index)
    dialog.scope.setCurrentIndex(1)
    assert dialog.modified_scope.currentText() == "Visible Paths"
    dialog.modified_unit.setCurrentText("Hours ago")
    dialog.modified_scope.setCurrentText("Favourite Paths")
    assert not dialog.select_modified.isEnabled()
    qtbot.waitUntil(dialog.select_modified.isEnabled)
    dialog.folder_stats["/media"] = (1, datetime.now(UTC) - timedelta(days=2))
    dialog.update_ages()
    dialog.select_modified.click()
    assert dialog.selected_paths() == ["/media/subfolder"]
    root = dialog.paths["/media"]
    root.setExpanded(True)
    qtbot.waitUntil(lambda: root.childCount() == 1)
    root.setExpanded(False)
    dialog.check_path("/other")
    dialog.deselect_modified.click()
    assert dialog.selected_paths() == ["/other"]
    dialog.modified_scope.setCurrentText("Visible Paths")
    dialog.select_modified.click()
    assert dialog.selected_paths() == ["/other"]
    dialog.reject()


@pytest.mark.parametrize("index", [0, 1])
def test_modified_paths(qtbot, task_window, index):
    _, _, open_dialog = task_window
    dialog = open_dialog(index)
    dialog.scope.setCurrentIndex(1)
    assert not dialog.select_favorites.isEnabled()
    root = dialog.paths["/media"]
    root.setExpanded(True)
    dialog.check_path("/new")
    qtbot.waitUntil(
        lambda: (
            len(dialog.folder_stats) == 3
            and dialog.paths["/new"].text(1) == "(not indexed)"
        )
    )
    dialog.modified_unit.setCurrentText("Hours ago")
    root.setExpanded(False)
    dialog.select_modified.click()
    assert set(dialog.selected_paths()) == {"/new", "/media", "/other"}
    root.setExpanded(True)
    dialog.select_modified.click()
    root.setExpanded(False)
    dialog.deselect_modified.click()
    assert set(dialog.selected_paths()) == {"/new", "/media/subfolder"}
    root.setExpanded(True)
    dialog.deselect_modified.click()
    assert dialog.selected_paths() == ["/new"]
    dialog.paths["/new"].setCheckState(0, Qt.CheckState.Unchecked)
    for label, seconds in [
        ("Minutes ago", 10),
        ("Minutes ago", 1200),
        ("Hours ago", 7200),
        ("Days ago", 86400),
        ("Weeks ago", 604800),
        ("Months ago", 2592000),
    ]:
        dialog.folder_stats["/media"] = (
            1,
            datetime.now(UTC) - timedelta(seconds=seconds),
        )
        dialog.update_ages()
        dialog.modified_unit.setCurrentText(label)
        dialog.select_modified.click()
        assert "/media" in dialog.selected_paths()
        assert ("/other" in dialog.selected_paths()) == (label == "Hours ago")
        assert dialog.submit.isEnabled()
        dialog.deselect_modified.click()
        assert not dialog.submit.isEnabled()
    dialog.reject()
    dialog = open_dialog(index)
    assert dialog.modified_unit.currentText() == "Months ago"
    qtbot.waitUntil(lambda: len(dialog.folder_stats) == 3)
    dialog.reject()


def test_scan_options(qtbot, task_window):
    window, requests, open_dialog = task_window
    dialog = open_dialog(0)
    assert requests[-1][2] == api.SCAN_SETTINGS
    assert task_options(dialog.snapshot()) == DEFAULTS
    dialog.checks["rescan"].click()
    dialog.time_mode.setCurrentIndex(1)
    assert task_options(dialog.snapshot())["filter"]["minModTime"].endswith("Z")
    dialog.time_mode.setCurrentIndex(2)
    dialog.duration.setValue(3)
    dialog.units.setCurrentIndex(2)
    dialog.scope.setCurrentIndex(1)
    assert not dialog.submit.isEnabled()
    root = dialog.tree.topLevelItem(0)
    root.setExpanded(True)
    qtbot.waitUntil(lambda: root.childCount() == 1)
    assert (api.DIRECTORY, {"path": "/media"}) in [r[2:] for r in requests]
    root.child(0).setCheckState(0, Qt.CheckState.Checked)
    dialog.path.setText("/other/manual")
    qtbot.keyClick(dialog.path, Qt.Key.Key_Return)
    assert dialog.isVisible()
    assert dialog.selected_paths() == ["/media/subfolder", "/other/manual"]
    dialog.submit.click()
    window.tasks.queue_button.click()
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
    assert task_options(dialog.snapshot()) == {
        "dryRun": False,
        "ignoreZipFileContents": False,
    }
    assert dialog.checks["removeMissing"].isChecked()
    dialog.checks["removeMissing"].click()
    dialog.scope.setCurrentIndex(1)
    assert not dialog.submit.isEnabled()
    dialog.tree.topLevelItem(1).setCheckState(0, Qt.CheckState.Checked)
    dialog.checks["ignoreZipFileContents"].click()
    dialog.submit.click()
    window.tasks.queue_button.click()
    qtbot.waitUntil(window.poll.isActive)
    assert requests[-2][2:] == (
        api.CLEAN,
        {"input": {"dryRun": True, "ignoreZipFileContents": True, "paths": ["/other"]}},
    )
    queued = requests[-2][3]["input"]
    dialog = open_dialog(1)
    assert task_options(dialog.snapshot()) == queued
    assert not dialog.checks["removeMissing"].isChecked()
    dialog.checks["removeMissing"].click()
    dialog.submit.click()
    confirmations = []
    monkeypatch.setattr(
        QMessageBox, "question", lambda *args: confirmations.append(args)
    )
    window.tasks.queue_button.click()
    assert not confirmations
    qtbot.waitUntil(window.poll.isActive)
    assert requests[-2][2:] == (api.CLEAN, {"input": {**queued, "dryRun": False}})

    dialog = open_dialog(2)
    assert not dialog.submit.isEnabled()
    for field in GENERATED_OPTIONS:
        dialog.checks[field].click()
    assert not dialog.checks["dryRun"].isChecked()
    dialog.submit.click()
    monkeypatch.setattr(
        QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes
    )
    window.tasks.queue_button.click()
    qtbot.waitUntil(window.poll.isActive)
    assert requests[-2][2:] == (
        api.CLEAN_GENERATED,
        {"input": {**dict.fromkeys(GENERATED_OPTIONS, True), "dryRun": False}},
    )


@pytest.mark.parametrize("index", [0, 1, 2])
def test_compact_task_dialog(qtbot, task_window, index):
    _, _, open_dialog = task_window
    dialog = open_dialog(index)
    dialog.resize(840, 760)
    qtbot.waitUntil(lambda: dialog.height() == dialog.sizeHint().height())
    assert all(
        check.width() >= check.sizeHint().width() for check in dialog.checks.values()
    )
    if index != 2:
        dialog.scope.setCurrentIndex(1)
        qtbot.waitUntil(lambda: "/media" in dialog.folder_stats)
        assert dialog.tree.isVisible()
        height = dialog.tree.height()
        dialog.resize(dialog.width(), dialog.height() + 100)
        qtbot.waitUntil(lambda: dialog.tree.height() == height + 100)
        dialog.scope.setCurrentIndex(0)
        qtbot.waitUntil(lambda: dialog.height() == dialog.sizeHint().height())
    dialog.reject()


def test_remember_task_form(qtbot, task_window, settings, server):
    window, _, open_dialog = task_window
    dialog = open_dialog(0)
    dialog.scope.setCurrentIndex(1)
    dialog.paths["/media"].setExpanded(True)
    qtbot.waitUntil(lambda: "/media/subfolder" in dialog.paths)
    dialog.check_path("/media/subfolder")
    dialog.path.setText("/unfinished")
    dialog.checks["rescan"].click()
    dialog.time_mode.setCurrentIndex(2)
    dialog.duration.setValue(7)
    dialog.units.setCurrentIndex(2)
    dialog.resize(750, 650)
    expected = dialog.form_state()
    size = dialog.size()
    dialog.reject()
    assert window.tasks.drafts.topLevelItemCount() == 0
    dialog = open_dialog(0)
    qtbot.waitUntil(lambda: dialog.paths["/media"].childCount() == 1)
    assert dialog.paths["/media/subfolder"].parent() == dialog.paths["/media"]
    assert dialog.form_state() == expected
    assert dialog.size() == size
    dialog.submit.click()
    dialog = open_dialog(0)
    dialog.checks["rescan"].click()
    dialog.reject()
    drafts = window.tasks.drafts
    drafts.setCurrentItem(drafts.topLevelItem(0))
    dialog = open_dialog(None)
    assert dialog.checks["rescan"].isChecked()
    dialog.reject()
    window.close()
    reopened = Window(QSettings(settings.fileName(), QSettings.Format.IniFormat))
    qtbot.addWidget(reopened)
    reopened.tasks.buttons["Scan library"].click()
    dialog = reopened.findChild(TaskDialog)
    qtbot.waitUntil(dialog.isEnabled)
    qtbot.waitUntil(lambda: dialog.paths["/media"].childCount() == 1)
    expected["checks"]["rescan"] = False
    assert dialog.form_state() == expected
    dialog.reject()
    profiles.save_instance(reopened.settings, "second", server[0], "")
    reopened.load_instances()
    reopened.tasks.buttons["Scan library"].click()
    dialog = next(d for d in reopened.findChildren(TaskDialog) if d.isVisible())
    qtbot.waitUntil(dialog.isEnabled)
    assert task_options(dialog.snapshot()) == DEFAULTS
    dialog.reject()


def test_remember_cleanup(task_window):
    _, _, open_dialog = task_window
    dialog = open_dialog(1)
    dialog.scope.setCurrentIndex(1)
    dialog.reject()
    dialog = open_dialog(1)
    assert dialog.scope.currentIndex() == 1
    assert not dialog.submit.isEnabled()
    dialog.reject()
    dialog = open_dialog(2)
    dialog.checks["dryRun"].click()
    dialog.checks["sprites"].click()
    dialog.submit.click()
    dialog = open_dialog(2)
    assert dialog.checks["dryRun"].isChecked()
    assert dialog.checks["sprites"].isChecked()
    dialog.reject()


def test_dismiss_scan(task_window):
    _, requests, open_dialog = task_window
    dialog = open_dialog(0)
    dialog.reject()
    assert sorted(r[2] for r in requests) == sorted(
        [api.QUEUE, api.SETTINGS, api.LOGS, api.SCAN_SETTINGS]
    )


def test_mapping_validation(qtbot, settings, server, tmp_path):
    profiles.save_instance(settings, "local", server[0], "")
    media = tmp_path / "media"
    (media / "Subfolder" / "nested").mkdir(parents=True)
    (media / "$RECYCLE.BIN").mkdir()
    (media / "System Volume Information").mkdir()
    (media / ".hidden").mkdir()
    (media / "file.jpg").touch()
    settings.setValue(
        "instances/local/pathMappings", {"/media": str(media), "/other": str(tmp_path)}
    )
    window = Window(settings)
    qtbot.addWidget(window)
    page = window.paths
    mappings = page.mappings
    table = mappings.table
    assert not window.history.mappings and not window.dates.mappings
    assert table.topLevelItem(0).text(2) == ""
    assert table.isSortingEnabled()
    header = table.header()
    assert header.sectionsMovable() and header.isFirstSectionMovable()
    header.moveSection(2, 0)
    header.resizeSection(2, 90)
    assert header.visualIndex(2) == 0 and header.sectionSize(2) == 90
    table.sortItems(0, Qt.SortOrder.DescendingOrder)
    qtbot.waitUntil(lambda: not mappings.pending)
    assert table.topLevelItem(0).text(0) == "/other"
    assert table.topLevelItem(0).text(2) == "✗"
    assert table.topLevelItem(1).text(2) == "✓"
    assert (
        set(window.history.mappings)
        == set(window.dates.mappings)
        == {folder_path("/media")}
    )
    window.paths_action.trigger()
    qtbot.waitUntil(lambda: "/media" in page.local_stats)
    (media / "wrong").mkdir()
    window.refresh_current()
    qtbot.waitUntil(lambda: not mappings.pending)
    assert table.topLevelItem(1).text(2) == "✗"
    window.clear_cache()
    assert not window.history.mappings and not window.dates.mappings
    assert table.topLevelItemCount() == 2


def test_path_mappings(qtbot, settings, server, monkeypatch, tmp_path):
    (tmp_path / "deep").mkdir()
    profiles.save_instance(settings, "local", server[0], "")
    window = Window(settings)
    qtbot.addWidget(window)
    page = window.paths
    window.paths_action.trigger()
    mappings = page.mappings
    table = mappings.table
    qtbot.waitUntil(mappings.add_button.isEnabled)
    assert not mappings.remove_button.isEnabled()
    monkeypatch.setattr(mappings.menu, "popup", Mock())
    mappings.context_menu(QPoint(1, 1))
    assert mappings.add_action.isEnabled() and not mappings.remove_action.isEnabled()
    mappings.add_action.trigger()
    dialog = page.findChild(PathMappingDialog)
    root = dialog.tree.topLevelItem(0)
    root.setExpanded(True)
    qtbot.waitUntil(lambda: root.childCount() == 1)
    dialog.tree.setCurrentItem(root.child(0))
    picker = Mock(side_effect=["", str(tmp_path), ""])
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", picker)
    dialog.browse.click()
    assert not dialog.save.isEnabled()
    dialog.browse.click()
    dialog.browse.click()
    assert dialog.local.text() == str(tmp_path)
    dialog.save.click()
    assert table.topLevelItemCount() == 1
    assert table.topLevelItem(0).text(0) == "/media/subfolder"
    assert table.topLevelItem(0).text(1) == str(tmp_path)
    qtbot.waitUntil(lambda: not mappings.pending)
    assert table.topLevelItem(0).text(2) == "✓"
    assert folder_path("/media/subfolder") in window.dates.mappings
    mappings.context_menu(table.visualItemRect(table.topLevelItem(0)).center())
    assert [a.data() for a in mappings.path_actions.copy.actions()] == [
        "/media/subfolder",
        str(tmp_path),
    ]
    assert mappings.path_actions.open.isVisible()
    reopened = QSettings(settings.fileName(), QSettings.Format.IniFormat)
    assert reopened.value("instances/local/pathMappings") == {
        "/media/subfolder": str(tmp_path)
    }
    mappings.add_button.click()
    dialog = next(d for d in page.findChildren(PathMappingDialog) if d.isVisible())
    assert not dialog.tree.selectedItems()
    root = dialog.tree.topLevelItem(0)
    root.setExpanded(True)
    qtbot.waitUntil(lambda: root.childCount() == 1)
    dialog.tree.setCurrentItem(root.child(0))
    dialog.local.setText(str(tmp_path / "deep"))
    dialog.save.click()
    assert table.topLevelItemCount() == 1
    assert table.topLevelItem(0).text(1) == str(tmp_path / "deep")
    assert not window.dates.mappings
    qtbot.waitUntil(lambda: not mappings.pending)
    assert table.topLevelItem(0).text(2) == "✗"
    profiles.save_instance(settings, "second", server[0], "")
    window.load_instances()
    qtbot.waitUntil(mappings.add_button.isEnabled)
    assert table.topLevelItemCount() == 0
    mappings.add_button.click()
    next(d for d in page.findChildren(PathMappingDialog) if d.isVisible()).reject()
    assert table.topLevelItemCount() == 0
    window.instances.setCurrentIndex(window.instances.findData("local"))
    qtbot.waitUntil(mappings.add_button.isEnabled)
    assert table.topLevelItem(0).text(1) == str(tmp_path / "deep")
    mappings.context_menu(table.visualItemRect(table.topLevelItem(0)).center())
    assert mappings.remove_action.isEnabled()
    mappings.remove_action.trigger()
    assert table.topLevelItemCount() == 0
    assert not mappings.remove_button.isEnabled()
    window.refresh_current()
    qtbot.waitUntil(mappings.add_button.isEnabled)
    assert table.topLevelItemCount() == 0


def test_shared_modified_dates(qtbot, task_window, tmp_path, monkeypatch):
    window, requests, open_dialog = task_window
    root = tmp_path / "local"
    child = root / "subfolder"
    child.mkdir(parents=True)
    (child / "deep").mkdir()
    now = datetime.now(UTC)

    def write(path, age):
        path.touch()
        stamp = (now - age).timestamp()
        os.utime(path, (stamp, stamp))

    write(root / "recent.jpg", timedelta(minutes=4))
    write(root / "older.mp4", timedelta(days=5))
    write(child / "movie.mp4", timedelta(weeks=2))
    window.settings.setValue(
        "instances/local/pathMappings",
        {"/media": str(root), "/other": str(tmp_path / "offline")},
    )
    window.paths.mappings.load("local")
    qtbot.waitUntil(lambda: not window.paths.mappings.pending)
    read = Mock(wraps=windows_files.iter_directory)
    monkeypatch.setattr(windows_files, "iter_directory", read)
    clock = Mock(return_value=100)
    monkeypatch.setattr(dates, "time", clock)
    monkeypatch.setattr(date_store, "time", clock)
    page = window.paths
    window.paths_action.trigger()
    qtbot.waitUntil(lambda: len(page.folder_stats) == 2)
    item = page.paths["/media"]
    assert item.text(2) == "(3 items, modified 4 minutes ago)"
    assert page.paths["/other"].text(2) == "(0 items, modified 2 hours ago)"
    item.setExpanded(True)
    qtbot.waitUntil(lambda: "/media/subfolder" in page.local_stats)
    page.path_filter.setCurrentText("Modified Minutes Ago")
    qtbot.waitUntil(lambda: page.folder_times is not None)
    assert not item.isHidden() and item.child(0).isHidden()
    page.path_filter.setCurrentText("Modified Days Ago")
    assert not item.isHidden() and item.child(0).isHidden()
    page.path_filter.setCurrentText("Modified Weeks Ago")
    assert not item.child(0).isHidden() and not page.paths["/other"].isHidden()
    assert read.call_count == 3
    window.settings.setValue("instances/local/favoritePaths", ["/media/subfolder"])
    for index in (0, 1):
        dialog = open_dialog(index)
        dialog.scope.setCurrentIndex(1)
        qtbot.waitUntil(dialog.select_modified.isEnabled)
        for label in ("Minutes ago", "Days ago"):
            dialog.modified_unit.setCurrentText(label)
            dialog.select_modified.click()
            assert dialog.selected_paths() == ["/media"]
            dialog.deselect_modified.click()
            assert not dialog.selected_paths()
        dialog.modified_unit.setCurrentText("Hours ago")
        dialog.select_modified.click()
        assert dialog.selected_paths() == ["/other"]
        dialog.deselect_modified.click()
        dialog.modified_scope.setCurrentText("Favourite Paths")
        qtbot.waitUntil(dialog.select_modified.isEnabled)
        dialog.modified_unit.setCurrentText("Weeks ago")
        dialog.select_modified.click()
        assert dialog.selected_paths() == ["/media/subfolder"]
        dialog.deselect_modified.click()
        assert not dialog.selected_paths()
        dialog.reject()
    window.tasks.buttons["Smart Scan Library"].click()
    smart = window.findChild(SmartTaskDialog)
    smart.start.setDate(QDate.currentDate().addDays(-6))
    smart.end.setDate(QDate.currentDate().addDays(-4))
    smart.submit.click()
    qtbot.waitUntil(lambda: window.tasks.drafts.topLevelItemCount() == 1)
    assert window.tasks.drafts.currentItem().task["paths"] == ["/media"]
    assert read.call_count == 3
    assert sum(r[2] == api.FOLDER_TIMES for r in requests) == 1
    assert sum(r[2].startswith("query FolderDetails") for r in requests) == 2
    write(child / "brand new.jpg", timedelta(minutes=8))
    clock.return_value += dates.TTL + 1
    window.paths_action.trigger()
    qtbot.waitUntil(lambda: "8 minutes ago" in item.child(0).text(2))
    qtbot.waitUntil(lambda: page.folder_times is not None)
    assert read.call_count == 6
    assert sum(r[2] == api.FOLDER_TIMES for r in requests) == 2
    window.refresh_current()
    qtbot.waitUntil(lambda: "/media" in page.local_stats)
    assert read.call_count == 6
    mappings = page.mappings
    mappings.table.setCurrentItem(
        mappings.table.findItems("/media", Qt.MatchFlag.MatchExactly)[0]
    )
    mappings.remove_button.click()
    qtbot.waitUntil(lambda: "/media" not in page.local_stats)
    assert "2 hours ago" in page.paths["/media"].text(2)


def test_date_cache_isolation(settings):
    url = "http://localhost"
    first = date_store.DateStore(settings, "one", url, {})
    second = date_store.DateStore(settings, "two", url, {})
    rows = [("/media", dates.time() + dates.TTL, [1, 2, None], None)]
    first.write("details", rows)
    assert not list(second.read("details"))
    second.write("details", rows)
    first.clear()
    first.write("details", rows)
    assert not list(first.read("details"))
    assert list(second.read("details")) == rows
    changed = date_store.DateStore(settings, "two", url, {"/media": "C:/Media"})
    assert not list(changed.read("details"))


def test_date_cache_across_launches(
    qtbot, settings, server, tmp_path, monkeypatch, directories
):
    directories["/media"] = ["/media/empty"]
    url, requests = server
    profiles.save_instance(settings, "local", url, "")
    root = tmp_path / "library"
    child = root / "empty"
    child.mkdir(parents=True)
    media = root / "photo.png"
    media.touch()
    settings.setValue("instances/local/pathMappings", {"/media": str(root)})
    settings.sync()
    read = Mock(wraps=windows_files.iter_directory)
    monkeypatch.setattr(windows_files, "iter_directory", read)
    clock = Mock(return_value=100)
    monkeypatch.setattr(dates, "time", clock)
    monkeypatch.setattr(date_store, "time", clock)

    def launch():
        window = Window(QSettings(settings.fileName(), QSettings.Format.IniFormat))
        qtbot.addWidget(window)
        page = window.paths
        window.paths_action.trigger()
        qtbot.waitUntil(lambda: "/media" in page.local_stats)
        page.path_filter.setCurrentText("Modified Minutes Ago")
        qtbot.waitUntil(lambda: page.folder_times is not None)
        qtbot.waitUntil(window.instance_settings.isEnabled)
        assert page.folder_times[folder_path("/media/empty")].count == 0
        return window

    first = launch()
    assert read.call_count == 2
    first.close()
    clock.return_value += dates.TTL - 1
    original = media.stat().st_mtime_ns
    media.unlink()
    second = launch()
    assert second.paths.local_stats["/media"].times[0] == original
    second.refresh_current()
    qtbot.waitUntil(lambda: "/media" in second.paths.local_stats)
    assert read.call_count == 2
    assert sum(r[2] == api.FOLDER_TIMES for r in requests) == 1
    assert sum(r[2].startswith("query FolderDetails") for r in requests) == 1
    second.close()
    clock.return_value += 1
    third = launch()
    assert read.call_count == 4
    assert not third.paths.local_stats["/media"].times
    assert sum(r[2] == api.FOLDER_TIMES for r in requests) == 2
    third.instances_action.trigger()
    third.instances_page.clear_cache.click()
    assert not third.paths.local_stats
    assert third.paths.mappings.table.topLevelItemCount() == 1
    assert read.call_count == 4
    third.close()
    fourth = launch()
    assert read.call_count == 6
    assert sum(r[2] == api.FOLDER_TIMES for r in requests) == 3
    fourth.close()


def test_path_filter(qtbot, settings, server):
    url, requests = server
    profiles.save_instance(settings, "local", url, "")
    window = Window(settings)
    qtbot.addWidget(window)
    page = window.paths
    window.paths_action.trigger()
    qtbot.waitUntil(lambda: "/other" in page.paths)
    root = page.paths["/media"]
    other = page.paths["/other"]
    assert page.path_filter.currentText() == "All Paths"
    assert not root.isHidden() and not other.isHidden()
    assert not any(r[2] == api.FOLDER_TIMES for r in requests)
    page.path_filter.setCurrentText("Modified Minutes Ago")
    assert not root.isHidden() and not other.isHidden()
    qtbot.waitUntil(lambda: not root.isHidden() and other.isHidden())
    assert "mod_time: {modifier: GREATER_THAN, value: $since}" in api.FOLDER_TIMES
    assert len(page.folder_times) == 3
    root.setExpanded(True)
    qtbot.waitUntil(lambda: root.childCount() == 1)
    child = root.child(0)
    assert not child.isHidden()
    page.path_filter.setCurrentText("Modified Days Ago")
    child.setExpanded(True)
    qtbot.waitUntil(lambda: child.childCount() == 1)
    assert not root.isHidden() and not child.isHidden()
    assert child.child(0).isHidden()
    page.path_filter.setCurrentText("Modified Weeks Ago")
    assert root.isHidden() and not other.isHidden()
    page.path_filter.setCurrentText("Modified Hours Ago")
    assert all(item.isHidden() for item in page.paths.values())
    assert page.filter_status.text() == "No matching paths"
    assert not page.filter_status.isHidden()
    page.path_filter.setCurrentText("All Paths")
    assert page.filter_status.isHidden()
    assert not any(item.isHidden() for item in page.paths.values())
    assert root.isExpanded() and child.isExpanded()


def test_expand_to_favorites(qtbot, settings, server):
    url, _ = server
    profiles.save_instance(settings, "local", url, "")
    favorite = "/media/subfolder/deep"
    settings.setValue("instances/local/favoritePaths", [favorite])
    window = Window(settings)
    qtbot.addWidget(window)
    page = window.paths
    window.paths_action.trigger()
    qtbot.waitUntil(page.expand_button.isEnabled)
    page.expand_button.click()
    qtbot.waitUntil(lambda: favorite in page.paths)
    assert page.paths["/media"].isExpanded()
    assert page.paths["/media/subfolder"].isExpanded()
    assert not page.paths[favorite].isExpanded()
    assert not page.paths["/other"].isExpanded()
    page.collapse_button.click()
    assert not any(item.isExpanded() for item in page.paths.values())
    page.expand_button.click()
    assert page.paths["/media"].isExpanded()
    assert page.paths["/media/subfolder"].isExpanded()


def test_details_path_actions(qtbot, task_window, monkeypatch):
    window, _, _ = task_window
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    window.show()
    window.history.set_mappings({"/media": "C:/Media"})
    dock = window.details
    table = dock.properties
    popup, launch, clipboard = Mock(), Mock(), Mock()
    monkeypatch.setattr(dock.path_menu, "popup", popup)
    monkeypatch.setattr("stashremote.paths.subprocess.Popen", launch)
    monkeypatch.setattr(QApplication, "clipboard", lambda: clipboard)
    dock.show_details(
        [
            ("Files", "3"),
            ("File 1", "/media/a.mp4"),
            ("File 2", "/other/a.mp4"),
            ("File 3", "/media/a.mp4"),
            ("File ID", "42"),
        ]
    )

    def click(index):
        item = table.topLevelItem(index)
        table.scrollToItem(item)
        table.customContextMenuRequested.emit(table.visualItemRect(item).center())
        return dock.path_actions.copy.actions()

    first, second = click(0)
    assert first.text() == "/media/a.mp4"
    assert second.text() == "/other/a.mp4"
    assert len(second.menu().actions()) == 1
    first.menu().actions()[1].trigger()
    clipboard.setText.assert_called_once_with(r"C:\Media\a.mp4")
    dock.path_actions.open.trigger()
    launch.assert_called_once_with(["explorer.exe", "/select,", r"C:\Media\a.mp4"])
    assert len(click(2)) == 1
    assert not dock.path_actions.open.isVisible()
    popup.reset_mock()
    assert not click(4)
    popup.assert_not_called()


def test_path_browser(qtbot, settings, server, monkeypatch):
    url, _ = server
    profiles.save_instance(settings, "local", url, "")
    window = Window(settings)
    qtbot.addWidget(window)
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    window.show()
    qtbot.waitUntil(window.poll.isActive)
    page = window.paths
    dock = window.details
    window.paths_action.trigger()
    assert window.dockWidgetArea(dock) == Qt.DockWidgetArea.RightDockWidgetArea
    assert not dock.widget().findChildren(QPushButton)
    qtbot.waitUntil(lambda: "/media" in page.paths)
    root = page.paths["/media"]
    assert root.text(0) == "☆"
    assert not page.expand_button.isEnabled()
    assert root.foreground(0).color().name() == "#888888"
    assert root.data(0, Qt.ItemDataRole.CheckStateRole) is None
    page.tree.setCurrentItem(root)
    qtbot.waitUntil(lambda: dock.properties.topLevelItemCount() == 4)
    assert [dock.properties.topLevelItem(i).text(1) for i in range(3)] == [
        "/media",
        "3",
        "1",
    ]
    page.action.trigger()
    assert root.text(0) == "★"
    assert page.expand_button.isEnabled()
    assert root.foreground(0).color().name() == "#52d681"
    root.setExpanded(True)
    qtbot.waitUntil(lambda: "/media/subfolder" in page.folder_stats)
    child = root.child(0)
    child.setSelected(True)
    assert [dock.properties.topLevelItem(i).text(1) for i in range(3)] == [
        "2",
        "/media",
        "/media/subfolder",
    ]
    monkeypatch.setattr(page.menu, "popup", Mock())
    window.history.set_mappings({"/media/subfolder": "D:/Album"})
    launch = Mock()
    monkeypatch.setattr("stashremote.paths.subprocess.Popen", launch)
    page.context_menu(page.tree.visualItemRect(child).center())
    page.menu.popup.assert_called_once()
    assert [a.data() for a in page.path_actions.copy.actions()] == [
        "/media/subfolder",
        r"D:\Album",
    ]
    page.path_actions.open.trigger()
    launch.assert_called_once_with(["explorer.exe", r"D:\Album"])
    monkeypatch.setattr(dock.path_menu, "popup", Mock())
    group = dock.properties.topLevelItem(0)
    dock.path_context_menu(dock.properties.visualItemRect(group).center())
    root_copy, child_copy = dock.path_actions.copy.actions()
    assert len(root_copy.menu().actions()) == 1
    assert child_copy.menu().actions()[1].data() == r"D:\Album"
    dock.path_actions.open.trigger()
    assert launch.call_count == 2
    window.history.set_mappings({})
    assert page.expand_action.isEnabled()
    assert not page.collapse_action.isEnabled()
    page.add_mapping_action.trigger()
    dialog = page.findChild(PathMappingDialog)
    (selected,) = dialog.tree.selectedItems()
    assert selected.text(0) == "/media/subfolder"
    assert selected.parent().isExpanded()
    assert not dialog.save.isEnabled()
    dialog.reject()
    page.expand_action.trigger()
    qtbot.waitUntil(lambda: "/media/subfolder/deep" in page.folder_stats)
    assert child.child(0).text(page.summary_column) == "(0 items)"
    assert child.isExpanded()
    assert not child.child(0).isExpanded()
    assert not page.paths["/other"].isExpanded()
    page.context_menu(page.tree.visualItemRect(child).center())
    assert not page.expand_action.isEnabled()
    assert page.collapse_action.isEnabled()
    page.collapse_action.trigger()
    assert root.isExpanded() and not child.isExpanded()
    assert page.action.text() == "Add to favorites"
    page.action.trigger()
    assert root.text(0) == child.text(0) == "★"
    assert page.action.text() == "Remove from favorites"
    page.action.trigger()
    assert root.text(0) == child.text(0) == "☆"
    assert child.foreground(0).color().name() == "#888888"
    page.tree.clearSelection()
    assert not dock.properties.topLevelItemCount()
    page.tree.setCurrentItem(root)
    page.action.trigger()
    window.tabs.tabBar().moveTab(window.tabs.indexOf(page), 0)
    window.close()
    reopened = Window(settings)
    qtbot.addWidget(reopened)
    assert reopened.tabs.indexOf(reopened.paths) == -1
    reopened.paths_action.trigger()
    qtbot.waitUntil(lambda: "/media" in reopened.paths.folder_stats)
    assert reopened.paths.paths["/media"].text(0) == "★"


def test_log_rotation(qtbot, settings, monkeypatch):
    window = Window(settings)
    qtbot.addWidget(window)
    window.history.load("local", "http://test")
    observe = Mock()
    monkeypatch.setattr(window.history, "observe", observe)
    logs = window.stash_output.logs
    entries = [{"time": TIME, "level": "Info", "message": str(i)} for i in range(3000)]
    window.show_logs(entries)
    window.show_logs(entries)
    assert logs.topLevelItemCount() == STASH_LOG_LIMIT
    row = logs.topLevelItem(5)
    logs.setCurrentItem(row)
    extra = entries[0] | {"message": "new"}
    window.show_logs([extra, *entries[:-1]])
    assert logs.topLevelItem(6) is row
    assert logs.selectedItems() == [row]
    assert observe.call_count == 3001
    window.show_logs(entries[3:-1])
    assert logs.topLevelItem(2) is row
    assert observe.call_count == 3001
    window.stash_output.clear_output.click()
    window.show_logs([*entries[3:-1], extra, extra])
    assert logs.topLevelItemCount() == 2
    assert not logs.selectedItems()


def test_task_log_bursts(qtbot, settings):
    window = Window(settings)
    qtbot.addWidget(window)
    window.history.load("local", "http://test")
    logs = window.task_output.logs
    for j in range(3):
        messages = [f"Reading /media/{j}.mp4", *map(str, range(3000)), "A", "B", "A"]
        jobs = [job(str(j), "RUNNING") | {"subTasks": messages}]
        window.observe_tasks(jobs)
        window.observe_tasks(jobs)
        assert folder_path(f"/media/{j}.mp4") in window.history.rows
        row = logs.topLevelItem(3)
        logs.setCurrentItem(row)
        messages.extend(["A", "C", "A"])
        window.observe_tasks(jobs)
        assert logs.selectedItems() == [row]
        assert logs.topLevelItemCount() == TASK_LOG_LIMIT
        expected = messages[-TASK_LOG_LIMIT:][::-1]
        assert [logs.topLevelItem(i).text(3) for i in range(TASK_LOG_LIMIT)] == expected
        window.observe_tasks([])
        assert not window.task_snapshot
        assert not window.history.store.task_snapshot()
        assert [entry[-1] for entry in window.history.store.task_logs()] == expected


def test_paged_history(qtbot, settings, monkeypatch):
    alex = {
        "id": "7",
        "name": "Alex",
        "alias_list": ["A Smith"],
        "disambiguation": None,
    }
    profiles.save_recent_performers(settings, "demo", [alex])
    window = Window(settings)
    qtbot.addWidget(window)
    monkeypatch.setattr(window.details, "show_history", Mock())
    history = window.history
    history.load("demo", "http://localhost")
    seen = datetime.fromisoformat(TIME)
    history.store.save((f"/media/{i:04}.mp4", "Video", seen) for i in range(800))
    history.store.save([("/other/pic.jpg", "Image", seen)])
    history.reset()
    history.load("demo", "http://localhost")
    history.set_mappings({"/media": "C:/Alex"})
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    window.show()
    window.activity_tabs.setCurrentWidget(history)
    table = history.table
    qtbot.waitUntil(lambda: table.verticalScrollBar().maximum() > 0)
    assert len(history.rows) == 256
    table.sortByColumn(1, Qt.SortOrder.AscendingOrder)
    assert table.topLevelItem(0).text(1) == "/media/0000.mp4"
    row = table.topLevelItem(200)
    table.setCurrentItem(row)
    for _ in range(5):
        table.scrollToBottom()
        assert len(history.rows) <= 257
        assert table.selectedItems() == [row]
    assert folder_path("/other/pic.jpg") in history.rows
    for _ in range(5):
        table.scrollToTop()
    assert table.topLevelItem(0).text(1) == "/media/0000.mp4"
    table.sortByColumn(2, Qt.SortOrder.DescendingOrder)
    qtbot.waitUntil(lambda: history.store.indexed)
    assert table.topLevelItem(0).text(1) == "/media/0799.mp4"
    table.sortByColumn(3, Qt.SortOrder.DescendingOrder)
    history.observe("2026-12-18T12:00:00Z", "Reading /media/0030.mp4")
    history.flush()
    assert table.topLevelItem(0).text(1) == "/media/0030.mp4"
    assert table.selectedItems() == [row]
    history.filter.setCurrentText("Images")
    assert len(history.rows) == 1
    assert not table.selectedItems()
    history.filter.setCurrentText("Videos")
    history.performer_filter.setCurrentIndex(1)
    assert len(history.rows) == 256
    history.clear_button.click()
    assert not history.rows
    history.reset()
    history.load("demo", "http://localhost")
    history.observe(TIME, "Reading /media/0001.mp4")
    history.flush()
    assert set(history.rows) == {folder_path("/other/pic.jpg"), folder_path("/media")}
    history.reset()
    history.load("other", "http://localhost")
    assert not history.rows
    history.observe(TIME, "Reading /media/0001.mp4")
    assert folder_path("/media/0001.mp4") in history.rows


def test_live_history_window(qtbot, settings):
    window = Window(settings)
    qtbot.addWidget(window)
    history = window.history
    history.load("demo", "http://localhost")
    for i in range(600):
        history.observe(TIME, f"Reading C:/Media/{i:04}.mp4")
    history.flush()
    assert len(history.rows) == 256
    assert folder_path("C:/Media/0001.mp4") not in history.rows
    item = history.table.topLevelItem(0)
    history.observe("2026-12-18T12:00:00Z", r"Reading c:\media\0001.MP4")
    history.flush()
    assert history.rows[folder_path("C:/Media/0001.mp4")].text(1) == "C:/Media/0001.mp4"
    assert history.rows[folder_path(item.text(1))] is item
    history.filter.setCurrentText("Videos")
    history.clear_button.click()
    history.filter.setCurrentIndex(0)
    assert set(history.rows) == {folder_path("C:/Media")}
    history.observe(TIME, "Reading C:/Media/0001.mp4")
    history.flush()
    assert set(history.rows) == {folder_path("C:/Media")}


def test_notification_text():
    task = job("8", "FINISHED") | {"endTime": "2026-12-17T10:22:14Z"}
    text = notifications.notification_text
    assert text("started", task, "Home", {"paths": ["/one"]}) == (
        "Scan library started",
        "Home\n/one",
    )
    assert text("started", task, "Home", {"paths": ["a", "b"]})[1] == "Home\n2 paths"
    assert (
        text("completed", task, "Home", {"paths": ["a", "b"]})[1]
        == "Home\nDuration 2m 14s"
    )
    task["description"] = "A" * 120
    assert text("completed", task, "Home", None)[0].endswith("… completed")


def test_notification_routes(qtbot, settings, server, monkeypatch):
    profiles.save_instance(settings, "local", server[0], "")
    window = Window(settings)
    qtbot.addWidget(window)
    qtbot.waitUntil(window.poll.isActive)
    qtbot.waitUntil(window.log_poll.isActive)
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    first = job("77", "RUNNING") | {"subTasks": ["first"]}
    jobs = [first, job("78", "RUNNING")]

    mock_queue(monkeypatch, window, jobs)
    window.tabs.setCurrentWidget(window.tasks)
    window.hide()
    clicked = window.notifications.clicked
    target = ("local", server[0], "77", TIME)
    clicked.emit(target)
    assert window.isVisible()
    assert window.tabs.currentWidget() == window.queue_page
    assert window.queue.selectedItems()[0].job == first
    window.refresh_queue()
    assert window.queue.selectedItems()[0].job == first
    jobs[0] = first | {"addTime": "2026-12-17T10:24:00Z", "subTasks": ["second"]}
    window.refresh_queue()
    assert not window.queue.selectedItems()
    window.activity.hide()
    clicked.emit(target)
    panel = window.task_output
    assert window.activity.isVisible()
    assert window.activity_tabs.currentWidget() == panel
    assert not window.queue.selectedItems()

    def visible():
        return [
            panel.logs.topLevelItem(i).text(3)
            for i in range(panel.logs.topLevelItemCount())
            if not panel.logs.topLevelItem(i).isHidden()
        ]

    assert visible() == ["first"]
    panel.refresh_output.click()
    assert visible() == ["first"]
    panel.clear_run.click()
    assert "second" in visible()
    clicked.emit(("local", server[0], "77", "older"))
    assert not visible()


def test_notification_instance(qtbot, settings, server):
    profiles.save_instance(settings, "a", server[0], "")
    profiles.save_instance(settings, "b", server[0] + "/second", "")
    window = Window(settings)
    qtbot.addWidget(window)
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    qtbot.waitUntil(window.instance_settings.isEnabled)
    window.quick_tag_action.trigger()
    page = window.quick_tags[0]
    page.picker.setText("unsaved")
    page.auto_search.setChecked(True)
    assert not page.timer.isActive()
    recent = window.open_quick_tag(recent=True)
    recent.auto_search.setChecked(True)
    assert recent.timer.isActive()
    control = window.instance_settings.generation.numbers["parallelTasks"]
    control.setValue(17)
    window.notifications.clicked.emit(("a", server[0], "8", TIME))
    qtbot.waitUntil(window.poll.isActive)
    assert window.instances.currentData() == "a"
    assert not window.quick_tags
    assert not page.timer.isActive() and not recent.timer.isActive()
    window.instances.setCurrentIndex(1)
    qtbot.waitUntil(window.instance_settings.isEnabled)
    assert window.quick_tags == [page, recent]
    assert window.tabs.currentWidget() == recent and recent.timer.isActive()
    assert page.picker.text() == "unsaved"
    assert page.auto_search.isChecked() and not page.timer.isActive()
    assert control.value() == 17
    window.instance_settings.revert()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows toast activation")
def test_notification_native(qtbot, monkeypatch):
    bus = notifications.Notifications(None)
    monkeypatch.setattr(notifications, "register_notifications", Mock())
    manager = Mock()
    monkeypatch.setattr(notifications, "ToastNotificationManager", manager)
    clicked = Mock()
    bus.clicked.connect(clicked)
    first = ("local", "url", "7", TIME)
    bus.show(first, "Scan & index started", "Home\n/path")
    toast = manager.create_toast_notifier.return_value.show.call_args.args[0]
    bus.show(("local", "url", "8", TIME), "Scan completed", "Home\nDuration 2m 14s")
    clicked.assert_not_called()
    assert toast.tag in toast.content.get_xml()
    helper = subprocess.Popen(
        [
            sys.executable,
            "-I",
            "-c",
            "import sys; from stashremote.notifications import QCoreApplication, activate; app=QCoreApplication([]); activate(int(sys.argv[1]),sys.argv[2])",
            str(os.getpid()),
            toast.tag,
        ]
    )
    qtbot.waitUntil(lambda: clicked.called, timeout=10000)
    qtbot.waitUntil(lambda: helper.poll() == 0)
    clicked.assert_called_once_with(first)
    bus.server.close()


@pytest.mark.parametrize("source", ["stash_output", "task_output"])
def test_follow_logs(qtbot, settings, source):
    window = Window(settings)
    qtbot.addWidget(window)
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    window.show()
    window.history.load("local", "http://localhost")
    panel = getattr(window, source)
    window.activity_tabs.setCurrentWidget(panel)

    def send(messages):
        if source == "stash_output":
            window.show_logs(
                [
                    {"time": TIME, "message": m, "level": "Info"}
                    for m in reversed(messages)
                ]
            )
        else:
            window.observe_tasks([job("5", "RUNNING") | {"subTasks": messages}])

    panel.follow.action.trigger()
    assert panel.follow.isChecked()
    messages = [f"Line {i}" for i in range(100)]
    send(messages)
    assert panel.logs.selectedItems() == [panel.logs.topLevelItem(0)]
    assert dict(window.details.rows)["Message"] == "Line 99"
    panel.performer_filter.refresh(
        [{"name": "Alex", "alias_list": [], "disambiguation": None, "id": "7"}]
    )
    panel.performer_filter.setCurrentIndex(1)
    assert not panel.logs.selectedItems()
    messages += ["Reading /Alex/a.mp4", "Reading /Sam/b.mp4"]
    send(messages)
    assert panel.logs.selectedItems() == [panel.logs.topLevelItem(1)]
    assert panel.follow.isChecked()
    panel.performer_filter.setCurrentIndex(0)
    assert panel.logs.selectedItems() == [panel.logs.topLevelItem(0)]
    panel.logs.scrollToBottom()
    assert not panel.follow.action.isChecked()
    selected = panel.logs.selectedItems()
    send([*messages, "Latest"])
    assert panel.logs.selectedItems() == selected
    panel.follow.click()
    assert dict(window.details.rows)["Message"] == "Latest"
    window.activity_tabs.setCurrentWidget(window.history)
    window.select_main_details()
    send([*messages, "Latest", "Background"])
    assert window.activity_selection is None
    assert panel.logs.selectedItems() == [panel.logs.topLevelItem(0)]


def test_follow_history(qtbot, settings, monkeypatch):
    window = Window(settings)
    qtbot.addWidget(window)
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    window.show()
    history = window.history
    history.load("local", "http://localhost")
    window.activity_tabs.setCurrentWidget(history)
    details = Mock()
    monkeypatch.setattr(window.details, "show_history", details)
    history.table.sortByColumn(1, Qt.SortOrder.AscendingOrder)
    history.filter.setCurrentText("Videos")
    history.follow.click()
    assert history.follow.action.isChecked()
    for i in range(700):
        history.observe(TIME, f"Reading /media/{i:04}.mp4")
    history.flush()

    def selected(path):
        item = history.rows[folder_path(path)]
        assert history.table.selectedItems() == [item]
        assert (
            history.table.viewport()
            .rect()
            .intersects(history.table.visualItemRect(item))
        )
        details.assert_called_with(item)

    selected("/media/0699.mp4")
    history.observe("2026-12-18T10:20:00Z", "Reading /media/0010.mp4")
    history.flush()
    selected("/media/0010.mp4")
    history.observe("2026-12-19T10:20:00Z", "Reading /media/other.jpg")
    history.flush()
    selected("/media/0010.mp4")
    history.filter.setCurrentText("Images")
    selected("/media/other.jpg")
    history.filter.setCurrentText("Videos")
    history.table.scrollToBottom()
    assert not history.follow.isChecked()
    history.follow.action.trigger()
    selected("/media/0010.mp4")


@pytest.mark.skipif(sys.platform != "win32", reason="Windows private bytes and handles")
@pytest.mark.parametrize("file_delay", [0.15])
def test_session_resources(server, server_logs):
    from time import monotonic

    import psutil

    server_logs[:] = [
        {"time": TIME, "level": "Info", "message": f"Reading /media/{i}.mp4"}
        for i in range(100)
    ]
    # Monitor the interpreter itself, not the Windows venv redirector.
    worker = psutil.Popen(
        [
            psutil.Process().exe(),
            str(Path(__file__).with_name("session_worker.py")),
            server[0],
        ],
        env={**os.environ, "__PYVENV_LAUNCHER__": sys.executable},
    )
    start = monotonic()
    while worker.poll() is None:
        memory = worker.memory_info().private
        pressure = psutil.virtual_memory().percent
        elapsed = monotonic() - start
        times = worker.cpu_times()
        cpu_seconds = times.user + times.system
        if memory > 384 * 1024**2 or pressure > 92 or elapsed > 35 or cpu_seconds > 15:
            worker.kill()
            worker.wait()
            pytest.fail(
                f"Stopped session after {elapsed:.1f}s ({cpu_seconds:.1f}s CPU) at {memory} private bytes, {pressure}% RAM"
            )
        sleep(0.1)
    assert worker.returncode == 0


def test_details_only_fetches_latest_selection(qtbot, settings, monkeypatch):
    window = Window(settings)
    qtbot.addWidget(window)
    window.key = ""
    dock = window.details
    send = Mock()
    portrait = Mock()
    monkeypatch.setattr(window.client, "send", send)
    monkeypatch.setattr(window.client, "portrait", portrait)
    dock.show_details([], history=("Video", "/first.mp4", TIME))
    first = send.call_args.args[-1]
    for i in range(100):
        dock.show_details([], history=("Image", f"/{i}.jpg", TIME))
    performer = {"name": "Alex", "id": "7", "alias_list": [], "disambiguation": None}
    dock.show_performer(performer)
    assert send.call_count == 1
    first({"findFiles": {"files": []}})
    assert not dock.server_rows
    assert send.call_count == 2
    assert send.call_args.args[2] == api.PERFORMER_IMAGE
    send.call_args.args[-1]({"findPerformer": {"image_path": "/portrait"}})
    portrait.assert_called_once()
    dock.show_details([], history=("Image", "/latest.jpg", TIME))
    assert send.call_count == 2
    portrait.call_args.args[-1](b"")
    assert send.call_args.args[3] == {"path": "/latest.jpg"}
    dock.show_details([])
    send.call_args.args[-1]({"findFiles": {"files": []}})
    assert not dock.server_rows
    assert not dock.loading_details
    assert send.call_count == 3


@pytest.mark.parametrize("navigate", [True, False])
@pytest.mark.parametrize("indices", [(2,), (0, 2, 3)])
def test_draft_batch_selection(qtbot, task_window, navigate, indices):
    window, requests, open_dialog = task_window
    tasks = window.tasks
    for path in ("/media", "/archive", "/other", "/media/subfolder"):
        dialog = open_dialog(1)
        dialog.scope.setCurrentIndex(1)
        dialog.check_path(path)
        dialog.submit.click()
    tasks.auto_queue.setChecked(navigate)
    assert window.tabs.currentWidget() == tasks
    tree = tasks.drafts
    tree.clearSelection()
    for i in reversed(indices):
        tree.topLevelItem(i).setSelected(True)
    tasks.show_server.click()
    assert len(tree.selectedItems()) == len(indices)
    assert tasks.delete_button.isEnabled() == (len(indices) == 1)
    paths = [tree.topLevelItem(i).task["paths"] for i in indices]
    tasks.queue_button.click()
    qtbot.waitUntil(window.poll.isActive)
    assert [v["input"]["paths"] for _, _, q, v in requests if q == api.CLEAN] == paths
    assert window.tabs.currentWidget() == (window.queue_page if navigate else tasks)
    assert not tasks.queue_button.isEnabled()
    assert tree.topLevelItem(1).text(2) == ""
    for n, i in enumerate(indices):
        row = tree.topLevelItem(i)
        assert row.text(2) == str(11 + n)
        assert tasks.config_for(row.task | {"id": str(11 + n)})["paths"] == paths[n]


def test_details_performer_links(qtbot, settings, server, monkeypatch):
    profiles.save_instance(settings, "local", server[0], "")
    people = [
        {
            "id": "82",
            "name": "Sam",
            "alias_list": ["Samuel", "Sammy"],
            "disambiguation": None,
        },
        {"id": "7", "name": "Alex", "alias_list": ["Lex"], "disambiguation": "UK"},
    ]
    profiles.save_recent_performers(settings, "local", people)
    window = Window(settings)
    qtbot.addWidget(window)
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    window.show()
    qtbot.waitUntil(window.log_poll.isActive)
    dock = window.details
    tree = dock.properties
    monkeypatch.setattr(dock.performer_menu, "popup", Mock())

    def preview():
        dock.show_details([("Server Path", "/Samuel/SAMMY-Lex.mp4")])
        assert [tree.topLevelItem(i).text(1) for i in (1, 2, 3)] == [
            "2",
            "Sam",
            "Alex (UK)",
        ]

    preview()
    tree.setCurrentItem(tree.topLevelItem(2))
    dock.path_context_menu(tree.visualItemRect(tree.topLevelItem(1)).center())
    assert [a.text() for a in dock.performer_menu.actions()] == [
        "Quick Tag",
        "Open in Performers",
        "Edit Performer",
    ]
    assert [a.text() for a in dock.performer_menu.actions()[1].menu().actions()] == [
        "Sam",
        "Alex (UK)",
    ]
    dock.path_context_menu(tree.visualItemRect(tree.topLevelItem(3)).center())
    dock.performer_menu.actions()[0].trigger()
    tag = window.tabs.currentWidget()
    assert tag.performer == people[1]
    qtbot.waitUntil(tag.select_all.isEnabled)
    page = window.performers
    for person in people:
        page.search.setText("Excluded")
        preview_rows = [("File", "/Samuel/SAMMY-Lex.mp4")]
        dock.show_details(preview_rows, cast=[people[0]])
        assert tree.topLevelItemCount() == 4
        tree.itemClicked.emit(tree.topLevelItem(2 + people.index(person)), 1)
        assert window.tabs.currentWidget() == page
        qtbot.waitUntil(lambda: bool(page.grid.selectedItems()))
        assert (
            page.grid.currentItem().data(Qt.ItemDataRole.UserRole)["id"] == person["id"]
        )
    dock.show_details([("File", "/sam.mp4")])
    assert tree.topLevelItem(1).text(0) == "Performer"
    dock.show_details([("File", "/other.mp4")])
    assert tree.topLevelItemCount() == 1


def test_running_task_width(task_window, qtbot):
    window, _, _ = task_window
    tracker = window.running_task
    tracker.setParent(None)
    qtbot.addWidget(tracker)
    tracker.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    current = job("44", "RUNNING") | {"progress": 0.425}
    for width in (280, 501, 1200):
        tracker.resize(width, 32)
        geometry = []
        for message in (
            "",
            "Short",
            "Reading /media/" + "large folder/" * 150 + "file.mp4",
        ):
            tracker.track([current | {"subTasks": [message]}])
            for seconds, duration in ((198, "00:03:18"), (360000, "100:00:00")):
                tracker.tick(tracker.started + timedelta(seconds=seconds))
                tracker.layout().activate()
                assert tracker.bar.text() == f"42.5% {duration}"
                assert tracker.width() == width
                assert tracker.bar.width() == (width + 1) // 2
                assert tracker.log.width() == width // 2
                assert tracker.log.x() == tracker.bar.width()
                assert (
                    tracker.bar.fontMetrics().horizontalAdvance(tracker.bar.text())
                    <= tracker.bar.width()
                )
                geometry.append((tracker.bar.geometry(), tracker.log.geometry()))
        assert all(pair == geometry[0] for pair in geometry)


def test_running_task_click(task_window, qtbot):
    window, _, _ = task_window
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    window.show()
    window.log_poll.stop()
    tracker = window.running_task
    message = "Reading /media/" + "long folder/" * 70 + "file.mp4"
    jobs = [
        job(uid, "RUNNING") | {"subTasks": ["prior", message]} for uid in ("41", "42")
    ]
    previous = jobs[0] | {"addTime": "2025-12-31T10:20:00Z", "status": "FINISHED"}
    window.observe_tasks([*jobs, previous])
    for target in (tracker.log, tracker.bar):
        window.update_running_tasks(jobs)
        window.activity.hide()
        qtbot.mouseClick(target, Qt.MouseButton.LeftButton)
        panel = window.task_output
        assert window.activity.isVisible()
        assert window.activity_tabs.currentWidget() == panel
        assert panel.run == (jobs[0]["id"], TIME)
        item = panel.logs.currentItem()
        assert item.isSelected() and item.run == panel.run
        assert item.text(3) == message
        jobs.pop(0)
    window.show_logs([{"time": TIME, "level": "Info", "message": message}] * 2)
    tracker.track([job("42", "RUNNING")], stash_entry=window.stash_output.snapshot[1])
    qtbot.mouseClick(tracker, Qt.MouseButton.LeftButton)
    assert window.activity_tabs.currentWidget() == window.stash_output
    assert window.stash_output.logs.topLevelItem(1).isSelected()


def clean_template(path):
    return {
        "title": "Clean library",
        "checks": {"ignoreZipFileContents": False, "dryRun": True},
        "paths": [path],
    }


def test_template_controls(task_window, qtbot, monkeypatch):
    window, _, _ = task_window
    dock = window.tasks.templates
    tree = dock.listing
    assert tree.headerItem().text(1) == "Auto"
    dock.save_template(clean_template("/media"))
    first = tree.currentItem()
    assert first.checkState(1) == Qt.CheckState.Unchecked
    assert dock.minutes.value() == 30 and dock.cadence.isHidden()
    dock.minutes.setValue(17)
    dock.save_template(clean_template("/other"))
    second = tree.currentItem()
    assert dock.minutes.value() == 30
    dock.trigger.setCurrentText("Schedule")
    assert dock.minutes.isHidden() and dock.daily.isHidden()
    dock.cadence.setCurrentText("Daily")
    assert not dock.daily.isHidden()
    dock.daily.setTime(dock.daily.time().addSecs(43200))
    second.setCheckState(1, Qt.CheckState.Checked)
    due = second.rule.due
    tree.setCurrentItem(first)
    assert dock.minutes.value() == 17
    tree.setCurrentItem(second)
    dock.edit_button.click()
    editor = next(d for d in window.findChildren(TaskDialog) if d.isVisible())
    qtbot.waitUntil(editor.isEnabled)
    editor.template_name.setText("Midday")
    editor.submit.click()
    dock.load("local")
    second = tree.topLevelItem(1)
    tree.setCurrentItem(second)
    assert second.text(0) == "Midday" and second.rule.due == due
    assert second.checkState(1) == Qt.CheckState.Checked
    assert dock.daily.time().hour() == 12
    assert dock.create_button.isEnabled()
    tree.selectAll()
    assert dock.controls.isHidden()
    monkeypatch.setattr(
        QMessageBox, "question", lambda *a: QMessageBox.StandardButton.Yes
    )
    dock.delete_button.click()
    assert not dock.timer.isActive()
    dock.load("local")
    assert not tree.topLevelItemCount()


@pytest.mark.parametrize(
    "cadence,hours", [("Hourly", 1), ("Every 6 hours", 6), ("Daily", 24)]
)
def test_template_schedule(
    task_window, qtbot, monkeypatch, queue_state, cadence, hours
):
    window, requests, _ = task_window
    tasks = window.tasks
    dock = tasks.templates
    start = datetime(2026, 1, 15, 9).timestamp()
    now = start
    monkeypatch.setattr("stashremote.tasks.time", lambda: now)
    tasks.save(clean_template("/unchanged"))
    window.tabs.setCurrentWidget(tasks)
    tasks.show_server.click()
    selected = tasks.drafts.selectedItems()[0]
    for path in ("/media", "/other"):
        dock.save_template(clean_template(path))
        dock.trigger.setCurrentText("Schedule")
        dock.cadence.setCurrentText(cadence)
        if hours == 24:
            dock.daily.setTime(dock.daily.time().addSecs(9 * 3600))
        dock.listing.currentItem().setCheckState(1, Qt.CheckState.Checked)
    dock.hide()
    dock.load("local")
    now += hours * 3600 - 1
    dock.check_schedule()
    assert not tasks.pending
    assert all(i.rule.due == now + 1 for i in dock.enabled_items())
    queue_state[1].set()
    window.refresh_queue()
    now += 6
    dock.timer.timeout.emit()
    dock.check_schedule()
    qtbot.waitUntil(lambda: tasks.drafts.topLevelItemCount() == 3)
    assert window.tabs.currentWidget() == tasks
    assert tasks.drafts.selectedItems() == [selected]
    assert all(i.rule.due == start + hours * 7200 for i in dock.enabled_items())
    assert sorted(
        v["input"]["paths"][0] for _, _, q, v in requests if q == api.CLEAN
    ) == ["/media", "/other"]
    queue_state[1].clear()
    window.refresh_queue()
    qtbot.waitUntil(window.poll.isActive)
    assert not tasks.pending
    assert {tasks.config_for(job(j, "READY"))["paths"][0] for j in ("11", "12")} == {
        "/media",
        "/other",
    }
    dock.load("local")
    dock.check_schedule()
    for i in dock.enabled_items():
        i.setCheckState(1, Qt.CheckState.Unchecked)
    now += hours * 3600
    dock.check_schedule()
    assert tasks.drafts.topLevelItemCount() == 3
    assert not dock.timer.isActive()


def test_template_idle(task_window, qtbot, monkeypatch, queue_state):
    window, requests, _ = task_window
    jobs, _ = queue_state
    tasks = window.tasks
    window.tabs.setCurrentWidget(tasks)
    dock = tasks.templates
    now = 0
    monkeypatch.setattr("stashremote.tasks.monotonic", lambda: now)
    dock.save_template(clean_template("/media"))
    item = dock.listing.currentItem()
    item.setCheckState(1, Qt.CheckState.Checked)
    dock.hide()
    jobs.clear()

    def poll(minutes):
        nonlocal now
        now = minutes * 60
        window.poll.timeout.emit()
        qtbot.waitUntil(window.poll.isActive)
        window.poll.stop()

    poll(60)
    assert item.idle_since == 3600
    jobs.append(job("52", "RUNNING"))
    poll(89)
    jobs.clear()
    poll(90)
    poll(119)
    assert not any(q == api.CLEAN for _, _, q, _ in requests)
    poll(120)
    qtbot.waitUntil(lambda: len(tasks.pending) == 1)
    poll(121)
    poll(170)
    assert sum(q == api.CLEAN for _, _, q, _ in requests) == 1
    assert tasks.config_for(job("11", "READY"))["paths"] == ["/media"]
    jobs.append(job("53", "RUNNING"))
    poll(171)
    jobs.clear()
    poll(172)
    poll(202)
    qtbot.waitUntil(lambda: len(tasks.pending) == 1)
    assert sum(q == api.CLEAN for _, _, q, _ in requests) == 2


def test_automation_pending_instance(task_window, monkeypatch):
    window, _, _ = task_window
    tasks = window.tasks
    sent = []
    monkeypatch.setattr(window.client, "send", lambda *args: sent.append(args))
    tasks.submit_template(clean_template("/media"))
    tasks.load("second")
    tasks.show_server.setChecked(False)
    sent[0][-1]({"metadataClean": "19"})
    tasks.match_queue([job("19", "READY")])
    assert tasks.config_for(job("19", "READY")) is None
    tasks.load("local")
    tasks.match_queue([job("19", "READY")])
    assert tasks.config_for(job("19", "READY"))["paths"] == ["/media"]
    confirm = Mock(return_value=QMessageBox.StandardButton.No)
    monkeypatch.setattr(QMessageBox, "question", confirm)
    tasks.submit_template(tasks.default_task("Clean generated files", []))
    confirm.assert_called_once()
    assert len(sent) == 1


def test_template_restart(qtbot, settings, server, monkeypatch):
    url, requests = server
    profiles.save_instance(settings, "local", url, "")
    now = datetime(2026, 1, 15, 10, 30).timestamp()
    monkeypatch.setattr("stashremote.tasks.time", lambda: now)

    def launch():
        window = Window(QSettings(settings.fileName(), QSettings.Format.IniFormat))
        qtbot.addWidget(window)
        qtbot.waitUntil(window.poll.isActive)
        qtbot.waitUntil(window.log_poll.isActive)
        return window

    first = launch()
    dock = first.tasks.templates
    dock.save_template(clean_template("/media"))
    dock.trigger.setCurrentText("Schedule")
    dock.listing.currentItem().setCheckState(1, Qt.CheckState.Checked)
    due = now + 3600
    first.close()
    assert not dock.timer.isActive()
    now = due + 2 * 3600 + 5
    second = launch()
    dock = second.tasks.templates
    dock.check_schedule()
    qtbot.waitUntil(lambda: len(second.tasks.pending) == 1)
    assert dock.listing.topLevelItem(0).rule.due == due + 3 * 3600
    second.close()
    third = launch()
    dock = third.tasks.templates
    dock.check_schedule()
    assert dock.listing.topLevelItem(0).rule.due == due + 3 * 3600
    assert sum(q == api.CLEAN for _, _, q, _ in requests) == 1


def test_queue_poll_completion(task_window, monkeypatch):
    window, _, _ = task_window
    dock = window.tasks.templates
    dock.save_template(clean_template("/media"))
    template = dock.listing.currentItem()
    template.setCheckState(1, Qt.CheckState.Checked)
    empty, older_reply, newer_reply = QueueReply(), QueueReply(), QueueReply()
    send = Mock(side_effect=[empty, older_reply, newer_reply])
    monkeypatch.setattr(window.client, "send", send)
    assert window.poll.interval() == 3000
    window.refresh_queue()
    assert not window.poll.isActive()
    empty.finished.emit()
    assert window.poll.isActive()
    assert template.idle_since is None
    window.poll.timeout.emit()
    older = send.call_args.args[-1]
    window.queue_refresh.click()
    newer = send.call_args.args[-1]
    newer({"jobQueue": []})
    newer_reply.finished.emit()
    since = template.idle_since
    assert since is not None
    older({"jobQueue": [job("8", "RUNNING")]})
    older_reply.finished.emit()
    assert template.idle_since == since
    assert window.queue.topLevelItemCount() == 0
    window.poll.stop()
    older_reply.finished.emit()
    assert not window.poll.isActive()


@pytest.mark.parametrize("description", ["Cleaning...", "Scanning..."])
def test_queue_completion_and_idle(
    task_window, queue_state, qtbot, monkeypatch, description
):
    window, requests, _ = task_window
    jobs, _ = queue_state
    dock = window.tasks.templates
    dock.save_template(clean_template("/media"))
    template = dock.listing.currentItem()
    dock.minutes.setValue(1)
    template.setCheckState(1, Qt.CheckState.Checked)
    now = 100
    monkeypatch.setattr("stashremote.tasks.monotonic", lambda: now)
    jobs[:] = [job("8", "RUNNING") | {"description": description, "progress": 1.0}]
    window.poll.setInterval(100)
    window.poll.start()
    qtbot.waitUntil(lambda: window.queue.topLevelItem(0).text(3) == "100.0%")
    assert template.idle_since is None
    assert not window.running_task.isHidden()
    jobs.clear()
    qtbot.waitUntil(lambda: window.queue.topLevelItemCount() == 0)
    assert window.running_task.isHidden()
    assert template.idle_since == 100
    now += 60
    qtbot.waitUntil(lambda: any(q == api.CLEAN for _, _, q, _ in requests))
    qtbot.waitUntil(lambda: window.queue.topLevelItemCount() == 1)
    assert window.queue.topLevelItem(0).text(2) == "Ready"
    assert sum(q == api.CLEAN for _, _, q, _ in requests) == 1


def test_manual_queue_refresh(task_window, queue_state, qtbot):
    window, requests, _ = task_window
    jobs, _ = queue_state
    window.poll.setInterval(60000)
    window.queue.setCurrentItem(window.queue.topLevelItem(1))
    jobs.pop(0)
    before = sum(q == api.QUEUE for _, _, q, _ in requests)
    assert window.queue_refresh.text() == "Refresh"
    window.queue_refresh.click()
    qtbot.waitUntil(window.poll.isActive)
    assert sum(q == api.QUEUE for _, _, q, _ in requests) == before + 1
    assert [row.text(0) for row in window.rows()] == ["9"]
    assert window.queue.selectedItems()[0].text(0) == "9"
    assert window.running_task.isHidden()


def test_quick_tag_background_tabs(qtbot, task_window, monkeypatch):
    window, _, _ = task_window
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    window.show()
    tabs = window.tabs
    pending = []
    send = window.client.send

    def capture(url, key, query, variables, receive):
        if query == api.UNTAGGED_SCENES:
            pending.append((variables, receive))
        else:
            return send(url, key, query, variables, receive)

    monkeypatch.setattr(window.client, "send", capture)

    def deliver(ids, count):
        scenes = [
            {
                "id": i,
                "created_at": TIME,
                "files": [{"path": f"/{i}.mp4"}],
                "tags": [],
                "performers": [],
            }
            for i in ids
        ]
        pending.pop(0)[1]({"findScenes": {"count": count, "scenes": scenes}})

    def title(page):
        return tabs.tabText(tabs.indexOf(page))

    for uid, name, minutes in (("8", "Sam", 2), ("9", "Kim", 7)):
        window.open_quick_tag(
            {
                "id": uid,
                "name": name,
                "alias_list": [],
                "disambiguation": None,
                "image_path": None,
            }
        )
        page = tabs.currentWidget()
        assert title(page) == "Quick Tag Scenes (0)"
        assert page.timer.isActive() == page.auto_search.isChecked() == (uid == "9")
        assert page.minutes.value() == (10 if uid == "8" else 2)
        deliver(["keep1", "keep2", "drop"], 3)
        assert title(page) == "Quick Tag Scenes (3)"
        page.minutes.setValue(minutes)
        page.auto_search.setChecked(True)
        assert page.timer.interval() == minutes * 60000
    first, second = window.quick_tags
    first.path_filter.setText("KEEP")
    assert title(first) == "Quick Tag Scenes (2)"
    tree = first.scenes
    tree.setCurrentItem(
        next(
            tree.topLevelItem(i)
            for i in range(3)
            if tree.topLevelItem(i).text(0) == "/keep2.mp4"
        )
    )
    first.select_all.click()
    assert len(tree.selectedItems()) == 2
    tabs.setCurrentWidget(window.tasks)
    window.tasks.drafts.setFocus()
    focus = window.focusWidget()
    first.timer.timeout.emit()
    first.timer.timeout.emit()
    first.refresh()
    assert len(pending) == 1
    assert pending[0][0] == {"q": first.search.text(), "performer": "8", "page": 1}
    deliver(["keep1"], 4)
    assert title(first) == "Quick Tag Scenes (2)"
    assert tree.topLevelItemCount() == 3
    first.timer.timeout.emit()
    assert len(pending) == 1 and pending[0][0]["page"] == 2
    deliver(["keep2", "keep3", "other"], 4)
    assert title(first) == "Quick Tag Scenes (3)"
    assert {row.text(0) for row in tree.selectedItems()} == {"/keep1.mp4", "/keep2.mp4"}
    assert tree.currentItem().text(0) == "/keep2.mp4"
    assert first.status.text() == "2 of 3 scenes selected"
    first.auto_search.click()
    assert not first.timer.isActive()
    first.timer.timeout.emit()
    second.timer.timeout.emit()
    assert len(pending) == 1 and pending[0][0]["performer"] == "9"
    deliver([], 0)
    assert title(second) == "Quick Tag Scenes (0)"
    assert title(first) == "Quick Tag Scenes (3)"
    assert tabs.currentWidget() == window.tasks and window.focusWidget() == focus
    first.auto_search.click()
    first.timer.timeout.emit()
    first.search.setText("changed")
    assert title(first) == "Quick Tag Scenes (0)"
    first.search.returnPressed.emit()
    assert len(pending) == 1
    deliver(["keep-old"], 1)
    assert title(first) == "Quick Tag Scenes (0)"
    assert len(pending) == 1 and pending[0][0]["q"] == "changed"
    deliver(["keep-new"], 1)
    assert title(first) == "Quick Tag Scenes (1)"
    first.timer.timeout.emit()
    second.timer.timeout.emit()
    assert first.search_button.text() == second.search_button.text() == "Stop"
    first.search_button.click()
    assert first.search_button.text() == "Search" and first.timer.isActive()
    assert second.search_button.text() == "Stop"
    first.search_button.click()
    deliver(["keep-stale"], 2)
    assert title(first) == "Quick Tag Scenes (1)"
    deliver([], 0)
    assert second.search_button.text() == "Search"
    deliver(["keep-newest"], 1)
    assert tree.topLevelItem(0).text(0) == "/keep-newest.mp4"
    first.search.setText("fresh")
    first.search_button.click()
    deliver(["keep-page", "other"], 4)
    assert pending[0][0]["page"] == 2
    first.search_button.click()
    deliver(["keep-late"], 4)
    assert not pending and first.progress.isHidden()
    assert title(first) == "Quick Tag Scenes (1)"
    assert first.select_all.isEnabled() and tree.topLevelItemCount() == 2
    second.close_button.click()
    assert not second.timer.isActive()


def test_quick_tag_timed_search(task_window, qtbot):
    window, requests, _ = task_window
    window.open_quick_tag(
        {"id": "8", "name": "Sam", "alias_list": [], "disambiguation": None}
    )
    page = window.tabs.currentWidget()
    qtbot.waitUntil(page.select_all.isEnabled)
    window.tabs.setCurrentWidget(window.tasks)
    page.search.setText("new query")
    page.path_filter.setText("22")
    page.auto_search.click()
    page.minutes.setValue(3)
    assert page.timer.interval() == 180000
    page.timer.setInterval(100)
    qtbot.waitUntil(lambda: page.visible_count == 1)
    page.auto_search.click()
    assert window.tabs.currentWidget() == window.tasks
    assert window.tabs.tabText(window.tabs.indexOf(page)) == "Quick Tag Scenes (1)"
    assert any(
        q == api.UNTAGGED_SCENES and v["q"] == "new query" for _, _, q, v in requests
    )


@pytest.fixture
def recent_cast(settings):
    people = [
        {
            "id": "7",
            "name": "Alex",
            "alias_list": ["Lex", "A Smith"],
            "disambiguation": "UK",
        },
        {"id": "8", "name": "Sam", "alias_list": [], "disambiguation": None},
    ]
    profiles.save_recent_performers(settings, "local", people)
    return people


@pytest.mark.parametrize("both", [False, True])
def test_tag_recent_pairs(qtbot, task_window, settings, recent_cast, both):
    window, requests, _ = task_window
    tabs = window.tabs
    assert window.quick_recent_action.text() == "Quick Tag Recent Performers"
    window.quick_recent_action.trigger()
    page = tabs.currentWidget()
    tree = page.scenes

    def title():
        return tabs.tabText(tabs.indexOf(page))

    def rows():
        return {
            tree.topLevelItem(i).pair: tree.topLevelItem(i)
            for i in range(tree.topLevelItemCount())
        }

    assert title() == "Quick Tag Recent Performers (0)"
    assert tree.headerItem().text(4) == "Matched Performer"
    assert page.add.text() == "Add Performers to Scenes"
    assert not page.auto_search.isChecked() and page.minutes.text() == "10 minutes"
    page.search_button.click()
    assert page.progress.maximum() == 2
    qtbot.waitUntil(page.select_all.isEnabled)
    assert title() == "Quick Tag Recent Performers (5)"
    assert [v["q"] for _, _, q, v in requests if q == api.UNTAGGED_SCENES] == [
        '"Alex" OR "Lex" OR "A Smith"',
        '"Sam"',
    ]
    assert not any(q == api.ADD_PERFORMER for _, _, q, _ in requests)
    assert ("23", "7") not in rows()
    assert rows()["21", "7"].text(4) == "Alex (UK)"
    page.select_all.click()
    page.path_filter.setText("21.MP4")
    assert title() == "Quick Tag Recent Performers (2)"
    assert len(tree.selectedItems()) == 2
    if not both:
        rows()["21", "8"].setSelected(False)
    assert title() == "Quick Tag Recent Performers (2)"
    page.add.click()
    qtbot.waitUntil(page.progress.isHidden)
    tagged = sorted(
        (v["performer"], v["ids"]) for _, _, q, v in requests if q == api.ADD_PERFORMER
    )
    assert tagged == ([("7", ["21"]), ("8", ["21"])] if both else [("7", ["21"])])
    assert sum(r[2] == api.UNTAGGED_SCENES for r in requests) == 2
    assert page.path_filter.text() == "21.MP4"
    assert ("21", "7") not in rows()
    assert title() == f"Quick Tag Recent Performers ({0 if both else 1})"
    if not both:
        assert {p["id"] for p in rows()["21", "8"].performers} == {"5", "7"}
        assert not rows()["21", "8"].isHidden()
    assert profiles.recent_performers(settings, "local") == recent_cast


@pytest.mark.parametrize("server", [251], indirect=True)
def test_recent_pages(qtbot, task_window, recent_cast):
    window, requests, _ = task_window
    window.quick_recent_action.trigger()
    page = window.tabs.currentWidget()
    page.search_button.click()
    qtbot.waitUntil(page.select_all.isEnabled)
    assert page.visible_count == 502
    assert [
        (v["performer"], v["page"])
        for _, _, q, v in requests
        if q == api.UNTAGGED_SCENES
    ] == [("7", 1), ("7", 2), ("8", 1), ("8", 2)]

    page.select_all.click()
    page.add.click()
    qtbot.waitUntil(page.progress.isHidden)
    assert page.visible_count == 0 and page.isEnabled()
    assert sum(r[2] == api.UNTAGGED_SCENES for r in requests) == 4
    assert sum(r[2] == api.ADD_PERFORMER for r in requests) == 6


def test_recent_timer(task_window, recent_cast, settings, monkeypatch):
    window, _, _ = task_window
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    window.show()
    pending = []
    send = window.client.send

    def capture(url, key, query, variables, receive):
        if query == api.UNTAGGED_SCENES:
            pending.append((variables, receive))
        else:
            assert query != api.ADD_PERFORMER
            return send(url, key, query, variables, receive)

    def deliver(person, ids):
        variables, receive = pending.pop(0)
        assert variables["performer"] == person
        scenes = [
            {
                "id": uid,
                "created_at": TIME,
                "files": [{"path": "/" + uid + ".mp4"}],
                "tags": [],
                "performers": [],
            }
            for uid in ids
        ]
        receive({"findScenes": {"count": len(ids), "scenes": scenes}})

    monkeypatch.setattr(window.client, "send", capture)
    window.quick_recent_action.trigger()
    tabs = window.tabs
    page = tabs.currentWidget()
    page.search_button.click()
    assert page.search_button.text() == "Stop"
    page.search_button.click()
    deliver("7", ["late"])
    assert not pending and page.visible_count == 0
    assert page.search_button.text() == "Search"
    page.search_button.click()
    deliver("7", ["hit", "hit", "other"])
    assert page.progress.value() == 1
    deliver("8", ["hit"])
    assert page.visible_count == 3
    page.path_filter.setText("hit")
    tree = page.scenes
    tree.setCurrentItem(
        next(
            tree.topLevelItem(i)
            for i in range(3)
            if tree.topLevelItem(i).pair == ("hit", "8")
        )
    )
    page.minutes.setValue(3)
    page.auto_search.click()
    assert page.timer.interval() == 180000
    tabs.setCurrentWidget(window.tasks)
    window.tasks.drafts.setFocus()
    focus = window.focusWidget()
    profiles.save_recent_performers(settings, "local", recent_cast[::-1])
    page.timer.timeout.emit()
    deliver("8", ["hit", "hit2"])
    page.timer.timeout.emit()
    assert len(pending) == 1
    assert tabs.tabText(tabs.indexOf(page)) == "Quick Tag Recent Performers (2)"
    deliver("7", ["hit"])
    assert tabs.tabText(tabs.indexOf(page)) == "Quick Tag Recent Performers (3)"
    assert [item.pair for item in tree.selectedItems()] == [("hit", "8")]
    assert page.path_filter.text() == "hit"
    assert tabs.currentWidget() == window.tasks and window.focusWidget() == focus
    profiles.save_recent_performers(settings, "local", [])
    page.timer.timeout.emit()
    assert not pending and not tree.topLevelItemCount()
    assert tabs.tabText(tabs.indexOf(page)) == "Quick Tag Recent Performers (0)"
    page.auto_search.click()
    assert not page.timer.isActive()
    page.auto_search.click()
    page.close_button.click()
    assert not page.timer.isActive()


def test_recent_dock(qtbot, settings, server, monkeypatch):
    url, requests = server
    profiles.save_instance(settings, "other", url + "/other", "")
    profiles.save_instance(settings, "local", url, "")
    people = [
        {"id": i, "name": name, "alias_list": [name + " alias"], "disambiguation": None}
        for i, name in (("10", "Zoe"), ("2", "Alex"), ("13", "Sam"), ("7", "Alex"))
    ]
    profiles.save_recent_performers(settings, "local", people)
    profiles.save_recent_performers(settings, "other", people[:1])
    window = Window(settings)
    qtbot.addWidget(window)
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    window.show()
    qtbot.waitUntil(window.poll.isActive)
    dock = window.recent_dock
    tree = dock.listing
    header = tree.header()
    assert window.dockWidgetArea(dock) == Qt.DockWidgetArea.RightDockWidgetArea
    assert dock.windowTitle() == "Recent Performers"
    assert header.sectionsMovable() and header.isFirstSectionMovable()
    assert all(
        header.sectionResizeMode(i) == QHeaderView.ResizeMode.Interactive
        for i in range(8)
    )
    assert not dock.remove_button.isEnabled()
    assert tree.topLevelItem(0).text(0) == "Zoe"
    assert tree.topLevelItem(0).text(1) == "Zoe alias"
    tree.sortItems(2, Qt.SortOrder.AscendingOrder)
    assert [tree.topLevelItem(i).text(2) for i in range(4)] == ["2", "7", "10", "13"]
    assert profiles.recent_performers(settings, "local") == people
    tree.setCurrentItem(tree.topLevelItem(0))
    monkeypatch.setattr(dock.menu, "popup", Mock())

    def right_click(row):
        item = tree.topLevelItem(row)
        tree.scrollToItem(item)
        tree.customContextMenuRequested.emit(tree.visualItemRect(item).center())
        dock.menu.popup.assert_called()

    right_click(1)
    remove, clear = dock.menu.actions()[-2:]
    assert tree.selectedItems() == [tree.topLevelItem(1)]
    remove.trigger()
    assert profiles.recent_performers(settings, "local") == people[:3]
    tree.topLevelItem(0).setSelected(True)
    tree.topLevelItem(2).setSelected(True)
    right_click(2)
    assert len(tree.selectedItems()) == 2
    dock.remove_button.click()
    assert profiles.recent_performers(settings, "local") == people[:1]
    question = Mock(
        side_effect=[QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes]
    )
    monkeypatch.setattr(QMessageBox, "question", question)
    dock.clear_button.click()
    assert tree.topLevelItemCount() == 1
    right_click(0)
    clear.trigger()
    assert not tree.topLevelItemCount()
    assert not dock.clear_button.isEnabled() and not dock.remove_button.isEnabled()
    assert not profiles.recent_performers(settings, "local")
    assert profiles.recent_performers(settings, "other") == people[:1]
    window.instances.setCurrentIndex(window.instances.findData("other"))
    qtbot.waitUntil(window.poll.isActive)
    assert tree.topLevelItemCount() == 1
    assert not tree.selectedItems()
    assert not any(q.startswith("mutation") for _, _, q, _ in requests)
    header.resizeSection(0, 207)
    header.moveSection(1, 2)
    window.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, dock)
    dock.close()
    dock.toggleViewAction().trigger()
    assert dock.isVisible()
    window.close()
    reopened = Window(settings)
    qtbot.addWidget(reopened)
    restored = reopened.recent_dock
    assert reopened.dockWidgetArea(restored) == Qt.DockWidgetArea.LeftDockWidgetArea
    assert restored.listing.columnWidth(0) == 207
    assert restored.listing.header().visualIndex(1) == 2
    assert restored.listing.sortColumn() == 2
    qtbot.waitUntil(reopened.poll.isActive)


def test_recent_dock_sync(qtbot, task_window, settings, recent_cast, monkeypatch):
    window, requests, _ = task_window
    dock = window.recent_dock
    window.history.refresh_performers()
    window.history.performer_filter.setCurrentIndex(1)
    window.quick_recent_action.trigger()
    page = window.tabs.currentWidget()
    page.search_button.click()
    qtbot.waitUntil(page.select_all.isEnabled)
    assert page.visible_count == 5
    page.select_all.click()
    pending = []
    send = window.client.send

    def capture(url, key, q, variables, receive):
        if q == api.UNTAGGED_SCENES:
            pending.append(receive)
        else:
            return send(url, key, q, variables, receive)

    monkeypatch.setattr(window.client, "send", capture)
    page.auto_search.click()
    page.timer.timeout.emit()
    scene = {
        "id": "21",
        "created_at": TIME,
        "files": [{"path": "/21.mp4"}],
        "tags": [],
        "performers": [],
    }
    result = {"findScenes": {"count": 1, "scenes": [scene]}}
    pending.pop()(result)
    dock.listing.setCurrentItem(dock.listing.topLevelItem(0))
    dock.remove_button.click()
    assert window.history.performer_filter.currentIndex() == 0
    assert window.stash_output.performer_filter.count() == 2
    assert page.visible_count == 3 and len(page.scenes.selectedItems()) == 3
    pending.pop()(result)
    assert page.visible_count == 1 and page.scenes.topLevelItem(0).pair == ("21", "8")
    window.app_settings.clear_recent.click()
    assert not dock.listing.topLevelItemCount() and page.visible_count == 0
    assert not any(q == api.ADD_PERFORMER for _, _, q, _ in requests)
    window.open_quick_tag(recent_cast[0])
    assert dock.listing.topLevelItem(0).text(0) == "Alex (UK)"


def test_oshash_errors(qtbot, task_window):
    window, _, _ = task_window
    window.log_poll.stop()
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    window.show()
    window.errors_action.trigger()
    tool = window.errors
    assert window.tabs.currentWidget() == tool
    raw = window.error_output
    window.activity_tabs.setCurrentWidget(raw)
    entries = []
    messages = []
    cause = "cannot calculate oshash for non-readcloser"
    for index in range(16):
        path = f"/media/archive {index // 8}.zip/clip{index}.mp4"
        if index < 14:
            entries.append(
                {"time": TIME, "level": "Info", "message": f"Fingerprinting {path}"}
            )
        messages.append(f"Error calculating fingerprint for {path}: {cause}")
        entries.append({"time": TIME, "level": "Error", "message": messages[-1]})
    window.show_logs(entries)
    assert window.stash_output.logs.topLevelItemCount() == 30
    assert raw.logs.topLevelItemCount() == tool.logs.topLevelItemCount() == 16
    assert [raw.logs.topLevelItem(i).text(2) for i in range(16)] == messages
    unrelated = {"time": TIME, "level": "Error", "message": "Other failure"}
    window.show_logs([unrelated, dict(entries[-1], level="Info"), *entries])
    assert window.stash_output.logs.topLevelItemCount() == 32
    assert raw.logs.topLevelItemCount() == tool.logs.topLevelItemCount() == 16
    tree = tool.logs
    row = tree.topLevelItem(1)
    assert row.text(1).endswith(cause) and "fingerprint" in row.text(1)
    assert row.text(2) == "clip1.mp4"
    server = "/media/archive 0.zip/clip1.mp4"
    assert row.text(3) == server and not row.text(4)
    tree.setCurrentItem(tree.topLevelItem(0))
    tool.context_menu(tree.visualItemRect(row).center())
    tool.menu.hide()
    assert tree.selectedItems() == [row]
    actions = window.history.path_actions
    assert [a.data() for a in actions.copy.actions()] == [server]
    assert not actions.open.isVisible()
    window.history.set_mappings({"/media": r"D:\library"})
    local = r"D:\library\archive 0.zip\clip1.mp4"
    assert row.text(4) == raw.logs.topLevelItem(1).text(4) == local
    window.history.prepare_path_actions(row.paths)
    assert [a.data() for a in actions.copy.actions()] == [server, local]
    assert actions.open.isVisible()
    raw.clear_output.click()
    window.show_logs([*entries, entries[-1]])
    assert raw.logs.topLevelItemCount() == 1
    assert tool.logs.topLevelItemCount() == 17


@pytest.mark.parametrize("recent", [False, True])
def test_tag_preserves_timer(qtbot, task_window, recent_cast, recent):
    window, requests, _ = task_window
    if recent:
        window.quick_recent_action.trigger()
        window.tabs.currentWidget().search_button.click()
    else:
        window.open_quick_tag(recent_cast[0])
    page = window.tabs.currentWidget()
    qtbot.waitUntil(page.select_all.isEnabled)
    page.auto_search.click()
    timer_id = page.timer.timerId()
    page.scenes.setCurrentItem(page.scenes.topLevelItem(0))
    before = page.visible_count
    page.add.click()
    qtbot.waitUntil(page.progress.isHidden)
    assert page.visible_count == before - 1
    assert page.timer.isActive() and page.timer.timerId() == timer_id
    searches = [r for r in requests if r[2] == api.UNTAGGED_SCENES]
    assert len(searches) == (2 if recent else 1)
    page.timer.timeout.emit()
    assert page.search_button.text() == "Stop"
    qtbot.waitUntil(lambda: page.search_button.text() == "Search")
    assert sum(r[2] == api.UNTAGGED_SCENES for r in requests) == 2 * len(searches)


@pytest.mark.parametrize("recent", [False, True])
@pytest.mark.parametrize("server", [251], indirect=True)
def test_stop_tagging_second_batch(
    qtbot, task_window, recent_cast, recent, monkeypatch
):
    window, requests, _ = task_window
    if recent:
        window.quick_recent_action.trigger()
        window.tabs.currentWidget().search_button.click()
    else:
        window.open_quick_tag(recent_cast[0])
    page = window.tabs.currentWidget()
    qtbot.waitUntil(page.select_all.isEnabled)
    page.path_filter.setText(".mp4")
    page.select_all.click()
    original = {item.pair for item in page.scenes.selectedItems()}
    assert len(original) == (502 if recent else 251)
    send = window.client.send
    sent = []

    def capture(url, key, query, variables, receive):
        reply = send(url, key, query, variables, receive)
        if query == api.ADD_PERFORMER:
            sent.append(variables)
            if len(sent) == 2:
                assert (
                    page.search_button.text() == "Stop"
                    and page.search_button.isEnabled()
                )
                page.search_button.click()
                assert not page.search_button.isEnabled()
        return reply

    monkeypatch.setattr(window.client, "send", capture)
    page.add.click()
    qtbot.waitUntil(page.progress.isHidden)
    updates = [v for _, _, q, v in requests if q == api.ADD_PERFORMER]
    assert len(updates) == 2
    applied = {(uid, v["performer"]) for v in updates for uid in v["ids"]}
    assert len(applied) == 200
    assert page.visible_count == len(original) - 200
    assert page.search_button.text() == "Search" and page.search_button.isEnabled()
    assert page.path_filter.text() == ".mp4" and page.add.isEnabled()
    assert sum(q == api.UNTAGGED_SCENES for _, _, q, _ in requests) == (
        4 if recent else 2
    )

    def remaining():
        return {
            page.scenes.topLevelItem(i).pair
            for i in range(page.scenes.topLevelItemCount())
        }

    assert remaining() == original - applied
    page.search_button.click()
    qtbot.waitUntil(page.progress.isHidden)
    assert remaining() == original - applied


def test_recent_metadata(qtbot, settings, server, performer_data):
    url, requests = server
    people = [
        {"id": uid, "name": uid, "alias_list": [], "disambiguation": None}
        for uid in ("10", "2", "7")
    ]
    for instance in ("other", "local"):
        profiles.save_instance(settings, instance, url + "/" + instance, "")
        profiles.save_recent_performers(settings, instance, people[:2])
    performer_data["2"] = {"created_at": "2021-01-01T00:00:00Z"}
    window = Window(settings)
    qtbot.addWidget(window)
    dock = window.recent_dock
    tree = dock.listing
    first = dock.items["10"]
    qtbot.waitUntil(lambda: bool(first.text(3)))
    assert first.text(3) == timestamp("2020-01-02T10:20:00Z")
    assert first.text(4) == timestamp(TIME)
    assert all(not first.text(i) for i in (5, 6, 7))
    assert not any(v["counts"] for _, _, q, v in requests if q == api.RECENT_PERFORMERS)
    tree.sortItems(3, Qt.SortOrder.DescendingOrder)
    assert tree.topLevelItem(0).text(2) == "2"
    tree.setCurrentItem(first)
    dock.fetch_button.click()
    tree.sortItems(6, Qt.SortOrder.AscendingOrder)
    qtbot.waitUntil(lambda: first.text(6) == "10")
    assert tree.topLevelItem(0).text(6) == "2"
    assert first.text(7) == "0"
    window.open_quick_tag(people[2])
    new = dock.items["7"]
    assert not new.text(6) and not new.text(7)
    assert first.text(6) == "10"
    added = profiles.recent_performers(settings, "local")[0]["added_at"]
    assert new.text(5) == timestamp(added)
    window.open_quick_tag(people[0])
    assert not first.text(5)
    window.open_quick_tag(people[2])
    assert profiles.recent_performers(settings, "local")[0]["added_at"] == added
    edited = "2026-12-18T11:20:00Z"
    performer_data["10"] = {"updated_at": edited, "scene_count": 0, "image_count": 12}
    performer_data["2"]["image_count"] = 3
    dock.fetch_button.click()
    qtbot.waitUntil(lambda: first.text(6) == "0")
    assert first.text(3) == timestamp("2020-01-02T10:20:00Z")
    assert first.text(4) == timestamp(edited)
    assert new.text(5) == timestamp(added)
    tree.sortItems(7, Qt.SortOrder.DescendingOrder)
    assert tree.topLevelItem(0).text(7) == "12"
    window.instances.setCurrentIndex(window.instances.findData("other"))
    qtbot.waitUntil(lambda: bool(dock.items["10"].text(3)))
    assert not dock.items["10"].text(6)
    window.instances.setCurrentIndex(window.instances.findData("local"))
    qtbot.waitUntil(lambda: not window.client.network.findChildren(QNetworkReply))
    window.close()
    reopened = Window(settings)
    qtbot.addWidget(reopened)
    qtbot.waitUntil(lambda: not reopened.client.network.findChildren(QNetworkReply))
    assert reopened.recent_dock.items["7"].text(5) == timestamp(added)


def test_performer_editor(qtbot, task_window, performer_data, settings, monkeypatch):
    window, requests, _ = task_window
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    window.show()
    people = [
        {
            "id": uid,
            "name": name,
            "alias_list": [],
            "disambiguation": None,
            "added_at": TIME,
        }
        for uid, name in [("82", "Sam A"), ("7", "Sam")]
    ]
    for person in people:
        performer_data[person["id"]] = dict(
            person,
            alias_list=["Old"],
            image_path=None,
            tags=[{"id": "31", "name": "Blue"}],
            rating100=80,
        )
    profiles.save_recent_performers(settings, "local", people)
    window.history.refresh_performers()
    window.open_quick_tag(people[1])
    tag = window.tabs.currentWidget()
    qtbot.waitUntil(tag.select_all.isEnabled)
    window.quick_recent_action.trigger()
    recent = window.tabs.currentWidget()
    recent.search_button.click()
    qtbot.waitUntil(recent.select_all.isEnabled)
    recent.path_filter.setText("21")
    window.performers_action.trigger()
    original = window.performers
    qtbot.waitUntil(lambda: original.grid.count() == 40)
    original.search.setText("keep")
    original.grid.setCurrentRow(7)
    dock = window.recent_dock
    tree = dock.listing
    assert tree.columnCount() == 8 and tree.headerItem().text(0) == "Performer"
    assert [tree.topLevelItem(i).text(2) for i in range(2)] == ["7", "82"]
    tree.selectAll()
    monkeypatch.setattr(dock.menu, "popup", Mock())
    browser = Mock()
    monkeypatch.setattr(QDesktopServices, "openUrl", browser)
    dock.context_menu(tree.visualItemRect(dock.items["7"]).center())
    new, launch, edit, _, _ = dock.menu.actions()
    launch.trigger()
    browser.assert_called_once_with(
        QUrl(window.instances.currentText() + "/performers/7")
    )
    pages = []
    for uid in ("82", "7", "7"):
        dock.context_menu(tree.visualItemRect(dock.items[uid]).center())
        new.trigger()
        page = window.tabs.currentWidget()
        pages.append(page)
        qtbot.waitUntil(lambda page=page: page.grid.currentItem() is not None)
        assert page.grid.currentItem().data(Qt.ItemDataRole.UserRole)["id"] == uid
        assert window.details.rows[0] == ("ID", uid)
    assert len(set(pages)) == 3
    assert original.search.text() == "keep" and original.grid.currentRow() == 7

    def opened():
        dialog = window.editor
        qtbot.waitUntil(dialog.save_button.isEnabled)
        return dialog

    edit.trigger()
    editor = opened()
    assert editor.name.text() == "Sam" and editor.aliases.toPlainText() == "Old"
    assert editor.tags.item(0).checkState() == Qt.CheckState.Checked
    editor.name.setText("Taylor")
    editor.aliases.setPlainText("One\nTwo")
    editor.tags.item(0).setCheckState(Qt.CheckState.Unchecked)
    editor.search.setText("RED")
    assert editor.tags.item(0).isHidden() and not editor.tags.item(1).isHidden()
    editor.tags.item(1).setCheckState(Qt.CheckState.Checked)
    editor.save_button.click()
    qtbot.waitUntil(editor.isHidden)
    assert window.tabs.currentWidget() == page
    assert [v["input"] for _, _, q, v in requests if q == api.UPDATE_PERFORMER] == [
        {"id": "7", "name": "Taylor", "alias_list": ["One", "Two"], "tag_ids": ["32"]}
    ]
    assert (
        performer_data["82"]["name"] == "Sam A"
        and performer_data["7"]["rating100"] == 80
    )
    assert pages[0].grid.currentItem().text() == "Sam A"
    assert all(view.grid.item(7).text() == "Taylor" for view in [original, *pages])
    assert ("Tag", "Red") in window.details.rows
    assert tag.search.text() == '"Taylor" OR "One" OR "Two"'
    assert tag.picker.text() == "Taylor"
    assert recent.path_filter.text() == "21"
    assert all(
        recent.scenes.topLevelItem(i).text(4) == "Taylor"
        for i in range(recent.scenes.topLevelItemCount())
        if recent.scenes.topLevelItem(i).pair[1] == "7"
    )
    assert dock.items["7"].text(1) == "One, Two" and len(tree.selectedItems()) == 2
    assert [
        (p["id"], p["added_at"]) for p in profiles.recent_performers(settings, "local")
    ] == [("7", TIME), ("82", TIME)]
    details = window.details
    monkeypatch.setattr(details.performer_menu, "popup", Mock())
    details.path_context_menu(
        details.properties.visualItemRect(details.properties.topLevelItem(1)).center()
    )
    details.performer_menu.actions()[-1].trigger()
    editor = opened()
    assert editor.name.text() == "Taylor" and editor.aliases.toPlainText() == "One\nTwo"
    assert editor.tags.item(1).checkState() == Qt.CheckState.Checked
    editor.name.setText("Cancelled")
    editor.reject()
    assert performer_data["7"]["name"] == "Taylor"
    window.tabs.setCurrentWidget(recent)
    row = next(
        recent.scenes.topLevelItem(i)
        for i in range(recent.scenes.topLevelItemCount())
        if recent.scenes.topLevelItem(i).pair == ("21", "7")
    )
    recent.matched_menu(recent.scenes.visualItemRect(row).center())
    recent.match_menu.hide()
    recent.match_menu.actions()[0].trigger()
    editor = opened()
    editor.aliases.clear()
    editor.tags.item(1).setCheckState(Qt.CheckState.Unchecked)
    editor.save_button.click()
    qtbot.waitUntil(editor.isHidden)
    assert performer_data["7"]["alias_list"] == performer_data["7"]["tags"] == []
    assert sum(q == api.UPDATE_PERFORMER for _, _, q, _ in requests) == 2
    assert tag.search.text() == '"Taylor"'
    window.history.prepare_path_actions({"/media/Sam A Taylor.mp4": "Video"})
    choices = window.history.edit_performer_menu.actions()
    assert {a.data()["id"] for a in choices} == {"7", "82"}
    next(a for a in choices if a.data()["id"] == "82").trigger()
    editor = opened()
    assert editor.name.text() == "Sam A"
    editor.reject()
    window.tabs.setCurrentWidget(tag)
    tag.picker_menu(tag.picker.rect().center())
    tag.picker_context.actions()[-1].trigger()
    tag.picker_context.hide()
    editor = opened()
    assert editor.name.text() == "Taylor" and not editor.aliases.toPlainText()
    editor.reject()
    window.tabs.setCurrentWidget(page)
    monkeypatch.setattr(page.menu, "popup", Mock())
    page.context_menu(page.grid.visualItemRect(page.grid.currentItem()).center())
    page.menu.actions()[-1].trigger()
    editor = opened()
    assert editor.name.text() == "Taylor"
    editor.reject()
    assert len([q for _, _, q, _ in requests if q == api.UPDATE_PERFORMER]) == 2
    window.tabs.setCurrentWidget(recent)
    recent.search_button.click()
    qtbot.waitUntil(recent.progress.isHidden)
    assert any(
        q == api.UNTAGGED_SCENES and v["q"] == '"Taylor"' for _, _, q, v in requests
    )
    for view in pages:
        view.close_button.click()
    assert window.performer_pages == [original]
    qtbot.waitUntil(lambda: not window.client.network.findChildren(QNetworkReply))


@pytest.mark.parametrize("recent", [True, False])
def test_quick_tag_defaults(qtbot, settings, server, recent):
    profiles.save_instance(settings, "local", server[0], "")
    window = Window(settings)
    qtbot.addWidget(window)
    first = window.open_quick_tag(recent=recent)
    assert not first.auto_search.isChecked() and first.minutes.value() == 10
    first.minutes.setValue(5)
    first.auto_search.setChecked(True)
    first.close_button.click()
    page = window.open_quick_tag(recent=recent)
    assert page.auto_search.isChecked() and page.minutes.value() == 5
    assert page.timer.isActive() == recent
    if not recent:
        page.select_performer(
            {"id": "8", "name": "Sam", "disambiguation": None, "alias_list": []}
        )
        assert page.timer.interval() == 300000 and page.timer.isActive()
        page.search.setText(" ")
        assert not page.timer.isActive()
        page.search.setText("custom")
        assert page.timer.isActive()
    page.auto_search.setChecked(False)
    page.close_button.click()
    qtbot.waitUntil(lambda: not window.client.network.findChildren(QNetworkReply))
    window.close()
    reopened = Window(QSettings(settings.fileName(), QSettings.Format.IniFormat))
    qtbot.addWidget(reopened)
    assert not reopened.quick_tags
    new = reopened.open_quick_tag(recent=recent)
    assert new.minutes.value() == 5 and not new.auto_search.isChecked()
    other = reopened.open_quick_tag(recent=not recent)
    assert other.minutes.value() == 10 and not other.auto_search.isChecked()
    qtbot.waitUntil(lambda: not reopened.client.network.findChildren(QNetworkReply))


def test_quick_tag_session(qtbot, settings, server):
    url, requests = server
    profiles.save_instance(settings, "other", url + "/other", "")
    profiles.save_instance(settings, "local", url, "")
    window = Window(settings)
    qtbot.addWidget(window)

    def idle(host):
        qtbot.waitUntil(lambda: not host.client.network.findChildren(QNetworkReply))

    def select(host, uid):
        host.instances.setCurrentIndex(host.instances.findData(uid))
        idle(host)

    people = [
        {"id": uid, "name": name, "disambiguation": None, "alias_list": []}
        for uid, name in (("8", "Sam"), ("7", "Alex"))
    ]
    first = window.open_quick_tag(people[0])
    first.minutes.setValue(5)
    first.auto_search.setChecked(True)
    first.path_filter.setText("filter a")
    first.search.setText("custom a")
    second = window.open_quick_tag(people[1])
    second.minutes.setValue(7)
    second.auto_search.setChecked(False)
    second.path_filter.setText("filter b")
    second.search.setText("custom b")
    recent = window.open_quick_tag(recent=True)
    recent.minutes.setValue(11)
    recent.auto_search.setChecked(True)
    recent.path_filter.setText("filter c")
    closed = window.open_quick_tag(recent=True)
    closed.minutes.setValue(13)
    closed.auto_search.setChecked(False)
    closed.close_button.click()
    tabs = window.tabs
    tabs.tabBar().moveTab(tabs.indexOf(recent), 0)
    tabs.tabBar().moveTab(tabs.indexOf(second), 2)
    tabs.setCurrentWidget(first)
    idle(window)
    before = profiles.recent_performers(settings, "local")
    assert first.timer.isActive() and first.timer.interval() == 300000
    window.close()
    assert not first.timer.isActive() and not recent.timer.isActive()
    requests.clear()

    def restart():
        host = Window(QSettings(settings.fileName(), QSettings.Format.IniFormat))
        qtbot.addWidget(host)
        idle(host)
        return host

    def verify(host):
        c, b, a = host.quick_tags
        assert [host.tabs.widget(i) for i in range(host.tabs.count())] == [
            c,
            host.queue_page,
            b,
            host.tasks,
            a,
        ]
        assert host.tabs.currentWidget() == a
        assert (a.performer, b.performer) == tuple(people)
        assert [a.search.text(), b.search.text()] == ["custom a", "custom b"]
        assert [p.path_filter.text() for p in (a, b, c)] == [
            "filter a",
            "filter b",
            "filter c",
        ]
        assert [p.minutes.value() for p in (a, b, c)] == [5, 7, 11]
        assert [p.timer.isActive() for p in (a, b, c)] == [True, False, True]
        assert a.timer.interval() == 300000 and c.timer.interval() == 660000
        assert profiles.recent_performers(host.settings, "local") == before

    reopened = restart()
    verify(reopened)
    for recent_mode, minutes in ((False, 7), (True, 13)):
        page = reopened.open_quick_tag(recent=recent_mode)
        assert not page.auto_search.isChecked() and page.minutes.value() == minutes
        page.close_button.click()
    reopened.tabs.setCurrentWidget(reopened.quick_tags[-1])
    select(reopened, "other")
    assert not reopened.quick_tags
    other = reopened.open_quick_tag(recent=True)
    assert other.minutes.value() == 10 and not other.auto_search.isChecked()
    other.minutes.setValue(3)
    other.auto_search.setChecked(True)
    reopened.close()
    last = restart()
    assert len(last.quick_tags) == 1 and last.quick_tags[0].timer.interval() == 180000
    for _ in range(2):
        select(last, "local")
        verify(last)
        select(last, "other")
        assert len(last.quick_tags) == 1 and last.quick_tags[0].timer.isActive()
    assert not any(
        q in (api.ADD_PERFORMER, api.UNTAGGED_SCENES) for _, _, q, _ in requests
    )
    select(last, "local")
    last.quick_tags[0].timer.timeout.emit()
    idle(last)
    assert [v["performer"] for _, _, q, v in requests if q == api.UNTAGGED_SCENES] == [
        "7",
        "8",
    ]
