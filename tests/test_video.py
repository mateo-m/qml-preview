import io
import os
import subprocess
import sys
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.error import HTTPError
from urllib.request import urlopen

import pytest

av = pytest.importorskip("av", reason="Needs the `video` extra")

from qml_preview import qt
from qml_preview.stream import Relay
from qml_preview.video import LIBRARY, is_right


class Handler(SimpleHTTPRequestHandler):
    def log_message(self, *_):
        pass


@pytest.fixture
def stream(tmp_path):
    """The address of a silent HLS stream of 4 seconds."""
    folder = tmp_path / "stream"
    folder.mkdir()
    with av.open(str(folder / "video.m3u8"), "w", format="hls", options={"hls_time": "1", "hls_list_size": "0"}) as output:
        video = output.add_stream("libx264", rate=25, options={"g": "25"})
        video.codec_context.width, video.codec_context.height, video.codec_context.pix_fmt = 320, 180, "yuv420p"
        for at in range(100):
            frame = av.VideoFrame(320, 180, "yuv420p")
            for number, plane in enumerate(frame.planes):
                plane.update(bytes([at if number == 0 else 128]) * plane.buffer_size)
            output.mux(video.encode(frame))
        output.mux(video.encode())
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(Handler, directory=folder))
    Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/video.m3u8"
    server.shutdown()
    server.server_close()


def test_the_relay_gives_the_whole_stream_as_one_file(stream):
    relay = Relay()
    with urlopen(relay.wrap(stream)) as answer:
        relay.tell_playing(stream)
        data = answer.read()
    with av.open(io.BytesIO(data)) as copy:
        assert copy.format.name == "mpegts"
        assert sum(1 for _ in copy.decode(video=0)) == 100


def test_the_relay_refuses_another_path(stream):
    relay = Relay()
    with pytest.raises(HTTPError, match="404"):
        urlopen(relay.wrap(stream).replace(".ts", "x.ts"))


IS_READY = sys.platform == "win32" and (is_right(LIBRARY) if qt.version == 5 else (qt.qml_folder / "QtMultimedia").is_dir())
VIDEO = {5: 'MediaPlayer { id: player; muted: true; autoPlay: true; source: "%s" } VideoOutput { source: player }',
         6: 'MediaPlayer { id: player; autoPlay: true; source: "%s"; videoOutput: output } VideoOutput { id: output }'}


@pytest.mark.skipif(not IS_READY, reason="Needs Windows and the QtMultimedia of the `video` or `qt6-all` extra")
def test_an_app_plays_a_stream_and_reads_its_own_address(app, stream):
    app.configure(video=True)
    app.change("app/main.qml", "import QtQuick 2.15", "import QtQuick 2.15\nimport QtMultimedia" + (" 5.15" if qt.version == 5 else ""))
    app.change("app/main.qml", "    property int count: 0", f"""    property int count: 0
    property alias player: player
    {VIDEO[qt.version] % stream}""")
    # The offscreen platform of Qt has no video, thus this one opens a window outside the screen.
    environment = {name: value for name, value in os.environ.items() if name not in ("QT_QPA_PLATFORM", "QT_QUICK_BACKEND")}
    done = subprocess.run([sys.executable, str(Path(__file__).with_name("play.py")), str(app.folder)],
                          capture_output=True, encoding="utf-8", env=environment, timeout=60)
    assert done.stdout.splitlines()[-1:] == [stream], done.stdout + done.stderr
