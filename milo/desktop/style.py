"""Milo's vector UI glyphs and theme."""

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QLabel, QPushButton

PATHS = {
    "plus": "M12 5v14M5 12h14",
    "chat": "M22 12a10 10 0 1 0-20 0a10 10 0 1 0 20 0M16 7l-2 7-7 3 3-7Z",
    "memory": "M6 3H20V21H6Q3 21 3 18V6Q3 3 6 3M3 18Q3 15 6 15H20M10 3V11L13 9L16 11V3",
    "books": "M4 4h4v16H4zM9 4h4v16H9zM15 5l4-1 3 15-4 1zM4 8h4M9 16h4",
    "chart": "M2 19L9 6L13 13L17 4L22 19ZM9 19L13 13",
    "settings": "M3 6h10m4 0h4M3 12h4m4 0h10M3 18h10m4 0h4M13 6a2 2 0 1 0 4 0a2 2 0 1 0-4 0M7 12a2 2 0 1 0 4 0a2 2 0 1 0-4 0M13 18a2 2 0 1 0 4 0a2 2 0 1 0-4 0",
    "folder": "M3 6q0-2 2-2h5l2 3h7q2 0 2 2v9q0 2-2 2H5q-2 0-2-2zM3 10h18",
    "pulse": "M2 12h5l3-9 4 18 3-9h5",
    "git": "M6 3v12M6 21a3 3 0 1 0 0-6a3 3 0 1 0 0 6M18 9a3 3 0 1 0 0-6a3 3 0 1 0 0 6M18 9q0 7-9 8",
    "arrow": "M12 20V4M5 11l7-7 7 7",
    "next": "M6 12h13M13 6l6 6-6 6",
    "plan": "M3 6l2 2 4-5M12 6h9M3 16l2 2 4-5M12 16h9",
    "copy": "M9 9h11v12H9zM15 6V3H4v12h2",
    "trash": "M3 6h18M9 6V3h6v3M6 6l1 15h10l1-15M10 10v7M14 10v7",
    "save": "M6 4h12v17l-6-4-6 4z",
    "clock": "M21 12a9 9 0 1 0-18 0a9 9 0 1 0 18 0M12 7v5l3 2",
    "stop": "M6 6h12v12H6z",
    "upload": "M4 15v5h16v-5M12 16V3M6 9l6-6 6 6",
    "code": "M7 7l-5 5 5 5M17 7l5 5-5 5M14 4l-4 16",
}


def icon(name, color):
    p = QPixmap(48, 48)
    p.fill(Qt.transparent)
    svg = f'<svg viewBox="0 0 24 24" xmlns="http://www.w3.org/2000/svg"><path fill="none" stroke="{color}" stroke-width="1.8" stroke-linejoin="round" stroke-linecap="round" d="{PATHS[name]}"/></svg>'
    painter = QPainter(p)
    QSvgRenderer(svg.encode()).render(painter)
    painter.end()
    return QIcon(p)


def label(text="", kind=""):
    w = QLabel()
    w.setTextFormat(Qt.PlainText)
    w.setObjectName(kind)
    w.setText(text)
    return w


def button(text, slot, glyph="", kind="", tip=""):
    w = QPushButton(text)
    w.setCursor(Qt.PointingHandCursor)
    w.setObjectName(kind)
    if glyph:
        w.setProperty("glyph", glyph)
        w.setIconSize(QSize(18, 18))
        # Message controls can be created long after the theme was applied.
        w.setIcon(icon(glyph, "#92939c"))
    if tip:
        w.setToolTip(tip)
        w.setAccessibleName(tip)
    w.clicked.connect(lambda checked=False: slot())
    return w


