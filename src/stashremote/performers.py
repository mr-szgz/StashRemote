from functools import partial
from itertools import batched
from secrets import randbelow

from PySide6.QtCore import (
    QDateTime,
    QModelIndex,
    QSize,
    QStringListModel,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QCompleter,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from . import api
from .profiles import recent_performers, save_recent_performers
from .properties import list_summary

PERFORMER_SORTS = {
    "Date Modified": "updated_at",
    "Date Added": "created_at",
    "Name": "name",
    "Rating": "rating",
    "Birthdate": "birthdate",
    "Career Start": "career_start",
    "Career End": "career_end",
    "Height": "height",
    "Weight": "weight",
    "Measurements": "measurements",
    "Penis Length": "penis_length",
    "Scene Count": "scenes_count",
    "Scene Duration": "scenes_duration",
    "Scene File Size": "scenes_size",
    "Latest Scene": "latest_scene",
    "Gallery Count": "galleries_count",
    "Image Count": "images_count",
    "Tag Count": "tag_count",
    "Play Count": "play_count",
    "Last Played": "last_played_at",
    "O Counter": "o_counter",
    "Last O": "last_o_at",
    "ID": "id",
    "Random": "random",
}


def performer_label(performer):
    name = performer["name"]
    if performer["disambiguation"]:
        name += f" ({performer['disambiguation']})"
    return name


def search_field(layout, placeholder, submit):
    row = QHBoxLayout()
    layout.addLayout(row)
    field = QLineEdit()
    field.setPlaceholderText(placeholder)
    field.setClearButtonEnabled(True)
    field.returnPressed.connect(submit)
    row.addWidget(field)
    button = QPushButton("Search")
    button.clicked.connect(submit)
    row.addWidget(button)
    return field


class Performers(QWidget):
    chosen = Signal(dict)

    def __init__(self, host):
        super().__init__()
        self.host = host
        self.serial = 0
        self.query = None
        self.auto_load = False
        layout = QVBoxLayout(self)
        self.search = search_field(layout, "Search performers", self.refresh)
        row = QHBoxLayout()
        layout.addLayout(row)
        self.sort = QComboBox()
        self.sort.setAccessibleName("Sort by")
        for label, field in PERFORMER_SORTS.items():
            self.sort.addItem(label, field)
        self.sort.currentIndexChanged.connect(self.refresh)
        row.addWidget(self.sort)
        self.direction = QComboBox()
        self.direction.setAccessibleName("Sort direction")
        self.direction.addItem("Descending", "DESC")
        self.direction.addItem("Ascending", "ASC")
        self.direction.currentIndexChanged.connect(self.refresh)
        row.addWidget(self.direction)
        row.addStretch()
        self.status = QLabel()
        row.addWidget(self.status)
        self.grid = QListWidget()
        self.grid.setViewMode(QListWidget.ViewMode.IconMode)
        self.grid.setMovement(QListWidget.Movement.Static)
        self.grid.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.grid.setIconSize(QSize(128, 160))
        self.grid.setGridSize(QSize(156, 204))
        self.grid.setWordWrap(True)
        layout.addWidget(self.grid)
        self.more = QPushButton("Load More")
        self.more.hide()
        self.more.clicked.connect(self.load_more)
        layout.addWidget(self.more, alignment=Qt.AlignmentFlag.AlignHCenter)
        self.grid.verticalScrollBar().valueChanged.connect(self.scrolled)
        self.grid.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.grid.customContextMenuRequested.connect(self.context_menu)
        self.menu = QMenu(self.grid)
        self.menu.addAction("Quick Tag Performer", self.choose)

    def choose(self):
        self.chosen.emit(self.grid.currentItem().data(Qt.ItemDataRole.UserRole))

    def context_menu(self, pos):
        item = self.grid.itemAt(pos)
        if item:
            self.grid.setCurrentItem(item)
            self.menu.popup(self.grid.viewport().mapToGlobal(pos))

    def reset(self):
        self.serial += 1
        self.query = None
        self.auto_load = False
        self.more.hide()
        self.grid.clear()
        self.status.clear()
        self.search.clear()

    def refresh(self):
        self.serial += 1
        self.auto_load = False
        self.more.hide()
        self.grid.clear()
        self.page = 1
        sort = self.sort.currentData()
        if sort == "random":
            sort = f"random_{randbelow(100_000_000)}"
        self.query = {
            "q": self.search.text().strip(),
            "sort": sort,
            "direction": self.direction.currentData(),
        }
        self.load_page()

    def load_more(self):
        self.auto_load = True
        self.load_page()

    def scrolled(self, value):
        if (
            self.auto_load
            and self.more.isVisible()
            and value > 0
            and value == self.grid.verticalScrollBar().maximum()
        ):
            self.more.click()

    def load_page(self):
        serial = self.serial
        self.more.setEnabled(False)
        self.status.setText("Searching…")
        url, key = self.host.instances.currentText(), self.host.key

        def receive(data):
            if serial != self.serial:
                return
            result = data["findPerformers"]
            for performer in result["performers"]:
                item = QListWidgetItem(performer_label(performer), self.grid)
                item.setData(Qt.ItemDataRole.UserRole, performer)
                item.setToolTip(item.text())
                if performer["image_path"]:
                    self.host.client.portrait(
                        url,
                        key,
                        performer["image_path"],
                        partial(self.show_image, serial, item),
                    )
            self.page += 1
            self.more.setVisible(self.grid.count() < result["count"])
            self.more.setEnabled(True)
            self.status.setText(f"{self.grid.count()} of {result['count']} performers")

        self.host.client.send(
            url, key, api.PERFORMERS, {**self.query, "page": self.page}, receive
        )

    def show_image(self, serial, item, data):
        if serial == self.serial:
            image = QPixmap()
            image.loadFromData(data)
            item.setIcon(
                QIcon(
                    image.scaled(
                        self.grid.iconSize(),
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                )
            )


class PerformerPicker(QLineEdit):
    clicked = Signal()

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()


class QuickTagScenes(QWidget):
    recents_changed = Signal()

    def __init__(self, host):
        super().__init__()
        self.host = host
        self.serial = 0
        self.lookup_serial = 0
        self.performer = None
        layout = QVBoxLayout(self)
        self.picker = PerformerPicker()
        self.picker.clicked.connect(self.show_recent)
        self.picker.setPlaceholderText("Search performers")
        self.picker.setClearButtonEnabled(True)
        picker_row = QHBoxLayout()
        layout.addLayout(picker_row)
        picker_row.addWidget(self.picker)
        self.new = QPushButton("New")
        self.new.setEnabled(False)
        self.new.clicked.connect(self.create_performer)
        picker_row.addWidget(self.new)
        self.names = QStringListModel(self)
        self.completer = QCompleter(self.names, self)
        self.completer.setCompletionMode(
            QCompleter.CompletionMode.UnfilteredPopupCompletion
        )
        self.picker.setCompleter(self.completer)
        self.completer.activated[QModelIndex].connect(self.choose)
        self.delay = QTimer(self, singleShot=True, interval=250)
        self.delay.timeout.connect(self.lookup)
        self.picker.textEdited.connect(self.edit_performer)
        self.query_panel = QWidget()
        query_layout = QVBoxLayout(self.query_panel)
        query_layout.setContentsMargins(0, 0, 0, 0)
        self.search = search_field(query_layout, "Search scenes", self.refresh)
        self.search.textChanged.connect(self.clear_results)
        layout.addWidget(self.query_panel)
        self.scenes = QTreeWidget()
        self.scenes.setUniformRowHeights(True)
        self.scenes.setRootIsDecorated(False)
        self.scenes.setHeaderLabels(["Path", "Date Added", "Tags", "Performers"])
        header = self.scenes.header()
        header.setSectionsMovable(True)
        header.setFirstSectionMovable(True)
        for column, width in enumerate((380, 180, 200, 200)):
            header.resizeSection(column, width)
        header.setSortIndicator(1, Qt.SortOrder.DescendingOrder)
        self.scenes.setSortingEnabled(True)
        self.scenes.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        layout.addWidget(self.scenes)
        row = QHBoxLayout()
        layout.addLayout(row)
        self.status = QLabel()
        row.addWidget(self.status)
        row.addStretch()
        self.select_all = QPushButton("Select All")
        self.select_all.clicked.connect(self.scenes.selectAll)
        row.addWidget(self.select_all)
        self.add = QPushButton("Add Performer to Scenes")
        self.add.clicked.connect(self.apply)
        self.scenes.itemSelectionChanged.connect(self.update_selection)
        row.addWidget(self.add)

    def reset(self):
        self.picker.clear()
        self.new.setEnabled(False)
        self.clear_performer()
        self.live_matches = ()
        self.matches = []
        self.names.setStringList([])

    def clear_performer(self):
        self.lookup_serial += 1
        self.delay.stop()
        self.performer = None
        self.query_panel.setEnabled(False)
        self.search.clear()
        self.clear_results()

    def show_recent(self):
        if self.performer is not None:
            self.picker.selectAll()
        elif self.picker.text().strip():
            self.show_matches(
                self.recent_matches(self.picker.text()), self.live_matches
            )
            return
        self.show_matches(self.recent_matches(""))

    def recent_matches(self, text):
        query = text.strip().casefold()
        return [
            p
            for p in recent_performers(
                self.host.settings, self.host.instances.currentData()
            )
            if query in performer_label(p).casefold()
            or any(query in alias.casefold() for alias in p["alias_list"])
        ]

    def show_matches(self, recent, live=()):
        self.live_matches = live
        matches = {p["id"]: p for p in recent}
        matches.update((p["id"], p) for p in live)
        self.matches = list(matches.values())
        self.names.setStringList([performer_label(p) for p in self.matches])
        if self.picker.hasFocus():
            self.completer.complete()

    def edit_performer(self, text):
        self.clear_performer()
        self.new.setEnabled(bool(text.strip()))
        self.show_matches(self.recent_matches(text))
        if text.strip():
            self.delay.start()

    def lookup(self):
        serial = self.lookup_serial

        def receive(data):
            if serial != self.lookup_serial:
                return
            self.show_matches(
                self.recent_matches(self.picker.text()),
                data["findPerformers"]["performers"],
            )

        self.host.client.send(
            self.host.instances.currentText(),
            self.host.key,
            api.PERFORMERS,
            {"q": self.picker.text(), "page": 1},
            receive,
        )

    def choose(self, index):
        self.select_performer(self.matches[index.row()])

    def create_performer(self):
        name = self.picker.text()
        self.clear_performer()
        self.set_controls_enabled(False)
        send = partial(
            self.host.client.send, self.host.instances.currentText(), self.host.key
        )

        def created(data):
            self.set_controls_enabled(True)
            self.select_performer(data["performerCreate"])

        def checked(data):
            if data["findPerformers"]["count"]:
                self.set_controls_enabled(True)
                self.status.setText("Performer already exists")
                return
            aliases = [name.replace(" ", "_"), name.replace(" ", "")]
            send(
                api.CREATE_PERFORMER,
                {"input": {"name": name, "alias_list": aliases}},
                created,
            )

        send(api.PERFORMER_NAME, {"name": name}, checked)

    def select_performer(self, performer):
        self.new.setEnabled(False)
        self.lookup_serial += 1
        self.delay.stop()
        self.performer = performer
        uid = self.host.instances.currentData()
        recent = recent_performers(self.host.settings, uid)
        entry = {
            k: performer[k] for k in ("id", "name", "disambiguation", "alias_list")
        }
        ordered = [entry] + [p for p in recent if p["id"] != performer["id"]]
        limit = self.host.app_settings.recent_limit.value()
        save_recent_performers(self.host.settings, uid, ordered[:limit])
        self.recents_changed.emit()
        self.picker.setText(performer_label(performer))
        self.query_panel.setEnabled(True)
        names = [performer["name"], *performer["alias_list"]]
        self.search.setText(" OR ".join(f'"{name}"' for name in names))
        self.search.setCursorPosition(0)
        self.refresh()

    def clear_results(self):
        self.serial += 1
        self.host.progress.hide()
        self.scenes.clear()
        self.status.clear()
        self.select_all.setEnabled(False)
        self.add.setEnabled(False)

    def update_selection(self):
        selected = len(self.scenes.selectedItems())
        self.add.setEnabled(selected > 0)
        total = self.scenes.topLevelItemCount()
        self.status.setText(
            f"{selected} of {total} scenes selected" if total else "No matching scenes"
        )

    def refresh(self):
        self.clear_results()
        if self.performer is None or not self.search.text().strip():
            return
        self.scenes.setEnabled(False)
        self.status.setText("Searching…")
        progress = self.host.progress
        progress.setRange(0, 0)
        progress.setFormat("Searching scenes %v / %m")
        progress.show()
        self.load_page(self.serial, 1)

    def load_page(self, serial, page):
        def receive(data):
            if serial != self.serial:
                return
            result = data["findScenes"]
            items = []
            for scene in result["scenes"]:
                paths = [file["path"] for file in scene["files"]]
                added = QDateTime.fromString(scene["created_at"], Qt.DateFormat.ISODate)
                tags = [tag["name"] for tag in scene["tags"]]
                performers = [performer_label(p) for p in scene["performers"]]
                item = QTreeWidgetItem()
                item.paths, item.tags, item.performers = paths, tags, performers
                item.setData(1, Qt.ItemDataRole.DisplayRole, added.toLocalTime())
                for column, values in ((0, paths), (2, tags), (3, performers)):
                    item.setText(column, list_summary(values))
                    item.setToolTip(column, "\n".join(values))
                item.setData(0, Qt.ItemDataRole.UserRole, scene["id"])
                items.append(item)
            self.scenes.addTopLevelItems(items)
            loaded = self.scenes.topLevelItemCount()
            self.host.progress.setMaximum(result["count"])
            self.host.progress.setValue(loaded)
            if loaded < result["count"]:
                self.load_page(serial, page + 1)
                return
            self.host.progress.hide()
            self.scenes.setEnabled(True)
            self.select_all.setEnabled(bool(loaded))
            self.update_selection()

        self.host.client.send(
            self.host.instances.currentText(),
            self.host.key,
            api.UNTAGGED_SCENES,
            {"q": self.search.text(), "performer": self.performer["id"], "page": page},
            receive,
        )

    def set_controls_enabled(self, enabled):
        controls = (
            self,
            self.close_button,
            self.host.performers.menu,
            self.host.history.quick_tag_menu,
            self.host.instances,
            self.host.menuBar(),
            self.host.instances_page,
        )
        for control in controls:
            control.setEnabled(enabled)

    def apply(self):
        ids = [
            item.data(0, Qt.ItemDataRole.UserRole)
            for item in self.scenes.selectedItems()
        ]
        progress = self.host.progress
        progress.setRange(0, len(ids))
        progress.setFormat("Adding performer %v / %m")
        progress.setValue(0)
        progress.show()
        self.set_controls_enabled(False)
        batches = iter(batched(ids, 100))

        def send_batch():
            batch = next(batches)

            def complete(data):
                progress.setValue(progress.value() + len(data["bulkSceneUpdate"]))
                if progress.value() < len(ids):
                    send_batch()
                    return
                self.set_controls_enabled(True)
                self.refresh()

            self.host.client.send(
                self.host.instances.currentText(),
                self.host.key,
                api.ADD_PERFORMER,
                {"ids": batch, "performer": self.performer["id"]},
                complete,
            )

        send_batch()
