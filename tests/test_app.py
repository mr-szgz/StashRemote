import json
from datetime import UTC, date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from unittest.mock import Mock

import pytest
import qt_themes
from PySide6.QtCore import QEvent, QPoint, QSettings, Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QMessageBox,
    QSystemTrayIcon,
    QTreeWidget,
)

from stashremote import api, profiles
from stashremote.app import Window
from stashremote.paths import folder_summary
from stashremote.tasks import (
    GENERATED_OPTIONS,
    SCAN_OPTIONS,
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
    window.tabs.setCurrentIndex(2)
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
def server():
    requests = []
    jobs = [job("8", "RUNNING"), job("9", "READY")]

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            query = body["query"]
            requests.append(
                (self.path, self.headers.get("ApiKey"), query, body["variables"])
            )
            if query == api.QUEUE:
                data = {
                    "jobQueue": jobs,
                }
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
                        "defaults": {"scan": DEFAULTS},
                    }
                }
            elif query == api.DIRECTORY:
                directories = {
                    "/media": ["/media/subfolder"],
                    "/media/subfolder": ["/media/subfolder/deep"],
                    "/other": [],
                }
                data = {
                    "directory": {"directories": directories[body["variables"]["path"]]}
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
                data = {"metadataClean": "11"}
                jobs.append(job("11", "READY") | {"description": "Cleaning..."})
            elif query == api.CLEAN_GENERATED:
                data = {"metadataCleanGenerated": "12"}
            elif query == api.LOGS:
                data = {
                    "logs": [{"time": TIME, "level": "Info", "message": "Scan started"}]
                }
            elif query == api.SETTINGS:
                data = {
                    "configuration": {
                        "general": {
                            "parallelTasks": 0,
                            "previewSegments": 12,
                            "previewSegmentDuration": 0.75,
                            "previewAudio": True,
                            "calculateMD5": False,
                            "writeImageThumbnails": True,
                            "transcodeHardwareAcceleration": True,
                        },
                        "defaults": {"scan": DEFAULTS},
                    }
                }
            elif query == api.CONFIGURE_SCAN:
                data = {"configureDefaults": {"scan": {"rescan": True}}}
            elif query == api.CONFIGURE:
                data = {"configureGeneral": {"parallelTasks": 3}}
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
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"data": data}).encode())

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as http:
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
    qtbot.waitUntil(window.generation.widget().isEnabled)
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
    window.remove()
    assert not window.poll.isActive()
    assert not window.instances.count()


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


def test_layout_persists_on_close(qtbot, settings, server):
    url, _ = server
    profiles.save_instance(settings, "local", url, "")
    window = Window(settings)
    qtbot.addWidget(window)
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    window.show()
    qtbot.waitUntil(window.poll.isActive)
    window.resize(1150, 800)
    window.tabifyDockWidget(window.scan_defaults, window.generation)
    window.activity.close()
    window.tabs.tabBar().moveTab(1, 0)
    window.tabs.setCurrentWidget(window.plugins)
    qtbot.waitUntil(lambda: window.plugins.listing.topLevelItemCount() == 2)
    window.plugins.listing.sortItems(2, Qt.SortOrder.DescendingOrder)
    header = window.queue.header()
    header.moveSection(0, 2)
    header.resizeSection(4, 308)
    window.queue.sortItems(3, Qt.SortOrder.DescendingOrder)
    size = window.size()
    window.close()

    reopened = Window(QSettings(settings.fileName(), QSettings.Format.IniFormat))
    qtbot.addWidget(reopened)
    reopened.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    reopened.show()
    assert reopened.size() == size
    assert reopened.generation in reopened.tabifiedDockWidgets(reopened.scan_defaults)
    assert reopened.activity.isHidden()
    assert reopened.tabs.widget(0) == reopened.plugins
    assert reopened.tabs.currentWidget() == reopened.plugins
    qtbot.waitUntil(lambda: reopened.plugins.listing.topLevelItemCount() == 2)
    assert reopened.plugins.listing.sortColumn() == 2
    header = reopened.queue.header()
    assert header.visualIndex(0) == 2
    assert header.sectionSize(4) == 308
    assert header.sortIndicatorSection() == 3
    assert header.sortIndicatorOrder() == Qt.SortOrder.DescendingOrder


