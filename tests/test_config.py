import json
import sys

import pytest

from qml_preview import qt
from qml_preview.config import ConfigError, read_config


def test_reads_every_field(app):
    app.write("src/a.txt", "")
    app.configure(imports=["src"], program=["build/clock", "--demo"])
    assert read_config(app.folder).imports == ((app.folder / "src").resolve(),)
    assert read_config(app.folder).program == ("build/clock", "--demo")
    app.configure(folders=["app", {"from": "src", "to": "texts/all"}], video=True,
                  build={"command": ["bun", "build.ts"], "watch": ["src"], "restart": ["src/a.txt"]})
    config = read_config(app.folder)
    assert config == read_config(app.folder / "preview.json")
    assert (config.name, config.entry.as_posix(), config.has_video) == ("Counter", "main.qml", True)
    app.configure(qt=None)
    assert read_config(app.folder).qt == 5
    assert config.icon == (app.folder / "app/icon.png").resolve()
    assert [(folder.source.name, folder.target.as_posix()) for folder in config.folders] == [("app", "."), ("src", "texts/all")]
    assert config.build.command == ("bun", "build.ts")
    assert [path.name for path in config.build.watch + config.build.restart] == ["src", "a.txt"]
    assert config.keeper == (app.folder / "preview/State.qml").resolve()


@pytest.mark.parametrize(("fields", "message"), [
    ({"name": None}, "name is missing"),
    ({"name": 3}, "name must be a text, not 3"),
    ({"name": "a/b"}, "name must also be a correct file name"),
    ({"icon": "no.png"}, "icon points to no.png, which does not exist"),
    ({"icon": "app"}, "icon must point to a file"),
    ({"entry": "../main.qml"}, "entry must be a path inside the app"),
    ({"folders": None}, "folders is missing"),
    ({"folders": "app"}, 'folders must be a list of folders, not "app"'),
    ({"folders": ["app", "no"]}, "folders[1].from points to no, which does not exist"),
    ({"folders": ["app/main.qml"]}, "folders[0].from must point to a folder"),
    ({"folders": [{"from": "app", "to": "/x"}]}, "folders[0].to must be a path inside the app"),
    ({"folders": [{"from": "app", "into": "x"}]}, "folders[0].into is not a known field"),
    ({"build": "bun x"}, 'build must be an object, not "bun x"'),
    ({"build": {}}, "build.command is missing"),
    ({"build": {"command": "bun x"}}, "build.command must be a list of words"),
    ({"build": {"command": ["bun"], "watch": ["no"]}}, "build.watch[0] points to no, which does not exist"),
    ({"build": {"command": ["bun"], "watch": [1]}}, "build.watch[0] must be a path, not 1"),
    ({"keeper": "app/Title.qml"}, "keeper must be outside"),
    ({"qt": 4}, "qt must be 5 or 6, not 4"),
    ({"qt": "6"}, 'qt must be 5 or 6, not "6"'),
    ({"imports": ["app/main.qml"]}, "imports[0] must point to a folder"),
    ({"program": "build/clock"}, 'program must be a list of words, not "build/clock"'),
    ({"program": []}, "program must be a list of words, not []"),
    ({"video": "yes"}, 'video must be true or false, not "yes"'),
    ({"watch": ["src"]}, "watch is not a known field"),
])
def test_an_error_names_the_field(app, fields, message):
    app.configure(**fields)
    with pytest.raises(ConfigError) as error:
        read_config(app.folder)
    assert message in str(error.value)
    assert "preview.json" in str(error.value)


def test_a_file_that_is_not_there_or_not_json(app):
    app.write("preview.json", json.dumps([]))
    with pytest.raises(ConfigError, match="the file must be an object"):
        read_config(app.folder)
    app.write("preview.json", "{")
    with pytest.raises(ConfigError, match="line 1"):
        read_config(app.folder)
    with pytest.raises(ConfigError, match="does not exist"):
        read_config(app.folder / "app")


@pytest.mark.parametrize(("version", "binding"), [(5, "PyQt5"), (6, "PySide6")])
def test_a_missing_qt_names_the_extra(monkeypatch, version, binding):
    monkeypatch.setattr(qt, "version", None)
    monkeypatch.setitem(sys.modules, binding, None)
    with pytest.raises(ConfigError, match=rf"install qml-preview\[qt{version}\]"):
        qt.choose(version)


def test_one_process_has_one_qt():
    with pytest.raises(ConfigError, match="Open it in another process"):
        qt.choose(11 - qt.version)
