"""Talk to the build command of an app. The wiki page "The build command" describes the protocol."""
import json
import subprocess
import sys
from collections import deque
from contextlib import suppress
from shutil import which
from threading import Thread

from .problem import Broken, describe

NO_CONSOLE = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def read_answer(line):
    """An answer is a JSON object with `ok`. All other lines are the command's own words."""
    try:
        answer = json.loads(line)
    except ValueError:
        return None
    return answer if isinstance(answer, dict) and "ok" in answer else None


class Builder:
    """A build command that stays open between two builds. It stops when its input closes."""

    def __init__(self, command, folder):
        self.command, self.folder, self.process = command, folder, None

    def start(self):
        program = which(self.command[0])
        if not program:
            raise Broken(describe(f"The build command needs {self.command[0]}, and it is not on the PATH."))
        self.process = subprocess.Popen(
            [program, *self.command[1:]], cwd=self.folder, encoding="utf-8", errors="replace",
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=NO_CONSOLE)
        self.words = deque(maxlen=12)
        self.listener = Thread(target=self.listen, args=(self.process.stderr, self.words), daemon=True)
        self.listener.start()

    def listen(self, errors, words):
        for line in errors:
            words.append(line.rstrip())
            print(line, end="", file=sys.stderr)

    def build(self):
        """Build once, and give the folder that holds the result."""
        if not self.process or self.process.poll() is not None:
            self.start()
        else:
            self.words.clear()
        process = self.process
        # A command that stopped gives no answer below, and that says more than this error.
        with suppress(OSError, ValueError):
            process.stdin.write("build\n")
            process.stdin.flush()
        for line in process.stdout:
            if answer := read_answer(line):
                return self.read_folder(answer)
            print(line, end="")
        code = process.wait()
        self.listener.join()
        raise Broken(describe("\n".join([f"The build command stopped with code {code}.", *self.words])))

    def read_folder(self, answer):
        match answer:
            case {"ok": True, "folder": str(folder)} if (self.folder / folder).is_dir():
                return (self.folder / folder).resolve()
            case {"ok": False, "problem": {"message": str(message), "file": str(file), **more}}:
                line, column = (number if isinstance(number := more.get(name), int) else 0 for name in ("line", "column"))
                raise Broken(describe(message, self.folder / file, line, column))
            case {"ok": False, "problem": {"message": str(message)}}:
                raise Broken(describe(message))
        raise Broken(describe(f"The build command gave an answer that the preview cannot use: {json.dumps(answer)}"))

    def close(self):
        if not self.process:
            return
        process, self.process = self.process, None
        with suppress(OSError):
            process.stdin.close()
        try:
            process.wait(2)
        except subprocess.TimeoutExpired:
            process.kill()
