"""Keep the saved values of an app on this computer, for the current user only."""
import ctypes
import json
import os
import sys

from .qt import QtCore, Slot

if sys.platform == "win32":
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_char))]

    def convert(change, data):
        source, result = Blob(len(data), ctypes.create_string_buffer(data, len(data))), Blob()
        if not change(ctypes.byref(source), None, None, None, None, 0, ctypes.byref(result)):
            raise ctypes.WinError()
        try:
            return ctypes.string_at(result.data, result.size)
        finally:
            ctypes.windll.kernel32.LocalFree(result.data)

    def lock(data):
        return convert(ctypes.windll.crypt32.CryptProtectData, data)

    def unlock(data):
        return convert(ctypes.windll.crypt32.CryptUnprotectData, data)
else:
    def lock(data):
        return data

    def unlock(data):
        return data


class Store(QtCore.QObject):
    def __init__(self, file, parent=None):
        super().__init__(parent)
        self.file, self.values = file, {}
        self.timer = QtCore.QTimer(self, singleShot=True, interval=0, timeout=self.write)
        if file.exists():
            try:
                self.values = json.loads(unlock(file.read_bytes()))
            except (OSError, ValueError):
                # Windows cannot read a file from another computer or another user. The app then starts with no saved values.
                pass

    @Slot(result=str)
    def read(self):
        return json.dumps(self.values)

    @Slot(str, "QVariant")
    def keep(self, name, value):
        self.values[name] = value
        self.timer.start()

    def put_back(self, values):
        self.values = {**values}
        self.timer.start()

    def write(self):
        self.timer.stop()
        self.file.parent.mkdir(parents=True, exist_ok=True)
        part = self.file.with_suffix(".part")
        with open(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_BINARY", 0), 0o600), "wb") as file:
            file.write(lock(json.dumps(self.values).encode()))
        part.replace(self.file)
