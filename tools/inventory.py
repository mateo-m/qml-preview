"""Print the parts that users can use, for wiki-check: the fields of `preview.json`, and what a check can do."""
import inspect
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from qml_preview import check, config

SAMPLE = {
    "name": "Clock",
    "icon": "icon.png",
    "entry": "main.qml",
    "folders": [{"from": "app"}],
    "build": {"command": ["true"]},
}
NAMES = {"": "preview.json", "folders[0]": "folders", "build": "build"}


class Listener(config.Fields):
    """Reads a real file, and notes each field that the reader asks for."""

    found = {}

    def read(self, field, kind, words, default=config.REQUIRED):
        # Only the words "a path" and "an object" start with an article that a table does not need.
        kind_name = words.removeprefix("a ").removeprefix("an ")
        value = "" if default in (config.REQUIRED, None, [], ()) else json.dumps(default)
        self.found.setdefault(self.place, []).append(
            {"name": field, "type": kind_name, "default": value, "isRequired": default is config.REQUIRED})
        return super().read(field, kind, words, default)


def list_fields():
    config.Fields = Listener
    with TemporaryDirectory() as folder:
        root = Path(folder)
        (root / "app").mkdir()
        (root / "icon.png").touch()
        (root / "preview.json").write_text(json.dumps(SAMPLE))
        config.read_config(root)
    return [{"name": NAMES[place], "file": "src/qml_preview/config.py", "members": members} for place, members in Listener.found.items()]


def get_label(name, member):
    if isinstance(member, property):
        return name
    signature = inspect.signature(member)
    return name + str(signature.replace(parameters=list(signature.parameters.values())[1:]))


def list_check():
    members = [{"name": name, "label": get_label(name, member)} for name, member in inspect.getmembers(check.Check) if not name.startswith("_")]
    return [{"name": "open_hidden", "file": "src/qml_preview/check.py", "members": members}]


print(json.dumps([*list_fields(), *list_check()]))
