"""Original scalable artwork for the Milo desktop."""

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QPainter, QPainterPath, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QFrame


def mark_pixmap():
    pix = QPixmap(128, 128)
    pix.fill(Qt.transparent)
    painter = QPainter(pix)
    QSvgRenderer(b"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">
    <circle fill="#ff8659" cx="32" cy="15" r="11"/>
    <path fill="#48b89d" d="M1 54L18 12L32 32L46 12L63 54H50L43 35L32 51L20 35L13 54Z"/>
    <path fill="#ffbf81" d="M18 12L32 32L46 12L43 27L32 43L21 27Z"/>
    </svg>""").render(painter)
    painter.end()
    return pix


def panorama(light):
    sky, haze, far, lake, birds = (
        ("#ffeacd", "#ffca99", "#db9771", "#93cfc0", "#234944")
        if light
        else ("#204247", "#b07062", "#824e49", "#418d89", "#ffdbac")
    )
    trees = []
    for x, y, h in [
        (640, 152, 24),
        (665, 145, 32),
        (679, 143, 20),
        (737, 136, 43),
        (753, 131, 30),
        (775, 126, 65),
        (795, 121, 50),
        (410, 195, 29),
        (422, 201, 43),
        (439, 205, 19),
        (380, 188, 20),
    ]:
        trees.append(
            f'<path transform="translate({x} {y}) scale({h / 40})" d="M0 -40L-6 -23H-3L-9 -12H-5L-12 0H12L5 -12H9L3 -23H6Z"/>'
        )
    return QSvgRenderer(
        f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 800 210" preserveAspectRatio="none">
    <defs><linearGradient id="sky" x1="0%" y1="0%" x2="78%" y2="40%">
    <stop offset="0.53" stop-color="{sky}"/><stop offset="1" stop-color="{haze}"/></linearGradient></defs>
    <rect width="800" height="210" fill="url(#sky)"/>
    <circle cx="618" cy="86" r="62" fill="#ff905f"/>
    <path fill="#ffcd91" d="M571 46h94l-2 -3h-90zM540 67h64l-13 -3h-42zM635 76h93l-22 -4h-60z"/>
    <path fill="none" stroke="{birds}" stroke-width="2" d="M479 54q7 0 10 5q3 -6 10 -7M510 41q5 0 7 4q3 -5 7 -5M460 75q5 0 7 4q3 -5 7 -5"/>
    <path fill="{far}" d="M300 160L436 102L450 105L521 71L572 108L600 99L628 111L692 76L717 85L800 33V172H300Z"/>
    <path fill="#427674" d="M225 178L390 121L412 126L463 106L515 127L549 122L600 148L709 98L800 75V180Z"/>
    <path fill="{lake}" d="M310 146H800V210H310Z"/>
    <path fill="#ffcd91" d="M560 146h90l-14 3h-68zM583 153h39l-6 2h-40zM551 160h59l-22 2h-31zM570 169h21l-4 2h-22zM513 181h54l-18 2h-44z"/>
    <path fill="#215756" d="M0 153L100 163L251 136L346 149L415 129L548 154L399 159L504 174L0 195Z"/>
    <g fill="#103638">
    <path d="M800 98L750 123L709 128L627 154L605 161L712 169L614 180L656 184L550 210H800Z"/>
    <path d="M0 172L130 193L232 173L313 184L384 177L513 210H0Z"/>
    {"".join(trees)}
    <path d="M691 135l6 -36h22l5 32h-5l-5 -26h-13l-5 30zM689 101h38v4h-38zM694 99V85h27v14zM686 85l21 -11l22 11z"/>
    <path stroke="#103638" stroke-width="3" d="M698 105l22 25M717 105l-21 26M707 78V62"/>
    </g>
    <path fill="#ffdb8a" d="M697 88h7v8h-7zM706 88h6v8h-6zM714 88h4v8h-4z"/>
    <path fill="#ff8054" d="M707 62l14 4l-14 4z"/>
    </svg>""".encode()
    )


class Landscape(QFrame):
    def __init__(self):
        super().__init__()
        self.setMinimumHeight(128)
        self.setMaximumHeight(232)
        self.scenes = [panorama(False), panorama(True)]
        self.light = False

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        bounds = QRectF(self.rect())
        clip = QPainterPath()
        clip.addRoundedRect(bounds, 16, 16)
        painter.setClipPath(clip)
        self.scenes[self.light].render(painter, bounds)
        painter.end()
