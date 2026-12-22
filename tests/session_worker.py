"""Isolated Windows session exercised by test_session_resources."""

import itertools
import sys
import tracemalloc
from importlib.metadata import version
from time import monotonic, process_time

import psutil
from PySide6.QtCore import Qt, QTimer
from PySide6.QtNetwork import QNetworkReply
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from stashremote.app import Window
from stashremote.profiles import SessionSettings, save_instance

MIB = 1024**2


def main():
    app = QApplication([])
    settings = SessionSettings()
    save_instance(settings, "local", sys.argv[1], "")
    window = Window(settings)
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    window.poll.setInterval(60000)
    window.log_poll.setInterval(60000)
    window.show()
    tree = window.history.table
    window.activity_tabs.setCurrentWidget(window.history)
    while not (
        window.poll.isActive()
        and window.log_poll.isActive()
        and window.instance_settings.isEnabled()
    ):
        QTest.qWait(10)
    window.history.filter.setCurrentText("Videos")
    assert tree.topLevelItemCount() == 101
    process = psutil.Process()
    start = monotonic()
    print("Build", version("stashremote"), flush=True)
    timer = QTimer()
    ticks = []

    def tick():
        ticks.append(monotonic())

    timer.timeout.connect(tick)
    timer.start(20)

    def sample(label, work):
        print("Starting", label, flush=True)
        ticks.clear()
        tick()
        before = process_time()
        work()
        tick()
        elapsed = ticks[-1] - ticks[0]
        cpu = (process_time() - before) * 100 / elapsed
        gap = max(b - a for a, b in itertools.pairwise(ticks)) * 1000
        private = process.memory_info().private / MIB
        replies = len(window.client.network.findChildren(QNetworkReply))
        print(
            f"{label} t={monotonic() - start:.2f}s private={private:.2f}MiB cpu={cpu:.1f}% "
            f"threads={process.num_threads()} handles={process.num_handles()} "
            f"ram={psutil.virtual_memory().percent}% gap={gap:.1f}ms replies={replies}",
            flush=True,
        )
        return private, cpu, gap, replies

    def idle():
        QTest.qWait(400)

    def poll(request):
        for _ in range(10):
            request()
            QTest.qWait(40)

    def task_burst():
        for i in range(10):
            window.observe_tasks(
                [
                    {
                        "id": "12",
                        "description": "Scan",
                        "addTime": "2026-12-17T10:20:00Z",
                        "subTasks": [f"Batch {i} message {n}" for n in range(100)],
                    }
                ]
            )
            QTest.qWait(40)
        window.observe_tasks([])

    def sweep():
        for index in range(100):
            tree.setCurrentItem(tree.topLevelItem(index))
            app.processEvents()

    sample("warmup", idle)
    baseline = sample("idle", idle)
    sample("queue", lambda: poll(window.refresh_queue))
    sample("logs", lambda: poll(window.refresh_logs))
    sample("tasks", task_burst)
    window.showMinimized()
    QTest.qWait(100)
    assert window.isHidden()
    sample("tray-queue", lambda: poll(window.refresh_queue))
    sample("tray-logs", lambda: poll(window.refresh_logs))
    sample("tray-tasks", task_burst)
    window.restore_from_tray()
    tracemalloc.start()
    sample("warm-sweep", sweep)
    samples = [sample("idle-0", idle)]
    for cycle in range(1, 7):
        sample(f"sweep-{cycle}", sweep)
        samples.append(sample(f"idle-{cycle}", idle))
        if cycle == 3:
            print(*tracemalloc.take_snapshot().statistics("lineno")[:12], sep=chr(10))
        if cycle >= 3:
            recent = samples[-3:]
            assert not all(row[0] > samples[0][0] + 12 for row in recent), (
                cycle,
                samples,
            )
            assert not all(row[1] > baseline[1] + 25 for row in recent), (
                cycle,
                samples,
            )
            assert not all(row[2] > max(250, baseline[2] * 5) for row in recent), (
                cycle,
                samples,
            )
            # Six HTTP connections can be active. Repeated excess is queued work.
            assert not all(row[3] > baseline[3] + 6 for row in recent), (cycle, samples)
    sample("settled", idle)
    assert not window.client.network.findChildren(QNetworkReply)
    assert ("File ID", "42") in window.details.server_rows
    window.close()


if __name__ == "__main__":
    main()