def test_queue_columns(qtbot, settings, server):
    url, _ = server
    profiles.save_instance(settings, "local", url, "")
    window = Window(settings)
    qtbot.addWidget(window)
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    window.show()
    qtbot.waitUntil(window.log_poll.isActive)
    qtbot.waitUntil(window.poll.isActive)
    qtbot.waitUntil(window.generation.widget().isEnabled)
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
    dock = window.task_details
    assert window.dockWidgetArea(dock) == Qt.DockWidgetArea.RightDockWidgetArea
    assert window.queue.headerItem().text(5) == "Duration"
    jobs = [job("1", "READY"), job("2", "RUNNING")]
    window.show_queue(jobs)
    ready, running = window.rows()
    assert ready.text(5) == ""
    duration = running.text(5)
    assert duration
    qtbot.mouseClick(
        window.queue.viewport(),
        Qt.MouseButton.LeftButton,
        pos=window.queue.visualItemRect(running).center(),
    )
    assert dock.summary.text() == "Scan library\nRunning 12.5%"
    qtbot.waitUntil(lambda: running.text(5) != duration)
    jobs[1].update(status="FAILED", endTime="2026-12-18T11:22:03Z", error="Scan failed")
    window.show_queue(jobs)
    assert running.text(5) == "25:02:03"
    assert not window.duration_timer.isActive()
    assert "Failed" in dock.summary.text()
    properties = dock.properties
    assert [
        properties.topLevelItem(i).text(0)
        for i in range(properties.topLevelItemCount())
    ] == ["ID", "Added", "Started", "Ended", "Subtasks", "Error"]
    assert properties.topLevelItem(5).text(1) == "Scan failed"
    window.show_queue([])
    assert properties.topLevelItemCount() == 0
    assert not dock.summary.text()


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
        "Plugins",
        "Tasks",
        "Paths",
    ]
    tabs.tabBar().moveTab(1, 0)
    general, defaults = window.settings_docks
    for dock in window.settings_docks:
        assert window.dockWidgetArea(dock) == Qt.DockWidgetArea.RightDockWidgetArea
    qtbot.waitUntil(general.widget().isEnabled)
    assert defaults.values() == DEFAULTS
    general.hide()
    general.toggleViewAction().trigger()
    assert not general.isHidden()
    parallel = general.numbers["parallelTasks"]
    parallel.setValue(3)
    defaults.flags["rescan"].click()
    general.save.click()
    qtbot.waitUntil(general.widget().isEnabled)
    assert (api.CONFIGURE, {"general": {"parallelTasks": 3}}) in [
        r[2:] for r in requests
    ]
    assert defaults.save.isEnabled()
    assert defaults.flags["rescan"].isChecked()
    parallel.setValue(4)
    defaults.save.click()
    qtbot.waitUntil(defaults.widget().isEnabled)
    assert (api.CONFIGURE_SCAN, {"scan": DEFAULTS | {"rescan": True}}) in [
        r[2:] for r in requests
    ]
    assert parallel.value() == 4
    assert general.save.isEnabled()
    general.reset.click()
    assert not general.save.isEnabled()
    qtbot.waitUntil(window.poll.isActive)
    plugins = window.plugins
    tabs.setCurrentWidget(plugins)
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


def test_activity_dock(qtbot, settings, server):
    url, requests = server
    profiles.save_instance(settings, "local", url, "")
    window = Window(settings)
    qtbot.addWidget(window)
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    window.show()
    dock = window.activity
    assert window.dockWidgetArea(dock) == Qt.DockWidgetArea.BottomDockWidgetArea
    assert dock.widget().isAncestorOf(window.logs)
    qtbot.waitUntil(window.poll.isActive)
    qtbot.waitUntil(window.log_poll.isActive)
    assert window.queue.isVisible() and window.logs.isVisible()
    assert window.logs.topLevelItem(0).text(2) == "Scan started"
    dock.close()
    assert not window.log_poll.isActive()
    window.refresh_button.click()
    qtbot.waitUntil(window.poll.isActive)
    qtbot.waitUntil(window.generation.widget().isEnabled)
    assert [r[2] for r in requests].count(api.LOGS) == 1
    dock.toggleViewAction().trigger()
    qtbot.waitUntil(window.log_poll.isActive)
    assert [r[2] for r in requests].count(api.LOGS) == 2


