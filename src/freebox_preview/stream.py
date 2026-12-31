"""Give the Windows video engine an MPEG-TS copy of the HLS streams that it cannot open."""
import re
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from itertools import islice
from secrets import token_urlsafe
from select import select
from threading import Event, Thread
from urllib.parse import urljoin
from urllib.request import Request, urlopen

import av

AHEAD = 6
HEIGHT = 720


def fetch(url, first=None, size=None):
    headers = {"User-Agent": "freebox-preview"}
    if size:
        headers["Range"] = f"bytes={first}-{first + size - 1}"
    with urlopen(Request(url, headers=headers), timeout=20) as answer:
        return answer.read()


def list_parts(url):
    """The pieces of one media playlist, each as (address, first byte, size)."""
    parts, span, end = [], None, 0
    for line in fetch(url).decode().splitlines():
        if line.startswith("#EXT-X-MAP"):
            source = re.search(r'URI="([^"]+)"', line)[1]
            ranged = re.search(r'BYTERANGE="(\d+)(?:@(\d+))?"', line)
            parts.append((urljoin(url, source), *((int(ranged[2] or 0), int(ranged[1])) if ranged else (None, None))))
        elif line.startswith("#EXT-X-BYTERANGE:"):
            size, _, first = line.split(":")[1].partition("@")
            span = (int(first or end), int(size))
            end = sum(span)
        elif line and line[0] != "#":
            parts.append((urljoin(url, line), *(span or (None, None))))
            span = None
    return parts


def pick_tracks(url):
    lines = fetch(url).decode().splitlines()
    choices = []
    for at, line in enumerate(lines):
        if line.startswith("#EXT-X-STREAM-INF"):
            height = re.search(r"RESOLUTION=\d+x(\d+)", line)
            group = re.search(r'AUDIO="([^"]+)"', line)
            choices.append((int(height[1]) if height else 0, urljoin(url, lines[at + 1]), group and group[1]))
    if not choices:
        return [url]
    fits = [choice for choice in choices if choice[0] <= HEIGHT]
    _, video, group = max(fits) if fits else min(choices)
    sounds = [re.search(r'URI="([^"]+)"', line) for line in lines
              if line.startswith("#EXT-X-MEDIA:TYPE=AUDIO") and group and f'GROUP-ID="{group}"' in line]
    return [video] + [urljoin(url, sound[1]) for sound in sounds if sound][:1]


class Track:
    """A file that is read forward only, with the next pieces fetched early."""

    def __init__(self, url, pool):
        self.pool, self.parts, self.rest = pool, iter(list_parts(url)), b""
        self.coming = [pool.submit(fetch, *part) for part in islice(self.parts, AHEAD)]

    def read(self, size):
        while not self.rest and self.coming:
            self.rest = self.coming.pop(0).result()
            self.coming += [self.pool.submit(fetch, *part) for part in islice(self.parts, 1)]
        data, self.rest = self.rest[:size], self.rest[size:]
        return data


class Output:
    def __init__(self, file):
        self.write = file.write


def copy(url, file):
    with ThreadPoolExecutor(AHEAD * 2) as pool:
        inputs = [av.open(Track(track, pool)) for track in pick_tracks(url)]
        output = av.open(Output(file), "w", format="mpegts", options={"flush_packets": "1"})
        try:
            queues = []
            for source in inputs:
                streams = {stream: output.add_stream_from_template(stream)
                           for stream in source.streams if stream.type in ("video", "audio")}
                queues.append((source.demux(*streams), streams))
            heads = [next(packets, None) for packets, _ in queues]
            while any(heads):
                at = min((at for at, head in enumerate(heads) if head),
                         key=lambda at: heads[at].dts * heads[at].time_base if heads[at].dts is not None else 0)
                packets, streams = queues[at]
                packet = heads[at]
                heads[at] = next(packets, None)
                if packet.dts is not None:
                    packet.stream = streams[packet.stream]
                    output.mux(packet)
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
            # A player that leaves early also makes the last write of this file fail.
            with suppress(av.error.PyAVCallbackError):
                output.close()


def has_left(connection):
    """A player sends nothing after its question, thus its connection only has news when it closes."""
    return bool(select([connection], [], [], 0)[0])


class Relay:
    """Each address has its own secret, thus no other page or program can use this relay."""

    def __init__(self):
        streams = self.streams = {}

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path not in streams:
                    self.send_error(404)
                    return
                url, is_playing = streams[self.path]
                self.send_response(200)
                self.send_header("Content-Type", "video/mp2t")
                self.end_headers()
                with suppress(ConnectionError):
                    copy(url, self.wfile)
                    # Windows refuses to start a stream whose connection already closed, as that of a short video does.
                    while not is_playing.wait(1) and not has_left(self.connection):
                        pass

            def log_message(self, *_):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.address = f"http://127.0.0.1:{self.server.server_port}"
        Thread(target=self.server.serve_forever, daemon=True).start()

    def wrap(self, url):
        path = f"/{token_urlsafe(16)}.ts"
        self.streams[path] = url, Event()
        return self.address + path

    def tell_playing(self, url):
        for known, is_playing in [*self.streams.values()]:
            if known == url:
                is_playing.set()