def theme(window, light):
    bg, side, panel, hover, edge, ink, dim, accent, selected = (
        (
            "#faf6eb",
            "#efeadd",
            "#ffffff",
            "#e9e3d5",
            "#d8d2bf",
            "#163634",
            "#536965",
            "#a44122",
            "#f9d8c4",
        )
        if light
        else (
            "#102022",
            "#0b191b",
            "#182e30",
            "#233f40",
            "#304a49",
            "#fff4e0",
            "#a5bebb",
            "#ff9874",
            "#41302b",
        )
    )
    window.setStyleSheet(f"""
    QWidget {{color:{ink}; font:14px 'Segoe UI';background:transparent;}}
    QMainWindow, QDialog, QMessageBox, QInputDialog {{background:{bg};}}
    QToolTip, QMenu {{background:{panel};color:{ink};border:1px solid {edge};padding:6px;}}
    QMenu::item {{padding:9px 16px;border-radius:6px;}}
    QMenu::item:selected {{background:{selected};color:{accent};}}
    QFrame#side {{background:{side};border-right:1px solid {edge};}}
    QFrame#box,QFrame#composer,QFrame#tile {{background:{panel};border:1px solid {edge};border-radius:15px;}}
    QFrame#composer {{border-radius:13px;border-top:2px solid {accent};}}
    QFrame#bar {{border-bottom:1px solid {edge};}}
    QCheckBox {{spacing:9px;}}
    QCheckBox::indicator {{width:14px;height:14px;border-radius:4px;border:2px solid {dim};background:{panel};}}
    QCheckBox::indicator:checked {{background:{accent};border-color:{accent};}}
    QLabel#brand {{font:bold 28px Georgia;}}
    QLabel#hero {{font:bold 30px Georgia;}}
    QLabel#title {{font:bold 26px Georgia;}}
    QLabel#bold {{font-weight:600;font-size:15px;}}
    QLabel#dim {{color:{dim};font-size:13px;}}
    QLabel#eyebrow {{font-size:11px;color:{dim};font-weight:600;letter-spacing:1.4px;}}
    QLabel#accent {{color:{accent};font-weight:600;}}
    QPushButton {{border:1px solid transparent;border-radius:9px;padding:8px 12px;font-weight:500;}}
    QPushButton#nav,QPushButton#recent {{text-align:left;padding:10px 12px;}}
    QPushButton#mode {{font-weight:600;font-size:15px;padding:5px 8px;}}
    QPushButton#recent {{color:{dim};font-size:13px;}}
    QPushButton#outline,QLineEdit,QListWidget,QPlainTextEdit#preview {{background:{panel};border:1px solid {edge};border-radius:10px;padding:9px;}}
    QPushButton#card {{border:none;border-bottom:1px solid {edge};border-radius:0;}}
    QPushButton#card:hover {{background:{hover};border-color:{accent};}}
    QListWidget#saved {{background:transparent;border:none;padding:0;color:{dim};font-size:13px;}}
    QListWidget#saved::item:disabled {{color:{dim};}}
    QPushButton:hover,QListWidget::item:hover {{background:{hover};}}
    QPushButton:checked,QListWidget::item:selected {{color:{accent};background:{selected};}}
    QPushButton#primary {{background:#ff946b;color:#231e17;font-weight:650;}}
    QPushButton#primary:hover {{background:#ffb189;}}
    QPushButton#danger {{color:#e96864;}}
    QPushButton:disabled {{color:{dim};}}
    QPushButton:focus {{border:1px solid {accent};}}
    QListWidget::item {{padding:10px;border-radius:7px;}}
    QScrollArea,QTextBrowser,QPlainTextEdit {{border:none;}}
    QScrollBar:vertical {{background:transparent;width:8px;}}
    QScrollBar::handle:vertical {{background:{edge};min-height:24px;border-radius:4px;}}
    QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {{height:0;}}
    QProgressBar {{height:3px;background:{edge};border:none;}}
    QProgressBar::chunk {{background:{accent};}}
    """)
    for w in window.findChildren(QPushButton):
        if name := w.property("glyph"):
            color = (
                "#231e17"
                if w.objectName() == "primary"
                else (accent if w.isChecked() else dim)
            )
            w.setIcon(icon(name, color))