def test_activity_actions(qtbot, settings, monkeypatch):
    window = Window(settings)
    qtbot.addWidget(window)
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    window.show()
    entries = [
        {"time": TIME, "level": "Info", "message": f"Line {i}"} for i in range(50)
    ]
    window.show_logs(entries)
    scroll = window.logs.verticalScrollBar()
    qtbot.waitUntil(lambda: scroll.maximum() > 0)
    window.logs.scrollToBottom()
    assert scroll.value() > scroll.minimum()
    window.scroll_to_top.click()
    assert scroll.value() == scroll.minimum()

    clipboard = Mock()
    monkeypatch.setattr(QApplication, "clipboard", lambda: clipboard)
    window.copy_output.click()
    time = window.logs.topLevelItem(0).text(0)
    clipboard.setText.assert_called_once_with(
        "\n".join(f"{time}\tInfo\tLine {i}" for i in range(50))
    )
    window.clear_output.click()
    assert window.logs.topLevelItemCount() == 0
    window.show_logs([*entries, entries[-1]])
    assert window.logs.topLevelItemCount() == 1
    assert window.logs.topLevelItem(0).text(2) == "Line 49"


def test_queue_selection(qtbot, settings, server, monkeypatch):
    url, requests = server
    profiles.save_instance(settings, "local", url, "")
    window = Window(settings)
    qtbot.addWidget(window)
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    window.activity.hide()
    window.show()
    qtbot.waitUntil(window.poll.isActive)
    qtbot.waitUntil(window.generation.widget().isEnabled)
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
    assert sorted(r[2] for r in requests) == sorted([api.QUEUE, api.SETTINGS])
    window.select_done.click()
    window.cancel_all.click()
    assert selected() == {"8", "10", "11", "12", "13", "14"}
    assert sorted(r[2] for r in requests) == sorted([api.QUEUE, api.SETTINGS])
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
    qtbot.waitUntil(window.generation.widget().isEnabled)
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
    qtbot.waitUntil(window.generation.widget().isEnabled)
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


@pytest.mark.parametrize("submitted", [False, True])
def test_duplicate_on_tasks(qtbot, task_window, submitted):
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
    assert not window.task_details.summary.text()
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
    dock = window.task_templates
    dock.save_template(dict(original, jobId="123", addTime=TIME))
    dock.load("local")
    dock.listing.setCurrentRow(0)
    dock.create_button.click()
    assert window.tasks.drafts.currentItem().task == original
    editor = open_dialog(None)
    assert editor.snapshot() == original
    editor.reject()


