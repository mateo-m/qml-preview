"""Talk with a program that Qt built for QML debugging: give it files, and run JavaScript in it.

The program connects to a local socket of ours, which only the current user can open. A TCP port would let every
program on the computer run code in the app.
"""
import json
from struct import calcsize, pack, unpack
from urllib.parse import quote
from uuid import uuid4

from .qt import QtCore, QtNetwork, Signal, wait

SERVICES = ("QmlPreview", "QmlDebugger")
# The commands of the QmlPreview service.
FILE, LOAD, REQUEST, ERROR, RERUN, DIRECTORY, CLEAR_CACHE = range(7)
# The type of a text in a `QVariant`.
TEXT = 10
# A file that opens nothing. The service of Qt 5.15 opens the first QML file that it gets a second time, thus it gets this one.
BAD_FILE = ":/qml-preview/bad.qml"
# A program that is busy for longer does not answer any more.
ANSWER_LIMIT = 30_000


def write_data(data):
    return pack(">I", len(data)) + data


def write_text(text):
    return write_data(text.encode("utf-16-be"))


def write_texts(texts):
    return pack(">I", len(texts)) + b"".join(map(write_text, texts))


class Reader:
    """Read the values that `QDataStream` of Qt wrote."""

    def __init__(self, data):
        self.data, self.at = data, 0

    def take(self, size):
        self.at += size
        return self.data[self.at - size:self.at]

    def read(self, kind):
        return unpack(">" + kind, self.take(calcsize(kind)))[0]

    def read_data(self):
        # Qt writes this size for a value that is null.
        return b"" if (size := self.read("I")) == 0xFFFFFFFF else self.take(size)

    def read_text(self):
        return self.read_data().decode("utf-16-be")


