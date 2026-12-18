from PySide6.QtCore import QCoreApplication, QLockFile, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket


class Instance(QLocalServer):
    activated = Signal()

    def __init__(self, name, directory):
        super().__init__()
        self.name = name
        self.lock = QLockFile(str(directory / "instance.lock"))
        self.lock.setStaleLockTime(0)
        self.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self.newConnection.connect(self.accept_activation)
        # The lock publishes our PID, so start listening before claiming it.
        self.listen(f"{name}-{QCoreApplication.applicationPid()}")

    def activate_running(self):
        pid, _, _ = self.lock.getLockInfo()
        socket = QLocalSocket()
        socket.connectToServer(f"{self.name}-{pid}")
        return socket.waitForConnected()

    def accept_activation(self):
        self.nextPendingConnection().deleteLater()
        self.activated.emit()
