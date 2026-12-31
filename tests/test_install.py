import json
import subprocess
import sys
from pathlib import Path

import pytest

from freebox_preview.config import ConfigError, read_config
from freebox_preview.install import install

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Only Windows has these shortcuts")


def read_shortcut(link):
    script = f"(New-Object -ComObject WScript.Shell).CreateShortcut('{link}') | Select-Object TargetPath, Arguments, IconLocation | ConvertTo-Json"
    return json.loads(subprocess.run(["powershell", "-NoProfile", "-Command", script], capture_output=True, encoding="utf-8").stdout)


@pytest.fixture
def desktop(tmp_path, monkeypatch):
    # The icon goes in the data folder of the user, and Windows gives that one whatever the environment says.
    monkeypatch.setattr("freebox_preview.install.find_data_folder", lambda: tmp_path / "data")
    folder = tmp_path / "desk top"
    folder.mkdir()
    return folder


def test_install_makes_a_shortcut_and_can_run_again(app, desktop):
    for _ in range(2):
        assert install(read_config(app.folder), desktop) == [desktop / "Counter.lnk"]
    shortcut = read_shortcut(desktop / "Counter.lnk")
    assert Path(shortcut["TargetPath"]).name == "pythonw.exe"
    assert shortcut["Arguments"] == f'-I -X utf8 -m freebox_preview "{(app.folder / "preview.json").resolve()}"'
    icon = Path(shortcut["IconLocation"].removesuffix(",0"))
    assert icon.read_bytes()[:4] == b"\0\0\1\0"


def test_install_leaves_another_shortcut_alone(app, desktop):
    link = desktop / "Counter.lnk"
    subprocess.run(["powershell", "-NoProfile", "-Command",
                    f"$s = (New-Object -ComObject WScript.Shell).CreateShortcut('{link}'); $s.TargetPath = 'C:\\Windows\\notepad.exe'; $s.Save()"], check=True)
    before = link.read_bytes()
    with pytest.raises(ConfigError, match="already exists"):
        install(read_config(app.folder), desktop)
    assert link.read_bytes() == before