def test_task_templates(qtbot, task_window, monkeypatch):
    window, _, open_dialog = task_window
    dock = window.task_templates
    assert window.dockWidgetArea(dock) == Qt.DockWidgetArea.RightDockWidgetArea
    tasks = window.tasks
    dialog = open_dialog(0)
    dialog.scope.setCurrentIndex(1)
    dialog.path.setText("/media/subfolder")
    dialog.add_path()
    dialog.time_mode.setCurrentIndex(1)
    original = dialog.snapshot()
    dialog.submit.click()
    monkeypatch.setattr(tasks.menu, "popup", Mock())
    monkeypatch.setattr(dock.menu, "popup", Mock())
    tasks.task_menu(tasks.drafts.visualItemRect(tasks.drafts.currentItem()).center())
    tasks.menu.actions()[-1].trigger()
    listing = dock.listing
    item = listing.currentItem()
    name = f"Scan library - {date.today()}"
    assert item.text() == name
    assert item.template == dict(original, name=name)
    listing.itemDoubleClicked.emit(item)
    editor = next(d for d in window.findChildren(TaskDialog) if d.isVisible())
    qtbot.waitUntil(editor.isEnabled)
    assert editor.snapshot() == item.template
    editor.template_name.setText("Recent scans")
    editor.time_mode.setCurrentIndex(editor.time_mode.findData(2))
    editor.duration.setValue(5)
    editor.checks["rescan"].click()
    editor.submit.click()
    dock.load("other")
    assert listing.count() == 0
    dock.load("local")
    assert listing.item(0).text() == "Recent scans"
    window.tabs.setCurrentWidget(window.queue_page)
    dock.template_menu(listing.visualItemRect(listing.item(0)).center())
    create, edit, delete = dock.menu.actions()
    edit.trigger()
    editor = next(d for d in window.findChildren(TaskDialog) if d.isVisible())
    qtbot.waitUntil(editor.isEnabled)
    assert editor.duration.value() == 5
    editor.reject()
    create.trigger()
    assert window.tabs.currentWidget() == tasks
    assert tasks.drafts.selectedItems() == [tasks.drafts.topLevelItem(1)]
    assert tasks.drafts.topLevelItem(0).task == original
    draft = tasks.drafts.currentItem().task
    assert draft["paths"] == original["paths"]
    assert task_options(draft)["filter"] == {"minModTime": "<300m"}
    assert draft["checks"]["rescan"] != original["checks"]["rescan"]
    assert "name" not in draft
    dock.save_template(dict(original, jobId="123", addTime=TIME))
    assert "jobId" not in listing.currentItem().template
    assert "addTime" not in listing.currentItem().template
    dock.save_template(original)
    assert listing.currentItem().text() == f"{name} 2"
    listing.selectAll()
    dock.template_menu(listing.visualItemRect(listing.item(0)).center())
    assert not create.isEnabled() and not edit.isEnabled()
    confirm = Mock(
        side_effect=[QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes]
    )
    monkeypatch.setattr(QMessageBox, "question", confirm)
    dock.delete_button.click()
    assert listing.count() == 3
    delete.trigger()
    assert listing.count() == 0
    dock.load("local")
    assert listing.count() == 0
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
    properties = window.task_details.properties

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
    assert window.task_details.summary.text() == "Clean library"
    assert settings_rows() == {"Job ID": "11", **expected}
    window.tabs.setCurrentWidget(window.queue_page)
    assert settings_rows()["ID"] == "11"
    window.tabs.setCurrentWidget(tasks)
    assert settings_rows() == {"Job ID": "11", **expected}
    assert not tasks.queue_button.isEnabled()
    tasks.edit_button.click()
    check_details()
    tasks.buttons["Generate covers"].click()
    assert tasks.drafts.topLevelItemCount() == 2
    assert window.task_details.summary.text() == "Generate covers"
    assert not settings_rows()
    tasks.drafts.clearSelection()
    assert not window.task_details.summary.text()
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
    properties = window.task_details.properties
    assert properties.topLevelItem(0).text(1) == "/media/subfolder"
    assert properties.topLevelItem(1).text(1) == "3 days"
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
        [api.QUEUE, api.SETTINGS, api.SCAN_SETTINGS]
    )


def test_path_filter(qtbot, settings, server):
    url, requests = server
    profiles.save_instance(settings, "local", url, "")
    window = Window(settings)
    qtbot.addWidget(window)
    page = window.paths
    window.tabs.setCurrentWidget(page)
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
    window.tabs.setCurrentWidget(page)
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


def test_path_browser(qtbot, settings, server, monkeypatch):
    url, _ = server
    profiles.save_instance(settings, "local", url, "")
    window = Window(settings)
    qtbot.addWidget(window)
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    window.show()
    qtbot.waitUntil(window.poll.isActive)
    page = window.paths
    dock = window.path_details
    window.tabs.setCurrentWidget(page)
    assert window.dockWidgetArea(dock) == Qt.DockWidgetArea.RightDockWidgetArea
    assert not dock.favorite.isEnabled()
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
    dock.favorite.click()
    assert root.text(0) == "★"
    assert page.expand_button.isEnabled()
    assert root.foreground(0).color().name() == "#52d681"
    root.setExpanded(True)
    qtbot.waitUntil(lambda: "/media/subfolder" in page.folder_stats)
    child = root.child(0)
    child.setSelected(True)
    monkeypatch.setattr(page.menu, "popup", Mock())
    page.context_menu(page.tree.visualItemRect(child).center())
    page.menu.popup.assert_called_once()
    assert page.expand_action.isEnabled()
    assert not page.collapse_action.isEnabled()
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
    assert dock.favorite.text() == "Remove from favorites"
    dock.favorite.click()
    assert root.text(0) == child.text(0) == "☆"
    assert child.foreground(0).color().name() == "#888888"
    page.tree.clearSelection()
    assert not dock.favorite.isEnabled()
    page.tree.setCurrentItem(root)
    dock.favorite.click()
    window.tabs.tabBar().moveTab(3, 0)
    window.close()
    reopened = Window(settings)
    qtbot.addWidget(reopened)
    assert reopened.tabs.currentWidget() == reopened.tabs.widget(0) == reopened.paths
    qtbot.waitUntil(lambda: "/media" in reopened.paths.folder_stats)
    assert reopened.paths.paths["/media"].text(0) == "★"
