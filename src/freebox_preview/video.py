"""Make QtMultimedia work on Windows, also with the HLS streams that Windows cannot open."""
import subprocess
from filecmp import cmp
from hashlib import sha256
from pathlib import Path
from shutil import copyfile, which
from tempfile import TemporaryDirectory

import PyQt5
from PyQt5.QtCore import QObject, QUrl, pyqtSlot

from .build import NO_CONSOLE
from .config import ConfigError

QT = Path(PyQt5.__file__).parent / "Qt5"
LIBRARY = QT / "bin/Qt5MultimediaQuick.dll"
LIBRARY_HASH = "11cee6a10d7820cb58ab4200e0c921a77b77d1dc1780437ba6469c824ee2b823"
WRAPPERS = Path(__file__).parent / "windows_video"


def is_right(library):
    return library.exists() and sha256(library.read_bytes()).hexdigest() == LIBRARY_HASH


def add_library():
    """The QtMultimedia plugin of PyQt5 needs a library of Qt 5.15.2 that the wheel does not contain. PySide2 has it."""
    if is_right(LIBRARY):
        return
    uv = which("uv")
    if not uv:
        raise ConfigError("`video` needs uv once, to get a library of Qt. See https://docs.astral.sh/uv/")
    print("Getting the video library of Qt. This is a download of about 140 MB, one time only.")
    with TemporaryDirectory() as folder:
        done = subprocess.run([uv, "pip", "install", "--no-deps", "--python-version", "3.10", "--target", folder, "PySide2==5.15.2.1"],
                              capture_output=True, encoding="utf-8", errors="replace", creationflags=NO_CONSOLE)
        library = Path(folder) / "PySide2" / LIBRARY.name
        if done.returncode or not is_right(library):
            raise ConfigError(f"Could not get the video library of Qt.\n{done.stderr.strip()}")
        copyfile(library, LIBRARY)


def add_module(folder):
    """Give the real QtMultimedia a second name, because the stand-in takes the first one."""
    module, plugin = folder / "ComputerMultimedia", QT / "qml/QtMultimedia/declarative_multimedia.dll"
    module.mkdir(parents=True, exist_ok=True)
    (module / "qmldir").write_text("module ComputerMultimedia\nplugin declarative_multimedia\n")
    copy = module / plugin.name
    if not (copy.exists() and cmp(plugin, copy, shallow=False)):
        copyfile(plugin, copy)


class Video(QObject):
    """Open the videos of an app. `import_folders` hold the QML modules for it."""

    def __init__(self, folder, parent):
        super().__init__(parent)
        try:
            from .stream import Relay
        except ImportError:
            raise ConfigError("`video` needs the `video` extra: install freebox-preview[video]") from None
        add_library()
        add_module(folder)
        self.relay, self.import_folders = Relay(), (folder, WRAPPERS)

    @pyqtSlot(QObject, QUrl)
    def open(self, player, url):
        if url.scheme() in ("http", "https") and url.path().lower().endswith(".m3u8"):
            url = QUrl(self.relay.wrap(url.toString(QUrl.FullyEncoded)))
        # The `source` of the QML file hides the one of the real type.
        real = player.metaObject()
        while real.className() != "QDeclarativeAudio":
            real = real.superClass()
        real.property(real.indexOfProperty("source")).write(player, url)

    @pyqtSlot(QUrl)
    def tellPlaying(self, url):
        self.relay.tell_playing(url.toString(QUrl.FullyEncoded))
