"""Read `preview.json`. All the paths of a `Config` are absolute and exist."""
import json
import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

REQUIRED = object()


class ConfigError(Exception):
    """A `preview.json` that cannot be used. The message names the field."""


@dataclass(frozen=True)
class Folder:
    source: Path
    target: PurePosixPath


@dataclass(frozen=True)
class Build:
    command: tuple[str, ...]
    watch: tuple[Path, ...]
    restart: tuple[Path, ...]


@dataclass(frozen=True)
class Config:
    file: Path
    name: str
    icon: Path
    entry: PurePosixPath
    folders: tuple[Folder, ...]
    build: Build | None
    keeper: Path | None
    has_video: bool
    qt: int
    imports: tuple[Path, ...]
    program: tuple[str, ...]


class Fields:
    """The fields of one JSON object. Each read removes the field, thus those that stay are unknown."""

    def __init__(self, file, value, place):
        self.file, self.place = file, place
        if not isinstance(value, dict):
            self.fail("", f"must be an object, not {json.dumps(value)}")
        self.values = dict(value)

    def fail(self, field, message):
        place = ".".join(part for part in (self.place, field) if part) or "the file"
        raise ConfigError(f"{self.file}: {place} {message}")

    def read(self, field, kind, words, default=REQUIRED):
        value = self.values.pop(field, None)
        if value is None:
            if default is REQUIRED:
                self.fail(field, "is missing")
            return default
        if not isinstance(value, kind) or value == "":
            self.fail(field, f"must be {words}, not {json.dumps(value)}")
        return value

    def read_choice(self, field, choices, default):
        value = self.read(field, int, " or ".join(map(str, choices)), default)
        if value not in choices:
            self.fail(field, f"must be {' or '.join(map(str, choices))}, not {json.dumps(value)}")
        return value

    def find_path(self, field, text, is_folder=None):
        path = (self.file.parent / text).resolve()
        if not path.exists():
            self.fail(field, f"points to {text}, which does not exist")
        if is_folder is not None and path.is_dir() != is_folder:
            self.fail(field, f"must point to a {'folder' if is_folder else 'file'}, and {text} is not one")
        return path

    def read_paths(self, field, is_folder=None):
        texts = self.read(field, list, "a list of paths", [])
        for at, text in enumerate(texts):
            if not isinstance(text, str) or not text:
                self.fail(f"{field}[{at}]", f"must be a path, not {json.dumps(text)}")
        return tuple(self.find_path(f"{field}[{at}]", text, is_folder) for at, text in enumerate(texts))

    def read_words(self, field, default=REQUIRED):
        """A program and its arguments."""
        words = self.read(field, list, "a list of words", default)
        if words != default and not (words and all(isinstance(word, str) and word for word in words)):
            self.fail(field, f"must be a list of words, not {json.dumps(words)}")
        return tuple(words)

    def read_inner(self, field, text):
        """A path inside the app."""
        path = PurePosixPath(text)
        if path.is_absolute() or ".." in path.parts or "\\" in text or ":" in text:
            self.fail(field, f"must be a path inside the app with `/` between its parts, not {json.dumps(text)}")
        return path

    def end(self):
        if self.values:
            self.fail(next(iter(self.values)), "is not a known field")


def read_folder(file, value, at):
    fields = Fields(file, {"from": value} if isinstance(value, str) else value, f"folders[{at}]")
    folder = Folder(
        fields.find_path("from", fields.read("from", str, "a path"), is_folder=True),
        fields.read_inner("to", fields.read("to", str, "a path inside the app", ".")),
    )
    fields.end()
    return folder


def read_build(file, value):
    fields = Fields(file, value, "build")
    build = Build(fields.read_words("command"), fields.read_paths("watch"), fields.read_paths("restart"))
    fields.end()
    return build


def read_config(path):
    """Read the `preview.json` at `path`, or the one inside the folder at `path`."""
    path = Path(path).resolve()
    file = path / "preview.json" if path.is_dir() else path
    try:
        value = json.loads(file.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        raise ConfigError(f"{file} does not exist") from None
    except ValueError as error:
        raise ConfigError(f"{file}: {error}") from None

    fields = Fields(file, value, "")
    name = fields.read("name", str, "a text")
    # The name becomes the name of a folder and of a shortcut.
    if re.search(r'[\\/:*?"<>|\x00-\x1f]|^[. ]|[. ]$', name):
        fields.fail("name", f"must also be a correct file name, and {json.dumps(name)} is not one")
    build = fields.read("build", dict, "an object", None)
    keeper = fields.read("keeper", str, "a path", None)
    config = Config(
        file=file,
        name=name,
        icon=fields.find_path("icon", fields.read("icon", str, "a path"), is_folder=False),
        entry=fields.read_inner("entry", fields.read("entry", str, "a path inside the app")),
        folders=tuple(read_folder(file, folder, at)
                      for at, folder in enumerate(fields.read("folders", list, "a list of folders", []))),
        build=None if build is None else read_build(file, build),
        keeper=None if keeper is None else fields.find_path("keeper", keeper, is_folder=False),
        has_video=fields.read("video", bool, "true or false", False),
        qt=fields.read_choice("qt", (5, 6), 5),
        imports=fields.read_paths("imports", is_folder=True),
        program=fields.read_words("program", ()),
    )
    fields.end()
    if not config.folders and not config.build:
        fields.fail("folders", "is missing, and there is no `build` to make the app")
    for folder in config.folders:
        if config.keeper and config.keeper.is_relative_to(folder.source):
            fields.fail("keeper", f"must be outside {folder.source}, or the app that you release contains it")
    return config
