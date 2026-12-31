import subprocess
import sys


def test_a_wrong_config_stops_the_command_with_the_field(app):
    app.configure(entry=5)
    done = subprocess.run([sys.executable, "-m", "freebox_preview", str(app.folder)], capture_output=True, encoding="utf-8", timeout=60)
    assert done.returncode == 2
    assert "entry must be a path inside the app, not 5" in done.stderr
