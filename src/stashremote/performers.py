from datetime import UTC, datetime
from functools import partial
from itertools import batched
from secrets import randbelow

from PySide6.QtCore import (
    QDateTime,
    QEvent,
    QItemSelectionModel,
    QModelIndex,
    QSignalBlocker,
    QSize,
    QStringListModel,
    Qt,
    QTimer,
    QUrl,
    Signal,
)
from PySide6.QtGui import QDesktopServices, QIcon, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QCompleter,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSpinBox,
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


def scene_search(performer):
    names = [performer["name"], *performer["alias_list"]]
    return " OR ".join(f'"{name}"' for name in names)


def launch_performer(host, uid):
    base = host.instances.currentText().rstrip("/")
    QDesktopServices.openUrl(QUrl(f"{base}/performers/{uid}"))


class PerformerEditor(QDialog):
    def __init__(self, host, uid):
        super().__init__(host)
        self.setWindowTitle("Edit Performer")
        self.finished.connect(lambda: self.setParent(None))
        self.host = host
        self.uid = uid
        self.url = host.instances.currentText()
        self.key = host.key
        self.instance = host.instances.currentData()
        self.resize(440, 510)
        layout = QVBoxLayout(self)
        form = QFormLayout()
        layout.addLayout(form)
        self.name = QLineEdit()
        form.addRow("Name", self.name)
        self.aliases = QPlainTextEdit()
        self.aliases.setPlaceholderText("One alias per line")
        self.aliases.setMaximumHeight(110)
        form.addRow("Aliases", self.aliases)
        self.search = QLineEdit()
        self.search.setClearButtonEnabled(True)
        form.addRow("Tags", self.search)
        self.tags = QListWidget()
        layout.addWidget(self.tags)
        self.search.textChanged.connect(self.filter_tags)
        button = QDialogButtonBox.StandardButton
        self.buttons = QDialogButtonBox(button.Save | button.Cancel)
        layout.addWidget(self.buttons)
        self.buttons.rejected.connect(self.reject)
        self.buttons.accepted.connect(self.save)
        self.save_button = self.buttons.button(button.Save)
        self.save_button.setEnabled(False)
        self.name.setEnabled(False)
        self.aliases.setEnabled(False)
        self.search.setEnabled(False)
        host.client.send(
            self.url, self.key, api.EDIT_PERFORMER, {"id": uid}, self.loaded
        )

    def loaded(self, data):
        person = data["findPerformer"]
        self.name.setText(person["name"])
        self.aliases.setPlainText("\n".join(person["alias_list"]))
        assigned = {tag["id"] for tag in person["tags"]}
        for tag in data["findTags"]["tags"]:
            item = QListWidgetItem(tag["name"], self.tags)
            item.setData(Qt.ItemDataRole.UserRole, tag["id"])
            item.setCheckState(
                Qt.CheckState.Checked
                if tag["id"] in assigned
                else Qt.CheckState.Unchecked
            )
        self.name.setEnabled(True)
        self.aliases.setEnabled(True)
        self.search.setEnabled(True)
        self.save_button.setEnabled(True)
        self.name.textChanged.connect(
            lambda text: self.save_button.setEnabled(bool(text.strip()))
        )
        self.name.setFocus()

    def filter_tags(self, text):
        for i in range(self.tags.count()):
            item = self.tags.item(i)
            item.setHidden(text.casefold() not in item.text().casefold())

    def save(self):
        self.setEnabled(False)
        values = {
            "id": self.uid,
            "name": self.name.text().strip(),
            "alias_list": [
                line.strip()
                for line in self.aliases.toPlainText().splitlines()
                if line.strip()
            ],
            "tag_ids": [
                self.tags.item(i).data(Qt.ItemDataRole.UserRole)
                for i in range(self.tags.count())
                if self.tags.item(i).checkState() == Qt.CheckState.Checked
            ],
        }

        def saved(data):
            self.host.performer_saved(self.instance, data["performerUpdate"])
            self.accept()

        self.host.client.send(
            self.url, self.key, api.UPDATE_PERFORMER, {"input": values}, saved
        )


