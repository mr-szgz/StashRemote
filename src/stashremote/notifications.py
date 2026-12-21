"""Native task notifications and routing to the existing window."""

import sys
from datetime import datetime

from PySide6.QtCore import QObject, Signal


def concise(value, limit):
    text = " ".join(value.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def notification_text(event, job, instance, config):
    title = f"{concise(job['description'].removesuffix('...'), 40)} {event}"
    lines = [instance] if instance else []
    if event == "started" and config and config.get("paths"):
        paths = config["paths"]
        lines.append(paths[0] if len(paths) == 1 else f"{len(paths)} paths")
    if event == "completed":
        if job["startTime"] and job["endTime"]:
            start = datetime.fromisoformat(job["startTime"])
            end = datetime.fromisoformat(job["endTime"])
            minutes, seconds = divmod(int((end - start).total_seconds()), 60)
            hours, minutes = divmod(minutes, 60)
            parts = [f"{hours}h"] if hours else []
            if hours or minutes:
                parts.append(f"{minutes}m")
            parts.append(f"{seconds}s")
            lines.append("Duration " + " ".join(parts))
        if job["error"]:
            lines.append(concise(job["error"].splitlines()[0], 80))
    return title, "\n".join(lines)


if sys.platform == "win32":
    import ctypes
    import winreg
    from importlib.metadata import distribution
    from pathlib import Path
    from secrets import token_urlsafe
    from xml.etree import ElementTree as ET

    from platformdirs import user_runtime_path
    from PySide6.QtCore import QCoreApplication, QLockFile
    from PySide6.QtNetwork import QLocalServer, QLocalSocket
    from winrt.windows.data.xml.dom import XmlDocument
    from winrt.windows.ui.notifications import (
        ToastNotification,
        ToastNotificationManager,
    )

    APP_ID = "StashRemote.Desktop"
    PROTOCOL = "stashremote-task"

    def register_notifications():
        root = "Software\\Classes\\"
        icon = distribution("stashremote").locate_file("stashremote/stashremote.ico")
        with winreg.CreateKey(
            winreg.HKEY_CURRENT_USER, root + "AppUserModelId\\" + APP_ID
        ) as key:
            winreg.SetValueEx(key, "DisplayName", 0, winreg.REG_SZ, "StashRemote")
            winreg.SetValueEx(key, "IconUri", 0, winreg.REG_SZ, str(icon))
            winreg.SetValueEx(
                key,
                "CustomActivator",
                0,
                winreg.REG_SZ,
                "{D878D004-90E4-491F-961A-85CBA18BB7F1}",
            )
        python = Path(sys.executable).with_name("pythonw.exe")
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, root + PROTOCOL) as key:
            winreg.SetValueEx(key, "", 0, winreg.REG_SZ, "URL:StashRemote task")
            winreg.SetValueEx(key, "URL Protocol", 0, winreg.REG_SZ, "")
            with winreg.CreateKey(key, r"shell\open\command") as command:
                winreg.SetValueEx(
                    command,
                    "",
                    0,
                    winreg.REG_SZ,
                    f'"{python}" -I -m stashremote.notifications "%1"',
                )

    def toast_xml(token, title, body):
        root = ET.Element(
            "toast", activationType="protocol", launch=f"{PROTOCOL}:{token}"
        )
        binding = ET.SubElement(
            ET.SubElement(root, "visual"), "binding", template="ToastGeneric"
        )
        ET.SubElement(binding, "text", {"hint-maxLines": "1"}).text = title
        for line in body.split("\n", 1):
            ET.SubElement(binding, "text").text = line
        ET.SubElement(root, "audio", silent="true")
        xml = XmlDocument()
        xml.load_xml(ET.tostring(root, encoding="unicode"))
        return xml

    class Notifications(QObject):
        clicked = Signal(tuple)

        def __init__(self, parent):
            super().__init__(parent)
            self.server = QLocalServer(self)
            self.server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
            self.server.newConnection.connect(self.receive)
            self.runs = {}

        def receive(self):
            socket = self.server.nextPendingConnection()

            def read():
                if socket.canReadLine():
                    token = bytes(socket.readLine()).strip().decode()
                    socket.write(b"1")
                    socket.disconnectFromServer()
                    if token in self.runs:
                        self.clicked.emit(self.runs[token])

            socket.disconnected.connect(socket.deleteLater)
            socket.readyRead.connect(read)
            read()

        def show(self, run, title, body):
            if not self.server.isListening():
                register_notifications()
                self.server.listen(f"{APP_ID}-{QCoreApplication.applicationPid()}")
                self.notifier = ToastNotificationManager.create_toast_notifier(APP_ID)
            if len(self.runs) >= 64:
                active = {
                    t.tag for t in ToastNotificationManager.history.get_history(APP_ID)
                }
                self.runs = {
                    token: value
                    for token, value in self.runs.items()
                    if token in active
                }
            token = token_urlsafe(12)
            self.runs[token] = run
            toast = ToastNotification(toast_xml(token, title, body))
            toast.tag = token
            self.notifier.show(toast)

    def activate(pid, token):
        socket = QLocalSocket()
        socket.connectToServer(f"{APP_ID}-{pid}")
        if socket.waitForConnected():
            ctypes.windll.user32.AllowSetForegroundWindow(pid)
            socket.write((token + "\n").encode())
            socket.waitForReadyRead()
            socket.disconnectFromServer()

    if __name__ == "__main__":
        app = QCoreApplication(sys.argv)
        directory = user_runtime_path("StashRemote", appauthor=False)
        pid, _, _ = QLockFile(str(directory / "instance.lock")).getLockInfo()
        activate(pid, sys.argv[1].removeprefix(PROTOCOL + ":"))

else:
    import asyncio

    from desktop_notifier import DesktopNotifier

    class Notifications(QObject):
        clicked = Signal(tuple)

        def __init__(self, parent):
            super().__init__(parent)
            self.notifier = DesktopNotifier(app_name="StashRemote")

        def show(self, run, title, body):
            asyncio.create_task(
                self.notifier.send(
                    title=title, message=body, on_clicked=lambda: self.clicked.emit(run)
                )
            )
