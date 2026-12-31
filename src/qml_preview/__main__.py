import os
import sys
from argparse import ArgumentParser
from importlib.metadata import version

from .config import ConfigError, read_config
from .qt import choose

# Python draws the frames of Qt on the same thread, thus the picture of a page is there when a new version asks for it.
os.environ.setdefault("QSG_RENDER_LOOP", "basic")
os.environ.setdefault("QT_MULTIMEDIA_PREFERRED_PLUGINS", "windowsmediafoundation")


def open_preview(config):
    from .window import create_app, find_data_folder, make_preview
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("qml-preview." + config.name.replace(" ", "-"))
    app = create_app(config)
    preview = make_preview(config, find_data_folder())
    preview.start()
    code = app.exec()
    preview.close()
    return code


def install_shortcuts(config, folder):
    from .install import install
    for link in install(config, folder):
        print(link)
    return 0


def show_error(error):
    # A shortcut opens the preview without a console.
    if sys.stderr is None:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, str(error), "QML preview", 16)
    else:
        print(error, file=sys.stderr)


USAGE = """qml-preview <app>
       qml-preview install <app> [--to <folder>]
       qml-preview --version"""


def main():
    words = sys.argv[1:]
    is_install = words[:1] == ["install"]
    parser = ArgumentParser(
        prog="qml-preview install" if is_install else "qml-preview",
        usage=None if is_install else USAGE,
        description="Make shortcuts for the preview of an app." if is_install else
        "Open the live preview of a QML app. `install` makes shortcuts for it.")
    parser.add_argument("app", metavar="<app>", help="a preview.json, or the folder that contains it")
    if is_install:
        parser.add_argument("--to", metavar="<folder>", help="write the shortcut there, not on the desktop and in the Start menu")
    else:
        parser.add_argument("--version", action="version", version=version("qml-preview"))
    asked = parser.parse_args(words[1:] if is_install else words)
    try:
        config = read_config(asked.app)
        choose(config.qt)
        return install_shortcuts(config, asked.to) if is_install else open_preview(config)
    except ConfigError as error:
        show_error(error)
        return 2


if __name__ == "__main__":
    sys.exit(main())