class PerformerMenu(QMenu):
    def __init__(self, parent, host, chosen=None):
        super().__init__(parent)
        if chosen is not None:
            self.addAction("Quick Tag Performer", lambda: chosen.emit(self.performer))
        self.addAction(
            "Open in Browser", lambda: launch_performer(host, self.performer["id"])
        )
        self.addAction(
            "Copy Name",
            lambda: QApplication.clipboard().setText(self.performer["name"]),
        )
        self.addAction(
            "Copy Search",
            lambda: QApplication.clipboard().setText(scene_search(self.performer)),
        )

        self.addAction("Edit Performer", lambda: host.edit_performer(self.performer))

    def show_for(self, performer, position):
        self.performer = performer
        self.popup(position)


PERFORMER_EXISTS = "Performer already exists"


def set_controls_enabled(page, enabled, *, tagging=False):
    host = page.host
    controls = (
        *host.performer_pages,
        host.recent_dock,
        *(tab for tab in host.quick_tags if not tagging or tab != page),
        page.close_button,
        host.instances,
        host.instances_page,
        host.menuBar(),
        *(view.menu for view in host.performer_pages),
        host.history.edit_performer_menu,
        host.history.quick_tag_menu,
        host.history.open_performer_menu,
    )

    for control in controls:
        control.setEnabled(enabled)


def create_performer(page, name, select):
    host = page.host
    set_controls_enabled(page, False)
    send = partial(host.client.send, host.instances.currentText(), host.key)

    def created(data):
        set_controls_enabled(page, True)
        select(data["performerCreate"])

    def checked(data):
        if data["findPerformers"]["count"]:
            set_controls_enabled(page, True)
            page.status.setText(PERFORMER_EXISTS)
            return
        aliases = [name.replace(" ", "_"), name.replace(" ", "")]
        send(
            api.CREATE_PERFORMER,
            {"input": {"name": name, "alias_list": aliases}},
            created,
        )

    send(api.PERFORMER_NAME, {"name": name}, checked)


