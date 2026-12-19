from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHeaderView,
    QTreeWidget,
    QTreeWidgetItem,
)


def list_rows(label, plural, values):
    if len(values) == 1:
        return [(label, values[0])]
    return [
        (plural, str(len(values))),
        *((f"{label} {i}", value) for i, value in enumerate(values, 1)),
    ]


def list_summary(values):
    if len(values) > 1:
        return f"{values[0]} (+{len(values) - 1})"
    return values[0] if values else ""


class PropertyList(QTreeWidget):
    def __init__(self, heading="Property"):
        super().__init__()
        self.group = None
        self.setHeaderLabels([heading, "Value"])
        self.setRootIsDecorated(False)
        self.setAlternatingRowColors(True)
        self.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit_labels()

    def fit_labels(self):
        self.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        width = max(self.header().sectionSizeHint(0), self.sizeHintForColumn(0))
        self.setColumnWidth(0, min(width, self.viewport().width() * 2 // 5))

    def set_rows(self, rows, group=None):
        expanded = False
        if self.group is not None and self.group != group:
            index, key, _ = self.group
            parent = self.topLevelItem(index)
            expanded = parent.isExpanded() and group is not None and key == group[1]
            parent.setExpanded(False)
            parent.takeChildren()
        self.setRootIsDecorated(group is not None)
        while self.topLevelItemCount() > len(rows):
            self.takeTopLevelItem(len(rows))
        for index, pair in enumerate(rows):
            row = self.topLevelItem(index)
            if row is None:
                row = QTreeWidgetItem(self)
            for column, text in enumerate(pair):
                row.setText(column, text)
                row.setToolTip(column, text)
        if group is not None and self.group != group:
            index, _, values = group
            parent = self.topLevelItem(index)
            for index, value in enumerate(values, 1):
                child = QTreeWidgetItem(parent, [str(index), value])
                child.setToolTip(1, value)
            parent.setExpanded(expanded)
        self.group = group
        self.fit_labels()
