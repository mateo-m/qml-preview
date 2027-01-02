import subprocess
import sys

import pytest


def run(*words, folder=None):
    return subprocess.run([sys.executable, "-m", "vif", *words], cwd=folder, capture_output=True, encoding="utf-8", timeout=60)


@pytest.mark.parametrize("command", ["dev", "install"])
def test_a_wrong_config_stops_the_command_with_the_field(app, command):
    app.configure(entry=5)
    done = run(command, str(app.folder))
    assert done.returncode == 2
    assert "entry must be a path inside the app, not 5" in done.stderr


def test_without_an_app_it_reads_the_folder_where_you_are(app):
    app.configure(entry=5)
    done = run("dev", folder=app.folder)
    assert done.returncode == 2
    assert "entry must be a path inside the app, not 5" in done.stderr


def test_without_a_command_it_tells_the_commands():
    done = run()
    assert done.returncode == 2
    assert "<command>" in done.stderr