def search_field(layout, placeholder, submit, button, new=None):
    row = QHBoxLayout()
    layout.addLayout(row)
    field = QLineEdit()
    field.setPlaceholderText(placeholder)
    field.setClearButtonEnabled(True)
    field.returnPressed.connect(submit)
    row.addWidget(field)
    if new is not None:
        row.addWidget(new)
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
        self.new = QPushButton("New")
        self.new.setEnabled(False)
        self.new.clicked.connect(
            lambda: create_performer(self, self.search.text(), self.show_created)
        )
        button = QPushButton("Search")
        button.clicked.connect(self.refresh)
        self.search = search_field(
            layout, "Search performers", self.refresh, button, self.new
        )
        self.search.textChanged.connect(self.update_new)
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
        self.menu = PerformerMenu(self.grid, host, self.chosen)

    def context_menu(self, pos):
        item = self.grid.itemAt(pos)
        if item:
            self.grid.setCurrentItem(item)
            self.menu.show_for(
                item.data(Qt.ItemDataRole.UserRole),
                self.grid.viewport().mapToGlobal(pos),
            )

    def reset(self):
        self.serial += 1
        self.query = None
        self.auto_load = False
        self.more.hide()
        self.grid.clear()
        self.status.clear()
        self.search.clear()

    def update_new(self):
        if self.status.text() == PERFORMER_EXISTS:
            self.show_count()
        self.new.setEnabled(
            bool(self.search.text().strip()) and self.more.isEnabledTo(self)
        )

    def show_count(self):
        self.status.setText(f"{self.grid.count()} of {self.total} performers")

    def show_created(self, performer):
        self.refresh(select_id=performer["id"])

    def refresh(self, *, select_id=None):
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
        self.load_page(select_id)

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

    def load_page(self, select_id=None):
        serial = self.serial
        self.more.setEnabled(False)
        self.new.setEnabled(False)
        self.status.setText("Searching…")
        url, key = self.host.instances.currentText(), self.host.key

        def receive(data):
            if serial != self.serial:
                return
            result = data["findPerformers"]
            selected = None
            for performer in result["performers"]:
                item = QListWidgetItem(performer_label(performer), self.grid)
                item.setData(Qt.ItemDataRole.UserRole, performer)
                if performer["id"] == select_id:
                    selected = item
                item.setToolTip(item.text())
                if performer["image_path"]:
                    self.host.client.portrait(
                        url,
                        key,
                        performer["image_path"],
                        partial(self.show_image, serial, item),
                    )
            self.page += 1
            self.total = result["count"]
            more = self.grid.count() < self.total
            if select_id is not None and selected is None and more:
                self.load_page(select_id)
                return
            if selected is not None:
                self.grid.setCurrentItem(selected)
                self.grid.scrollToItem(selected)
            self.more.setVisible(more)
            self.more.setEnabled(True)
            self.update_new()
            self.show_count()

        self.host.client.send(
            url, key, api.PERFORMERS, {**self.query, "page": self.page}, receive
        )

    def performer_saved(self, person):
        for index in range(self.grid.count()):
            item = self.grid.item(index)
            if item.data(Qt.ItemDataRole.UserRole)["id"] == person["id"]:
                item.setData(Qt.ItemDataRole.UserRole, person)
                item.setText(performer_label(person))
                item.setToolTip(item.text())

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
    performer_changed = Signal()

    def __init__(self, host, *, recent=False, state=None):
        super().__init__()
        self.recent = recent
        self.tagging = False
        self.host = host
        self.serial = 0
        self.loading = None
        self.queued = False
        self.lookup_serial = 0
        self.performer = None
        self.searches = []
        self.search_edits = {}
        layout = QVBoxLayout(self)
        self.query_panel = QWidget()
        query_layout = QVBoxLayout(self.query_panel)
        query_layout.setContentsMargins(0, 0, 0, 0)
        self.search_button = QPushButton("Search")
        self.search_button.clicked.connect(self.toggle_search)
        if not recent:
            self.setup_picker(layout)
            self.search = search_field(
                query_layout, "Search scenes", self.refresh, self.search_button
            )
            self.search.textChanged.connect(self.clear_results)
        self.filter_key = f"instances/{host.instances.currentData()}/recentPathFilters"
        self.path_filter = PerformerPicker()
        self.path_filter.setPlaceholderText("Filter by path")
        self.path_filter.setClearButtonEnabled(True)
        self.fragments = QStringListModel(self)
        self.suggestions = QCompleter(self.fragments, self)
        self.suggestions.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.suggestions.setFilterMode(Qt.MatchFlag.MatchContains)
        self.path_filter.setCompleter(self.suggestions)
        self.path_filter.clicked.connect(self.suggest_paths)
        self.path_filter.textEdited.connect(self.suggest_paths)
        self.path_filter.textChanged.connect(self.filter_paths)
        # Enter can finish editing before the completer inserts its selection.
        self.path_filter.editingFinished.connect(
            self.remember_path, Qt.ConnectionType.QueuedConnection
        )
        self.suggestions.activated[str].connect(self.path_filter.setText)
        self.suggestions.activated[str].connect(self.remember_path)
        filters = QHBoxLayout()
        query_layout.addLayout(filters)
        filters.addWidget(self.path_filter, 1)
        if recent:
            filters.addWidget(self.search_button)
        timing = QHBoxLayout()
        query_layout.addLayout(timing)
        self.auto_search = QCheckBox("Automatically search every")
        self.minutes = QSpinBox()
        self.minutes.setRange(1, 2_147_483_647 // 60_000)
        tool = "recent" if recent else "scenes"
        self.defaults_key = f"instances/{host.instances.currentData()}/quickTag/{tool}"
        if state is None:
            self.minutes.setValue(
                host.settings.value(f"{self.defaults_key}/minutes", 10, type=int)
            )
            self.auto_search.setChecked(
                host.settings.value(f"{self.defaults_key}/enabled", False, type=bool)
            )
        else:
            self.minutes.setValue(state["minutes"])
            self.auto_search.setChecked(state["enabled"])
        self.minutes.setSuffix(" minutes")
        self.minutes.setAccessibleName("Search interval")
        timing.addWidget(self.auto_search)
        timing.addWidget(self.minutes)
        timing.addStretch()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.background_search)
        self.auto_search.toggled.connect(self.save_schedule)
        self.minutes.valueChanged.connect(self.save_schedule)
        layout.addWidget(self.query_panel)
        self.progress = QProgressBar()
        layout.addWidget(self.progress)
        self.scenes = QTreeWidget()
        self.scenes.setUniformRowHeights(True)
        self.scenes.setRootIsDecorated(False)
        columns = ["Path", "Date Added", "Tags", "Performers"]
        if recent:
            columns.append("Matched Performer")
        self.scenes.setHeaderLabels(columns)
        header = self.scenes.header()
        header.setSectionsMovable(True)
        header.setFirstSectionMovable(True)
        for column, width in enumerate((380, 180, 200, 200)):
            header.resizeSection(column, width)
        if recent:
            self.scenes.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            self.match_menu = QMenu(self.scenes)
            self.scenes.customContextMenuRequested.connect(self.matched_menu)
            header.moveSection(4, 1)
            header.resizeSection(4, 200)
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
        self.add = QPushButton(
            "Add Performers to Scenes" if recent else "Add Performer to Scenes"
        )
        self.add.clicked.connect(self.apply)
        self.scenes.itemSelectionChanged.connect(self.update_selection)
        row.addWidget(self.add)
        self.reset()
        if state is not None:
            self.path_filter.setText(state["path"])
            if not recent:
                self.performer = state["performer"]
                self.picker.setText(state["picker"])
                self.query_panel.setEnabled(self.performer is not None)
                self.search.setText(state["query"])
        if not recent:
            self.search.textChanged.connect(self.schedule)
        self.schedule()

    def session_state(self):
        state = {
            "recent": self.recent,
            "path": self.path_filter.text(),
            "enabled": self.auto_search.isChecked(),
            "minutes": self.minutes.value(),
        }
        if not self.recent:
            state.update(
                performer=(
                    {
                        key: self.performer[key]
                        for key in ("id", "name", "alias_list", "disambiguation")
                    }
                    if self.performer is not None
                    else None
                ),
                picker=self.picker.text(),
                query=self.search.text(),
            )
        return state

    def setup_picker(self, layout):
        self.picker = PerformerPicker()
        self.picker.clicked.connect(self.show_recent)
        self.picker.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.picker.customContextMenuRequested.connect(self.picker_menu)
        self.picker.setPlaceholderText("Search performers")
        self.picker.setClearButtonEnabled(True)
        picker_row = QHBoxLayout()
        layout.addLayout(picker_row)
        picker_row.addWidget(self.picker)
        self.new = QPushButton("New")
        self.new.setEnabled(False)
        self.new.clicked.connect(self.create_performer)
        picker_row.addWidget(self.new)
        self.search_performers = QPushButton("Search in Performers")
        self.search_performers.clicked.connect(self.open_performers)
        picker_row.addWidget(self.search_performers)
        self.names = QStringListModel(self)
        self.completer = QCompleter(self.names, self)
        self.completer.setCompletionMode(
            QCompleter.CompletionMode.UnfilteredPopupCompletion
        )
        self.picker.setCompleter(self.completer)
        self.recent_menu = PerformerMenu(self, self.host)
        self.completer.popup().viewport().installEventFilter(self)
        self.completer.activated[QModelIndex].connect(self.choose)
        self.delay = QTimer(self, singleShot=True, interval=250)
        self.delay.timeout.connect(self.lookup)
        self.picker.textEdited.connect(self.edit_performer)

    def picker_menu(self, point):
        menu = self.picker_context = self.picker.createStandardContextMenu()
        if self.performer:
            menu.addAction(
                "Edit Performer", lambda: self.host.edit_performer(self.performer)
            )
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        menu.popup(self.picker.mapToGlobal(point))

    def matched_menu(self, point):
        item = self.scenes.itemAt(point)
        if item:
            person = next(p for p, _ in self.searches if p["id"] == item.pair[1])
            self.match_menu.clear()
            self.match_menu.addAction(
                "Edit Performer", lambda: self.host.edit_performer(person)
            )
            self.match_menu.popup(self.scenes.viewport().mapToGlobal(point))

    def open_performers(self):
        page = self.host.performers
        page.search.setText(self.picker.text())
        page.query = None
        self.host.performers_action.trigger()

    def eventFilter(self, watched, event):
        if (
            event.type() == QEvent.Type.MouseButtonPress
            and event.button() == Qt.MouseButton.RightButton
        ):
            index = self.completer.popup().indexAt(event.position().toPoint())
            if index.isValid():
                self.recent_menu.show_for(
                    self.matches[index.row()], event.globalPosition().toPoint()
                )
                return True
        return super().eventFilter(watched, event)

    def reset(self):
        if self.recent:
            self.clear_results()
            return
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
        self.performer_changed.emit()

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
        self.clear_performer()
        create_performer(self, self.picker.text(), self.select_performer)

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
        for person in recent:
            if person["id"] == performer["id"]:
                entry = person | entry
                break
        else:
            entry["added_at"] = datetime.now(UTC).isoformat()
        ordered = [entry] + [p for p in recent if p["id"] != performer["id"]]
        limit = self.host.app_settings.recent_limit.value()
        save_recent_performers(self.host.settings, uid, ordered[:limit])
        self.recents_changed.emit()
        self.picker.setText(performer_label(performer))
        self.query_panel.setEnabled(True)
        self.clear_results()
        with QSignalBlocker(self.search):
            self.search.setText(scene_search(performer))
        self.search.setCursorPosition(0)
        self.schedule()
        self.refresh()
        self.performer_changed.emit()

    def performer_saved(self, person):
        uid = person["id"]
        if self.loading is not None:
            self.search_edits[uid] = person
        if not self.recent:
            if self.performer and self.performer["id"] == uid:
                if self.search.text() == scene_search(self.performer):
                    with QSignalBlocker(self.search):
                        self.search.setText(scene_search(person))
                self.performer = person
                self.picker.setText(performer_label(person))
            self.matches = [person if p["id"] == uid else p for p in self.matches]
            self.live_matches = [
                person if p["id"] == uid else p for p in self.live_matches
            ]
            self.names.setStringList([performer_label(p) for p in self.matches])
        self.searches = [(person if p["id"] == uid else p, q) for p, q in self.searches]
        self.update_scene_people(person)

    def update_scene_people(self, person):
        uid = person["id"]
        rows = [
            self.scenes.topLevelItem(i) for i in range(self.scenes.topLevelItemCount())
        ]
        for item in rows:
            if self.recent and item.pair[1] == uid:
                item.setText(4, performer_label(person))
                item.setToolTip(4, item.text(4))
            if any(p["id"] == uid for p in item.performers):
                item.performers = [
                    person if p["id"] == uid else p for p in item.performers
                ]
                names = [performer_label(p) for p in item.performers]
                item.setText(3, list_summary(names))
                item.setToolTip(3, "\n".join(names))

    def save_schedule(self):
        settings = self.host.settings
        settings.setValue(f"{self.defaults_key}/enabled", self.auto_search.isChecked())
        settings.setValue(f"{self.defaults_key}/minutes", self.minutes.value())
        self.schedule()

    def schedule(self):
        ready = self.recent or (
            self.performer is not None and self.search.text().strip()
        )
        if not self.auto_search.isChecked() or not ready:
            self.timer.stop()
            return
        interval = self.minutes.value() * 60_000
        if not self.timer.isActive() or self.timer.interval() != interval:
            self.timer.start(interval)

    def suspend(self):
        self.timer.stop()
        if not self.recent:
            self.delay.stop()
            self.lookup_serial += 1
        self.serial += 1
        self.queued = False

    def background_search(self):
        if (
            self.timer.isActive()
            and self.isEnabled()
            and self.progress.isHidden()
            and self.loading is None
        ):
            self.refresh(background=True)

    def tab_title(self):
        title = "Quick Tag Recent Performers" if self.recent else "Quick Tag Scenes"
        return f"{title} ({self.visible_count})"

    def update_title(self):
        tabs = self.host.tabs
        index = tabs.indexOf(self)
        if index >= 0:
            tabs.setTabText(index, self.tab_title())

    def clear_results(self):
        self.serial += 1
        self.queued = False
        self.search_button.setText("Search")
        self.visible_count = 0
        self.update_title()
        self.progress.hide()
        self.scenes.clear()
        self.scenes.setEnabled(True)
        self.status.clear()
        self.select_all.setEnabled(False)
        self.add.setEnabled(False)

    def suggest_paths(self):
        self.fragments.setStringList(
            self.host.settings.value(self.filter_key, type=list)
        )
        self.suggestions.setCompletionPrefix(self.path_filter.text())
        self.suggestions.complete()

    def remember_path(self):
        text = self.path_filter.text().strip()
        if text:
            settings = self.host.settings
            recent = settings.value(self.filter_key, type=list)
            limit = self.host.app_settings.recent_limit.value()
            entries = [text, *(p for p in recent if p.casefold() != text.casefold())]
            settings.setValue(self.filter_key, entries[:limit])

    def filter_items(self, items):
        needle = self.path_filter.text().casefold()
        with QSignalBlocker(self.scenes):
            for item in items:
                visible = not needle or any(needle in p.casefold() for p in item.paths)
                if not visible:
                    item.setSelected(False)
                item.setHidden(not visible)
                self.visible_count += visible

    def filter_paths(self):
        current = self.scenes.currentItem()
        selected = current and current.isSelected()
        self.visible_count = 0
        self.filter_items(
            self.scenes.topLevelItem(i) for i in range(self.scenes.topLevelItemCount())
        )
        if selected and current.isHidden() and self.host.tabs.currentWidget() == self:
            self.host.details.show_details([])
        self.update_title()
        if self.progress.isHidden():
            self.update_selection()

    def update_selection(self):
        selected = len(self.scenes.selectedItems())
        self.add.setEnabled(selected > 0)
        total = self.visible_count
        self.select_all.setEnabled(bool(total))
        noun = "matches" if self.recent else "scenes"
        self.status.setText(
            f"{selected} of {total} {noun} selected"
            if total
            else ("No matches" if self.recent else "No matching scenes")
        )

    def keep_recent(self, people):
        if self not in self.host.quick_tags:
            return
        self.recent_ids = {p["id"] for p in people}
        tree = self.scenes
        count = tree.topLevelItemCount()
        with QSignalBlocker(tree):
            for i in reversed(range(count)):
                if tree.topLevelItem(i).pair[1] not in self.recent_ids:
                    tree.takeTopLevelItem(i)
        if tree.topLevelItemCount() != count:
            self.filter_paths()

    def toggle_search(self):
        if self.tagging:
            self.stop_after_batch = True
            self.search_button.setEnabled(False)
        elif self.loading == self.serial:
            self.stop_search()
        else:
            self.refresh()

    def stop_search(self):
        self.serial += 1
        self.queued = False
        self.finish_search()

    def finish_search(self):
        self.loading = None
        for person in self.search_edits.values():
            self.update_scene_people(person)
        self.search_button.setText("Search")
        self.update_title()
        self.progress.hide()
        self.scenes.setEnabled(True)
        self.update_selection()

    def refresh(self, *, background=False):
        if self.tagging:
            return
        if not self.recent and (
            self.performer is None or not self.search.text().strip()
        ):
            return
        if self.loading is not None:
            self.queued = self.loading != self.serial
            return
        if self.recent:
            performers = recent_performers(
                self.host.settings, self.host.instances.currentData()
            )
            self.recent_ids = {p["id"] for p in performers}
            self.searches = [(person, scene_search(person)) for person in performers]
            if not self.searches:
                self.clear_results()
                self.update_selection()
                return
        else:
            self.searches = [(self.performer, self.search.text())]
        self.search_edits = {}
        self.seen_pairs = set()
        self.loading = self.serial
        self.search_button.setText("Stop")
        if not background:
            self.scenes.setEnabled(False)
            self.add.setEnabled(False)
            self.select_all.setEnabled(False)
            self.status.setText("Searching…")
            if self.recent:
                self.progress.setRange(0, len(self.searches))
                self.progress.setValue(0)
                self.progress.setFormat("Searching performers %v / %m")
            else:
                self.progress.setRange(0, 0)
                self.progress.setFormat("Searching scenes %v / %m")
            self.progress.show()
        # Keep completed rows interactive while assembling a replacement.
        replacement = [] if background or self.scenes.topLevelItemCount() else None
        self.load_page(self.serial, 1, replacement, 0, 0)

    def replace_results(self, items):
        tree = self.scenes
        selected = {item.pair for item in tree.selectedItems()}
        current = tree.currentItem()
        current_id = current.pair if current else None
        position = tree.verticalScrollBar().value()
        with QSignalBlocker(tree):
            tree.clear()
            tree.addTopLevelItems(items)
            self.visible_count = 0
            self.filter_items(items)
            for item in items:
                uid = item.pair
                if uid in selected and not item.isHidden():
                    if uid == current_id:
                        tree.setCurrentItem(
                            item, 0, QItemSelectionModel.SelectionFlag.NoUpdate
                        )
                    item.setSelected(True)
            tree.verticalScrollBar().setValue(position)
        if (
            selected
            and self.host.tabs.currentWidget() == self
            and not self.host.activity_selection
        ):
            self.host.update_details()

    def load_page(self, serial, page, replacement, index, offset):
        person, query = self.searches[index]

        def receive(data):
            if self.loading != serial:
                return
            if serial != self.serial:
                self.loading = None
                if self.queued:
                    self.queued = False
                    self.refresh()
                return
            result = data["findScenes"]
            items = []
            for scene in result["scenes"]:
                pair = scene["id"], person["id"]
                if pair in self.seen_pairs or (
                    self.recent and person["id"] not in self.recent_ids
                ):
                    continue
                self.seen_pairs.add(pair)
                paths = [file["path"] for file in scene["files"]]
                added = QDateTime.fromString(scene["created_at"], Qt.DateFormat.ISODate)
                tags = [tag["name"] for tag in scene["tags"]]
                performers = [performer_label(p) for p in scene["performers"]]
                item = QTreeWidgetItem()
                item.pair = pair
                if self.recent:
                    item.setText(4, performer_label(person))
                    item.setToolTip(4, item.text(4))
                item.paths, item.tags, item.performers = (
                    paths,
                    tags,
                    scene["performers"],
                )
                item.setData(1, Qt.ItemDataRole.DisplayRole, added.toLocalTime())
                for column, values in ((0, paths), (2, tags), (3, performers)):
                    item.setText(column, list_summary(values))
                    item.setToolTip(column, "\n".join(values))
                item.setData(0, Qt.ItemDataRole.UserRole, scene["id"])
                items.append(item)
            if replacement is None:
                self.scenes.addTopLevelItems(items)
                self.filter_items(items)
            else:
                replacement.extend(items)
            loaded = offset + len(result["scenes"])
            if not self.recent and not self.progress.isHidden():
                self.progress.setMaximum(result["count"])
                self.progress.setValue(loaded)
            if loaded < result["count"]:
                self.load_page(serial, page + 1, replacement, index, loaded)
                return
            if self.recent and not self.progress.isHidden():
                self.progress.setValue(index + 1)
            if index + 1 < len(self.searches):
                self.load_page(serial, 1, replacement, index + 1, 0)
                return
            self.seen_pairs.clear()
            if replacement is not None:
                if self.recent:
                    replacement[:] = [
                        item for item in replacement if item.pair[1] in self.recent_ids
                    ]
                self.replace_results(replacement)
            self.finish_search()

        self.host.client.send(
            self.host.instances.currentText(),
            self.host.key,
            api.UNTAGGED_SCENES,
            {"q": query, "performer": person["id"], "page": page},
            receive,
        )

    def remove_tagged(self, tagged):
        tree = self.scenes
        position = tree.verticalScrollBar().value()
        with QSignalBlocker(tree):
            sorting = tree.isSortingEnabled()
            tree.setSortingEnabled(False)
            for index in reversed(range(tree.topLevelItemCount())):
                item = tree.topLevelItem(index)
                scene, performer = item.pair
                if scene not in tagged:
                    continue
                if performer in tagged[scene]:
                    tree.takeTopLevelItem(index)
                else:
                    item.performers = [*item.performers, *tagged[scene].values()]
                    names = [performer_label(person) for person in item.performers]
                    item.setText(3, list_summary(names))
                    item.setToolTip(3, "\n".join(names))
            tree.setSortingEnabled(sorting)
            self.filter_paths()
            tree.verticalScrollBar().setValue(position)
        if self.host.tabs.currentWidget() == self:
            self.host.update_details()

    def apply(self):
        if self.loading is not None:
            self.stop_search()
        people = {person["id"]: person for person, _ in self.searches}
        tagged = {}
        groups = {}
        for item in self.scenes.selectedItems():
            if not item.isHidden():
                scene, performer = item.pair
                groups.setdefault(performer, []).append(scene)
        total = sum(map(len, groups.values()))
        progress = self.progress
        progress.setRange(0, total)
        progress.setFormat(
            "Adding performers %v / %m" if self.recent else "Adding performer %v / %m"
        )
        progress.setValue(0)
        progress.show()
        self.tagging = True
        self.stop_after_batch = False
        self.search_button.setText("Stop")
        set_controls_enabled(self, False, tagging=True)
        controls = [
            self.scenes,
            self.select_all,
            self.add,
            self.path_filter,
            self.auto_search,
            self.minutes,
        ]
        if not self.recent:
            controls.extend(
                [self.search, self.picker, self.new, self.search_performers]
            )
        locked = [control for control in controls if control.isEnabled()]
        for control in locked:
            control.setEnabled(False)
        batches = (
            (performer, batch)
            for performer, ids in groups.items()
            for batch in batched(ids, 100)
        )

        def send_batch():
            performer, batch = next(batches)

            def complete(data):
                for scene in data["bulkSceneUpdate"]:
                    tagged.setdefault(scene["id"], {})[performer] = people[performer]
                progress.setValue(progress.value() + len(batch))
                if not self.stop_after_batch and progress.value() < total:
                    send_batch()
                    return
                self.tagging = False
                self.search_button.setText("Search")
                self.search_button.setEnabled(True)
                for control in locked:
                    control.setEnabled(True)
                progress.hide()
                self.remove_tagged(tagged)
                set_controls_enabled(self, True, tagging=True)

            self.host.client.send(
                self.host.instances.currentText(),
                self.host.key,
                api.ADD_PERFORMER,
                {"ids": batch, "performer": performer},
                complete,
            )

        send_batch()
