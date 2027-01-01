"""Records docs/hot-reload.webp: a person types in a QML file, and the real preview shows each save.

Needs the `qt5` extra, and ffmpeg.
"""
import os
import subprocess
from pathlib import Path
from shutil import copyfile, rmtree
from time import monotonic

# The window of the app is 800 × 450, and the recording shows it with 1280 × 720 pixels.
os.environ["QT_SCALE_FACTOR"] = "1.6"

from PyQt5.QtCore import QEventLoop, QRect, QRectF, Qt, QTimer
from PyQt5.QtGui import QColor, QFont, QFontMetricsF, QImage, QPainter

from qml_preview.check import open_hidden

ROOT = Path(__file__).resolve().parents[1]
RATE = 25
SCALE = 2
WIDTH, HEIGHT = 800, 640
APP = QRect(80, 24, 640, 360)
EDITOR = QRect(80, 408, 640, 208)
# The lines that the editor shows.
FIRST, LAST = 14, 22

CODE = """import QtQuick 2.15
import QtQuick.Window 2.15

Window {
    id: page

    property int seconds: 0

    visible: true; width: 800; height: 450; color: "#101418"

    Timer { running: true; repeat: true; onTriggered: page.seconds++ }

    // The card with the time.
    Rectangle {
        anchors.centerIn: parent
        width: 340; height: 160
        radius: 4
        color: "#26323d"

        Label { text: "0:" + ("0" + page.seconds).slice(-2) }
    }
}
"""
LABEL = """import QtQuick 2.15

Text {
    anchors.centerIn: parent
    color: "white"
    font { family: "Segoe UI"; pixelSize: 72 }
}
"""
CONFIG = '{ "name": "Timer", "icon": "icon.png", "entry": "main.qml", "folders": ["app"] }'

# Each step waits, then replaces a text in its line, and saves.
STEPS = [
    (2.4, "radius: 4", "4", "80"),
    (1.6, 'color: "#26323d"', "#26323d", "#e4572e"),
    (1.6, "width: 340", "340", "460"),
    (1.8, '.slice(-2) }', ".slice(-2) }", ".slice(-2)"),
    (2.6, ".slice(-2)", ".slice(-2)", ".slice(-2) }"),
]
END = 2.2


def draw_editor(paint, code, at, is_saved):
    paint.setPen(Qt.NoPen)
    paint.setBrush(QColor("#1b2027"))
    paint.drawRoundedRect(QRectF(EDITOR), 10, 10)
    font = QFont("Consolas")
    font.setPixelSize(14)
    font.setHintingPreference(QFont.PreferNoHinting)
    paint.setFont(font)
    letter = QFontMetricsF(font).horizontalAdvance("0")
    top, height = EDITOR.top() + 12, 20
    before = code[:at]
    line_of_cursor = before.count("\n")
    column = at - before.rfind("\n") - 1
    for row, line in enumerate(code.split("\n")[FIRST - 1 : LAST]):
        number = FIRST + row
        y = top + row * height
        is_open = number == line_of_cursor + 1
        if is_open:
            paint.fillRect(EDITOR.left(), y, EDITOR.width(), height, QColor("#27303a"))
        paint.setPen(QColor("#5b6875"))
        paint.drawText(QRect(EDITOR.left(), y, 38, height), Qt.AlignRight | Qt.AlignVCenter, str(number))
        paint.setPen(QColor("#d7dee6"))
        paint.drawText(QRect(EDITOR.left() + 54, y, EDITOR.width(), height), Qt.AlignLeft | Qt.AlignVCenter, line)
        if is_open:
            paint.fillRect(QRectF(EDITOR.left() + 54 + column * letter, y + 2, 1.5, height - 4), QColor("#ffffff"))
    paint.setPen(QColor("#8fd694" if is_saved else "#8b98a5"))
    paint.drawText(EDITOR.adjusted(0, 0, -16, -8), Qt.AlignRight | Qt.AlignBottom, "main.qml  saved" if is_saved else "main.qml  \u25cf")


class Recorder:
    def __init__(self, check, file, encoder):
        self.check, self.file, self.encoder = check, file, encoder
        self.code, self.at, self.is_saved = CODE, CODE.index("radius: 4") + 9, True
        self.next = monotonic()

    def take(self):
        image = QImage(WIDTH * SCALE, HEIGHT * SCALE, QImage.Format_RGB32)
        image.fill(QColor("#cdd5de"))
        paint = QPainter(image)
        paint.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        paint.scale(SCALE, SCALE)
        paint.drawImage(APP, self.check.window.grabWindow())
        draw_editor(paint, self.code, self.at, self.is_saved)
        paint.end()
        bits = image.constBits()
        bits.setsize(image.sizeInBytes())
        self.encoder.stdin.write(bits)

    def play(self, seconds):
        for _ in range(round(seconds * RATE)):
            self.next += 1 / RATE
            loop = QEventLoop()
            QTimer.singleShot(max(0, round((self.next - monotonic()) * 1000)), loop.quit)
            loop.exec()
            self.take()

    def edit(self, line, old, new):
        start = self.code.index(line) + line.index(old)
        kept = 0
        while kept < min(len(old), len(new)) and old[kept] == new[kept]:
            kept += 1
        self.at = start + len(old)
        self.play(0.3)
        for count in range(len(old) - 1, kept - 1, -1):
            self.write(start, count + 1, old[:count])
        for count in range(kept + 1, len(new) + 1):
            self.write(start, count - 1, new[:count])
        self.play(0.2)
        self.file.write_text(self.code, encoding="utf-8")
        self.is_saved = True

    def write(self, start, length, text):
        self.code = self.code[:start] + text + self.code[start + length :]
        self.at, self.is_saved = start + len(text), False
        self.play(0.08)


# The error card shows this path.
root = Path(os.environ["PUBLIC"]) / "timer"
# An error if it is there already, because the end deletes it.
root.mkdir()
try:
    (root / "app").mkdir()
    file = root / "app/main.qml"
    file.write_text(CODE, encoding="utf-8")
    (root / "app/Label.qml").write_text(LABEL, encoding="utf-8")
    (root / "preview.json").write_text(CONFIG)
    copyfile(ROOT / "example/app/icon.png", root / "icon.png")
    with open_hidden(root) as check:
        encoder = subprocess.Popen(
            ["ffmpeg", "-loglevel", "error", "-y", "-f", "rawvideo", "-pixel_format", "bgra", "-video_size", f"{WIDTH * SCALE}x{HEIGHT * SCALE}",
             "-framerate", str(RATE), "-i", "-", "-c:v", "libwebp_anim", "-quality", "80", "-compression_level", "4", "-loop", "0", str(ROOT / "docs/hot-reload.webp")],
            stdin=subprocess.PIPE)
        check.wait_until(lambda: check.evaluate("seconds") == 1, "The timer does not run")
        recorder = Recorder(check, file, encoder)
        for pause, line, old, new in STEPS:
            recorder.play(pause)
            recorder.edit(line, old, new)
        recorder.play(END)
        encoder.stdin.close()
        assert encoder.wait() == 0, "ffmpeg failed"
        # The recording must show what the text around it says.
        assert check.updates == ["opened", *["hot update"] * 3], check.updates
        assert check.evaluate("seconds") > 10 and not check.problem
finally:
    rmtree(root)
