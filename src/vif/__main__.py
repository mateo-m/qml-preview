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
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("vif." + config.name.replace(" ", "-"))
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
        ctypes.windll.user32.MessageBoxW(None, str(error), "vif", 16)
    else:
        print(error, file=sys.stderr)


USAGE = """vif dev [<app>]
       vif install [<app>] [--to <folder>]
       vif --version"""


def read_arguments():
    parser = ArgumentParser(prog="vif", usage=USAGE, description="A dev tool for QML apps.")
    parser.add_argument("--version", action="version", version=version("vif"))
    commands = parser.add_subparsers(title="commands", prog="vif", metavar="<command>", dest="command", required=True)
    for name, words in (("dev", "open the live preview of an app"), ("install", "make shortcuts for the live preview of an app")):
        command = commands.add_parser(name, help=words, description=f"{words.capitalize()}.")
        command.add_argument("app", metavar="<app>", nargs="?", default=".",
                             help="a vif.json, or the folder that contains it. Without it, the folder where you are")
    command.add_argument("--to", metavar="<folder>", help="write the shortcut there, not on the desktop and in the Start menu")
    return parser.parse_args()


def main():
    asked = read_arguments()
    try:
        config = read_config(asked.app)
        choose(config.qt)
        return open_preview(config) if asked.command == "dev" else install_shortcuts(config, asked.to)
    except ConfigError as error:
        show_error(error)
        return 2


if __name__ == "__main__":
    sys.exit(main())
