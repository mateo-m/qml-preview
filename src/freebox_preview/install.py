"""Make shortcuts that open the preview of an app without a console window."""
import json
import os
import subprocess
import sys
from pathlib import Path

from PyQt5.QtCore import QStandardPaths, Qt
from PyQt5.QtGui import QImage

from .build import NO_CONSOLE
from .config import ConfigError
from .window import create_app, find_data_folder

# The values come in one environment variable, because PowerShell reads quotes in its arguments in a different way.
SCRIPT = """
$ErrorActionPreference = 'Stop'
$wanted = $env:FREEBOX_PREVIEW_SHORTCUT | ConvertFrom-Json
$shortcut = (New-Object -ComObject WScript.Shell).CreateShortcut($wanted.link)
if ((Test-Path -LiteralPath $wanted.link) -and $shortcut.Arguments -notlike '*-m freebox_preview *') { exit 3 }
$shortcut.TargetPath = $wanted.program
$shortcut.Arguments = $wanted.arguments
$shortcut.WorkingDirectory = $wanted.folder
$shortcut.IconLocation = $wanted.icon + ',0'
$shortcut.Save()
"""


def install(config, folder=None):
    """Write the shortcuts in `folder`, or on the desktop and in the Start menu."""
    if sys.platform != "win32":
        raise ConfigError("`install` makes Windows shortcuts, and works on Windows only")
    if config.has_video:
        # The download takes a while, and a shortcut has no console that tells about it.
        from .video import add_library
        add_library()
    create_app(config)
    data = find_data_folder()
    data.mkdir(parents=True, exist_ok=True)
    icon = data / "app.ico"
    picture = QImage(str(config.icon))
    if picture.isNull() or not picture.scaled(256, 256, Qt.KeepAspectRatio, Qt.SmoothTransformation).save(str(icon)):
        raise ConfigError(f"{config.file}: icon must be a picture that Qt can read")
    folders = [Path(folder).resolve()] if folder else [
        Path(QStandardPaths.writableLocation(place))
        for place in (QStandardPaths.DesktopLocation, QStandardPaths.ApplicationsLocation)]
    links = [place / f"{config.name}.lnk" for place in folders]
    for link in links:
        wanted = {
            "link": str(link), "icon": str(icon), "folder": str(config.file.parent),
            "program": str(Path(sys.executable).with_name("pythonw.exe")),
            "arguments": f'-I -X utf8 -m freebox_preview "{config.file}"',
        }
        link.parent.mkdir(parents=True, exist_ok=True)
        done = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", SCRIPT], capture_output=True, encoding="utf-8",
            errors="replace", creationflags=NO_CONSOLE, env=os.environ | {"FREEBOX_PREVIEW_SHORTCUT": json.dumps(wanted)})
        if done.returncode == 3:
            raise ConfigError(f"{link} already exists and opens something else. Delete it first, or change `name`.")
        if done.returncode:
            raise ConfigError(f"Could not write {link}.\n{done.stderr.strip()}")
    return links
