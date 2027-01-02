"""An error of a new version, as the card shows it."""
from pathlib import Path


class Broken(Exception):
    """A version that cannot open."""

    def __init__(self, problem):
        super().__init__(problem["message"])
        self.problem = problem


def describe(message, path=None, line=0, column=0):
    """Give the place of an error and the lines of code around it."""
    if path is None:
        return {"place": "", "message": message, "code": []}
    path = Path(path).resolve()
    text = path.read_text(encoding="utf-8", errors="replace").splitlines() if path.is_file() else []
    first = max(0, line - 4)
    return {
        "place": ":".join([path.as_posix(), *(str(number) for number in (line, column) if number > 0)]),
        "message": message,
        "code": [{"line": first + at + 1, "text": row.replace("\t", "    "), "isWrong": first + at + 1 == line}
                 for at, row in enumerate(text[first:line + 3])] if line > 0 else [],
    }