class Debugger(QtCore.QObject):
    connected = Signal()
    # The program closed the connection, or stopped.
    lost = Signal()
    # The program made the root object of a QML file.
    changed = Signal()

    def __init__(self, find_file, parent):
        """`find_file` takes the path that the program opens. It gives bytes, a list of names, or None for the program's own file."""
        super().__init__(parent)
        self.find_file, self.socket, self.data, self.answers, self.query = find_file, None, b"", {}, 0
        self.is_connected, self.refused = False, set()
        # The time of the whole start, until the program has its page.
        self.start_limit = None
        self.server = QtNetwork.QLocalServer(self)
        self.server.setSocketOptions(QtNetwork.QLocalServer.UserAccessOption)
        if not self.server.listen(f"qml-preview-{uuid4().hex}"):
            raise OSError(self.server.errorString())
        self.server.newConnection.connect(self.accept)

    @property
    def argument(self):
        """What the program must get, to connect here before it opens its QML."""
        return f"-qmljsdebugger=file:{self.server.serverName()},block,services:{','.join(SERVICES)}"

    def accept(self):
        self.socket = self.server.nextPendingConnection()
        self.socket.readyRead.connect(self.read)
        self.socket.disconnected.connect(self.lost)
        # "Hello", the version of the protocol, our services, the version of `QDataStream`, "a packet can have many messages".
        self.send("QDeclarativeDebugServer", pack(">ii", 0, 1) + write_texts(SERVICES) + pack(">i?", 17, True))

    def send(self, name, data):
        packet = write_text(name) + data
        self.socket.write(pack("<i", len(packet) + 4) + packet)
        self.socket.flush()

    def tell_preview(self, command, data=b""):
        self.send("QmlPreview", write_data(pack("b", command) + data))

    def read(self):
        self.data += self.socket.readAll().data()
        while len(self.data) >= 4 and len(self.data) >= (size := unpack("<i", self.data[:4])[0]):
            packet, self.data = Reader(self.data[4:size]), self.data[size:]
            service = packet.read_text()
            if service == "QDeclarativeDebugClient":
                if packet.read("i") == 0:
                    self.tell_preview(FILE, write_text(BAD_FILE) + write_data(b"No QML"))
                    self.is_connected = True
                    self.connected.emit()
                continue
            while packet.at < len(packet.data):
                message = Reader(packet.read_data())
                if service == "QmlPreview":
                    self.hear_preview(message)
                elif message.read_data() == b"OBJECT_CREATED":
                    self.changed.emit()
                else:
                    self.answers[message.read("i")] = message

    def hear_preview(self, message):
        if message.read("b") != REQUEST:
            return
        path = message.read_text()
        found = self.find_file(path)
        if found is None:
            self.refused.add(path)
            self.tell_preview(ERROR, write_text(path))
        elif isinstance(found, bytes):
            self.tell_preview(FILE, write_text(path) + write_data(found))
        else:
            self.tell_preview(DIRECTORY, write_text(path) + write_texts(found))

    def forget_answers(self):
        """The program asks again for each file that it reads."""
        self.tell_preview(CLEAR_CACHE)

    def forget_files(self):
        """The program compiles each file again when it needs it. The open objects stay."""
        self.forget_answers()
        # The program never asks again for a file that we refused, until it loads something below it.
        for path in [path for path in self.refused if self.find_file(path) is not None]:
            self.refused.remove(path)
            url = f"qrc{path}" if path.startswith(":") else QtCore.QUrl.fromLocalFile(path).toString()
            self.tell_preview(LOAD, write_data(f"{url}{BAD_FILE}".encode()))
        # Only this command makes the engine forget its compiled files.
        self.tell_preview(LOAD, write_data(f"qrc{BAD_FILE}".encode()))

    def ask(self, kind, data=b""):
        """Ask the QML debugger of the program, and wait for its answer."""
        self.query += 1
        query, limit = self.query, self.start_limit or QtCore.QDeadlineTimer(ANSWER_LIMIT)
        self.send("QmlDebugger", write_data(write_data(kind) + pack(">i", query) + data))
        while query not in self.answers:
            if self.socket.state() != QtNetwork.QLocalSocket.ConnectedState:
                raise RuntimeError("The program stopped")
            if not wait([self.socket.readyRead, self.lost], limit.remainingTime()):
                raise RuntimeError("The program does not answer")
        return self.answers.pop(query)

    def find_object(self, path):
        """The number of the root object that the program made from the QML file at `path`, or None."""
        engines = self.ask(b"LIST_ENGINES")
        for _ in range(engines.read("i")):
            engines.read_text()
            if (found := self.find_in_context(self.ask(b"LIST_OBJECTS", pack(">i", engines.read("i"))), path)) is not None:
                return found
        return None

    def find_in_context(self, answer, path):
        if answer.at == len(answer.data):
            # The engine is gone.
            return None
        # The name and the number of a context, the contexts in it, and its root objects.
        answer.read_text(), answer.read("i")
        inner, found = [self.find_in_context(answer, path) for _ in range(answer.read("i"))], []
        for _ in range(answer.read("i")):
            url = answer.read_data().decode()
            # Its line, column, id, name and type.
            answer.read("i"), answer.read("i"), answer.read_text(), answer.read_text(), answer.read_text()
            number, _, _ = answer.read("i"), answer.read("i"), answer.read("i")
            found.append(number if url.removeprefix("qrc").removeprefix("file://").endswith(quote(path, "/:")) else None)
        # The objects of a delegate have the address of the same file, and their context lies in the one of the root object.
        return next((number for number in found + inner if number is not None), None)

    def evaluate(self, words, scope):
        """The value of a JavaScript expression that sees what the object with the number `scope` sees."""
        # The debugger does not send all types of values, thus this one travels as text.
        words = ("(function () { try { return JSON.stringify({ value: (%s) }); }"
                 " catch (error) { return JSON.stringify({ error: String(error) }); } }).call(this)" % words)
        answer = self.ask(b"EVAL_EXPRESSION", pack(">i", scope) + write_text(words))
        # A `QVariant` starts with its type and whether it is null.
        kind, _ = answer.read("I"), answer.read("?")
        if kind != TEXT:
            raise RuntimeError(f"The program answered with a value of type {kind}")
        try:
            answer = json.loads(text := answer.read_text())
        except ValueError:
            raise RuntimeError(text) from None
        if "error" in answer:
            raise RuntimeError(answer["error"])
        return answer.get("value")

    def close(self):
        self.server.close()
        if self.socket:
            self.socket.abort()
