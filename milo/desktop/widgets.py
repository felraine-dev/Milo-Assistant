"""Widgets for chat, local files and action review."""

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QColor, QFont, QTextCharFormat, QTextCursor, QTextDocument
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QHBoxLayout,
    QListWidget,
    QPlainTextEdit,
    QSizePolicy,
    QTextBrowser,
    QVBoxLayout,
)

from .style import button, label


def panel(kind="", *, row=False, padding=0, gap=8):
    frame = QFrame()
    frame.setObjectName(kind)
    layout = (QHBoxLayout if row else QVBoxLayout)(frame)
    layout.setContentsMargins(padding, padding, padding, padding)
    layout.setSpacing(gap)
    return frame, layout


class Composer(QPlainTextEdit):
    submit = Signal()

    def keyPressEvent(self, event):
        if (
            event.key() in (Qt.Key_Return, Qt.Key_Enter)
            and not event.modifiers() & Qt.ShiftModifier
        ):
            self.submit.emit()
        else:
            super().keyPressEvent(event)


class Documents(QListWidget):
    dropped = Signal(str)

    def __init__(self):
        super().__init__()
        self.setAcceptDrops(True)
        self.setDragDropMode(QListWidget.DropOnly)
        self.setWordWrap(True)

    def dragEnterEvent(self, event):
        urls = event.mimeData().urls()
        if len(urls) == 1 and urls[0].isLocalFile():
            event.acceptProposedAction()

    def dragMoveEvent(self, event):
        self.dragEnterEvent(event)

    def dropEvent(self, event):
        urls = event.mimeData().urls()
        if len(urls) == 1 and urls[0].isLocalFile():
            event.setDropAction(Qt.CopyAction)
            event.accept()
            self.dropped.emit(urls[0].toLocalFile())


class Message(QTextBrowser):
    """Render untrusted Markdown without fetching images or opening links."""

    def __init__(self, text, markdown=True):
        super().__init__()
        self.setOpenLinks(False)
        self.setOpenExternalLinks(False)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.document().setDocumentMargin(0)
        if markdown:
            features = (
                QTextDocument.MarkdownDialectGitHub | QTextDocument.MarkdownNoHTML
            )
            self.document().setMarkdown(text, features)
        else:
            self.setPlainText(text)
        self.document().documentLayout().documentSizeChanged.connect(self.fit)
        self.fit(self.document().size())

    def loadResource(self, kind, url: QUrl):
        return None

    def fit(self, size):
        self.setFixedHeight(max(26, int(size.height()) + 8))


def message(author, text):
    frame, col = panel("box" if author == "You" else "", padding=15)
    header, row = panel(row=True)
    row.addWidget(label(author, "accent" if author == "Milo" else "bold"))
    row.addStretch()
    row.addWidget(
        button(
            "",
            lambda: QApplication.clipboard().setText(text),
            "copy",
            tip="Copy message",
        )
    )
    col.addWidget(header)
    col.addWidget(Message(text, author == "Milo"))
    return frame


class Review(QDialog):
    """One modal per decision. Closing or pressing Escape always declines."""

    def __init__(self, preview, parent):
        super().__init__(parent)
        self.setWindowTitle("Milo · Review request")
        self.resize(690, 470)
        col = QVBoxLayout(self)
        col.setContentsMargins(24, 22, 24, 22)
        col.setSpacing(14)
        title = "Review action"
        if preview.startswith("Send"):
            title = "Review data sharing"
        elif preview.startswith("Start this tool sequence"):
            title = "Review plan"
        col.addWidget(label(title, "title"))
        view = QPlainTextEdit()
        view.setObjectName("preview")
        view.setFont(QFont("Consolas", 10))
        view.setReadOnly(True)
        view.setPlainText(preview)
        cursor = QTextCursor(view.document())
        for line in preview.split("\n"):
            if line.startswith(("+", "-", "@@")):
                fmt = QTextCharFormat()
                fmt.setBackground(
                    QColor(64, 180, 117, 60)
                    if line.startswith("+")
                    else QColor(224, 91, 84, 60)
                    if line.startswith("-")
                    else QColor(111, 152, 212, 65)
                )
                cursor.select(QTextCursor.BlockUnderCursor)
                cursor.mergeCharFormat(fmt)
            cursor.movePosition(QTextCursor.NextBlock)
        col.addWidget(view)
        actions, row = panel(row=True)
        row.addStretch()
        reject = button("Reject", self.reject, kind="outline")
        accept = button("Approve", self.accept, kind="primary")
        accept.setAutoDefault(False)
        reject.setDefault(True)
        row.addWidget(reject)
        row.addWidget(accept)
        col.addWidget(actions)
