from time import monotonic, sleep

from vif.check import open_hidden
from vif.qt import QtCore

# Counts its builds, and puts the words of `src/words.txt` in a QML file of the app.
BUILD = """
import json, pathlib, shutil, sys, time
builds = 0
for _ in sys.stdin:
    builds += 1
    print("The command can also say something")
    words = pathlib.Path("src/words.txt").read_text()
    out = pathlib.Path("out")
    out.mkdir(exist_ok=True)
    if words == "stop":
        print("No words left", file=sys.stderr)
        sys.exit(4)
    if words == "stop without a word":
        sys.exit(5)
    if words == "slow":
        (out / "slow").touch()
        time.sleep(30)
    if words == "clear":
        shutil.rmtree(out)
        pathlib.Path("cleared").touch()
        time.sleep(1)
        out.mkdir()
    if words.startswith("bad"):
        print("Bad words", file=sys.stderr)
        answer = {"ok": False, "problem": {"message": "These words are bad", "file": "src/words.txt", "line": 1, "column": 5}}
    elif words == "plain":
        answer = {"ok": False, "problem": {"message": "No place"}}
    elif words == "odd":
        answer = {"ok": True}
    else:
        (out / "Words.qml").write_text('Title { text: "%s, build %d" }' % (words, builds))
        answer = {"ok": True, "folder": "out"}
    print(json.dumps(answer), flush=True)
"""


def prepare(app):
    app.add_build(BUILD, watch=["src"], restart=["tools"])
    app.write("src/words.txt", "hello")
    app.change("app/main.qml", "            Title { text: app.page }", "            Words {}\n            Title { text: app.page }")


def wait_for_message(check, message):
    check.wait_until(lambda: check.problem and message in check.problem["message"], message)
    return check.problem


def test_a_build_command_stays_open_between_two_builds(app):
    prepare(app)
    with open_hidden(app.folder) as check:
        assert check.sees("hello, build 1")
        check.press(QtCore.Qt.Key_Up)
        app.write("src/words.txt", "bye")
        check.wait_for_text("bye, build 2")
        assert check.sees("Count 1")


def test_a_save_of_a_screen_does_not_build(app):
    prepare(app)
    with open_hidden(app.folder) as check:
        app.change("app/main.qml", '"Count "', '"Total "')
        check.wait_for_text("Total 0")
        assert check.sees("hello, build 1")


def test_another_folder_in_the_place_of_a_watched_one_builds_again(app):
    prepare(app)
    app.write("other/words.txt", "bye")
    with open_hidden(app.folder) as check:
        assert check.sees("hello, build 1")
        (app.folder / "src").rename(app.folder / "old")
        (app.folder / "other").rename(app.folder / "src")
        # The command starts again, because its own folder can also be another one.
        check.wait_for_text("bye, build 1")
        app.write("src/words.txt", "back")
        check.wait_for_text("back, build 2")


def test_a_change_of_the_command_starts_it_again(app):
    prepare(app)
    with open_hidden(app.folder) as check:
        app.write("src/words.txt", "bye")
        check.wait_for_text("bye, build 2")
        app.change("tools/build.py", "%s, build", "%s! build")
        check.wait_for_text("bye! build 1")


def test_a_problem_of_the_build_shows_its_place_until_the_build_is_good(app):
    prepare(app)
    with open_hidden(app.folder) as check:
        app.write("src/words.txt", "bad words")
        problem = wait_for_message(check, "These words are bad")
        assert problem["place"] == f"{(app.folder / 'src/words.txt').as_posix()}:1:5"
        assert problem["code"] == [{"line": 1, "text": "bad words", "isWrong": True}]
        assert check.sees("hello, build 1")

        updates = []
        check.preview.live.prepared.connect(updates.append)
        app.change("app/main.qml", '"Count "', '"Total "')
        check.wait_until(lambda: updates, "No update")
        assert "These words are bad" in check.problem["message"]

        app.write("src/words.txt", "good")
        check.wait_until(lambda: check.sees("Total 0") and not check.problem, "The card stays")


def test_a_command_that_stops_shows_its_last_words_and_starts_again(app):
    prepare(app)
    with open_hidden(app.folder) as check:
        app.write("src/words.txt", "stop")
        assert "No words left" in wait_for_message(check, "stopped with code 4")["message"]
        app.write("src/words.txt", "hi")
        check.wait_for_text("hi, build 1")


def test_a_command_that_stops_does_not_show_the_words_of_an_older_build(app):
    prepare(app)
    with open_hidden(app.folder) as check:
        app.write("src/words.txt", "bad words")
        wait_for_message(check, "These words are bad")
        app.write("src/words.txt", "stop without a word")
        assert wait_for_message(check, "stopped with")["message"] == "The build command stopped with code 5."


def test_a_preview_that_closes_during_a_build_shows_no_problem(app, capfd):
    prepare(app)
    with open_hidden(app.folder) as check:
        app.write("src/words.txt", "slow")
        check.wait_until((app.folder / "out/slow").exists, "No build")
    QtCore.QCoreApplication.processEvents()
    assert "update failed" not in capfd.readouterr().err


def test_a_build_waits_until_the_window_has_the_files_of_the_last_one(app, capfd):
    def wait_while_the_window_is_busy(condition, seconds):
        end = monotonic() + seconds
        while not condition() and monotonic() < end:
            sleep(0.02)

    prepare(app)
    with open_hidden(app.folder) as check:
        built = app.folder / "out/Words.qml"
        app.write("src/words.txt", "bye")
        wait_while_the_window_is_busy(lambda: "bye" in built.read_text(), 20)
        app.write("src/words.txt", "clear")
        wait_while_the_window_is_busy((app.folder / "cleared").exists, 1)
        check.wait_for_text("clear, build 3")
    assert "update failed" not in capfd.readouterr().err


def test_answers_without_a_place_or_a_folder(app):
    prepare(app)
    with open_hidden(app.folder) as check:
        app.write("src/words.txt", "plain")
        assert wait_for_message(check, "No place")["code"] == []
        app.write("src/words.txt", "odd")
        wait_for_message(check, "cannot use")


def test_a_program_that_is_not_there(app):
    app.configure(build={"command": ["no-such-program"]})
    with open_hidden(app.folder) as check:
        wait_for_message(check, "no-such-program")


def test_a_built_file_replaces_the_source_and_an_error_in_it_shows_the_source(app):
    app.add_build("""
import json, pathlib, sys
for _ in sys.stdin:
    text = pathlib.Path("app/Title.qml").read_text()
    pathlib.Path("out").mkdir(exist_ok=True)
    pathlib.Path("out/Title.qml").write_text(text.replace("48", "20"))
    print(json.dumps({"ok": True, "folder": "out"}), flush=True)
""", watch=["app/Title.qml"])
    app.change("app/main.qml", "    property int count: 0", "    property int count: 0\n    property alias size: big.font.pixelSize")
    app.change("app/main.qml", "Title { text: app.page }", "Title { id: big; text: app.page }")
    with open_hidden(app.folder) as check:
        assert check.evaluate("size") == 20
        app.change("app/Title.qml", "48", "48 48")
        check.wait_for_text("Update failed")
        assert "/app/Title.qml:5:" in check.problem["place"]
