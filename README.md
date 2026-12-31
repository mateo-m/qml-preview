# qml-preview

Live preview of QML apps on a computer. It runs your QML files on Qt 5.15 or Qt 6 in a window, and shows each save in the app that runs.

- **It changes the open app.** [Hot updates](docs/hot-reload.md) keep the typed text, the scroll positions, the focus and the timers.
- **It keeps your place.** Some changes need a new start. With one small file that you write, your app then opens again on the same page.
- **It keeps the last good version.** A save with an error does not close your app. A card shows the message, the file, the line and the code.
- **It runs apps with C++ types.** Name the program of your app, and the preview gives it the new QML files.
- **It builds for you.** If your app needs a bundler, the preview runs your build command and keeps it open between two builds.
- **It stays out of your release.** The preview reads your files and adds nothing to them.

For apps on phones and other devices, look at [Felgo QML Hot Reload](https://felgo.com/qml-hot-reload) first. It changes any number of devices at once, on all the platforms of Qt, and this package shows one app on one computer.

## Requirements

- Windows 10 or 11.
- [uv](https://docs.astral.sh/uv/). It also gets the correct Python and Qt.

Nobody has tested this version on Linux or macOS yet.

## Start in five minutes

1. Download `qml_preview-0.1.0-py3-none-any.whl` from the release.

2. Install it:

	```sh
	uv tool install "qml-preview[qt5] @ ./qml_preview-0.1.0-py3-none-any.whl"
	```

	For apps on Qt 6, write `qt6` in place of `qt5`. [Qt versions](docs/qt-versions.md) tells more.

3. Make a folder `clock` with a folder `app` inside. Put a PNG image in it as `clock/app/icon.png`.

4. Write `clock/app/main.qml`:

	```qml
	import QtQuick 2.15
	import fbx.application 1.0

	Application {
		id: app

		property bool isLarge: false

		Text {
			anchors.centerIn: parent
			color: "white"
			font.pixelSize: app.isLarge ? 160 : 80
			text: Qt.formatTime(new Date(), "hh:mm")
			focus: true

			Keys.onReturnPressed: app.isLarge = !app.isLarge
		}
	}
	```

5. Write `clock/preview.json`:

	```json
	{
		"name": "Clock",
		"icon": "app/icon.png",
		"entry": "main.qml",
		"folders": ["app"]
	}
	```

6. Open the preview:

	```sh
	qml-preview clock
	```

7. Press <kbd>Enter</kbd> to make the text large. Then change `color` to `"gold"` in `main.qml`, and save. The text gets the new color and stays large.

8. Delete the last `}` of `main.qml`, and save. The window shows the error over your app. Put the `}` back, and the card goes away.

A change that needs a new start opens your app on its first page. [Keep your place](docs/keep-your-place.md) tells how to change that.

## Keys

| Key | Button of the remote |
| --- | --- |
| Arrows, <kbd>Enter</kbd> | Arrows, OK |
| <kbd>Esc</kbd> | Back. If the error card is open, <kbd>Esc</kbd> hides the card. |
| <kbd>F2</kbd> | Menu |
| <kbd>F5</kbd> | None. It opens your app again. |
| <kbd>F11</kbd> | None. It turns full screen on and off. |

## Commands

| Command | What it does |
| --- | --- |
| `qml-preview <app>` | Opens the preview. `<app>` is a `preview.json`, or the folder that contains it. |
| `qml-preview install <app>` | Makes a shortcut on the Windows desktop and one in the Start menu. They open the preview without a console. |
| `qml-preview install <app> --to <folder>` | Makes one shortcut, in that folder. |
| `qml-preview --version` | Prints the version. |

`python -m qml_preview` does the same as `qml-preview`.

A shortcut points to the Python that ran `install`. Use `uv tool install` first, because `uvx` can delete its Python later. `install` replaces its own shortcuts, and refuses to replace another one.

## What happens on a save

1. The build command runs, if the changed file is one of its inputs.
2. The preview writes the changed files in its own copy of your app.
3. It compiles them, also those of pages that are not open.
4. It changes the open app, or opens it again. [Hot updates](docs/hot-reload.md) tells which one, and why. After a new start with a [state keeper](docs/keep-your-place.md), the last picture stays on the screen until your page is ready.

If one of these steps fails, the open version stays, and the copy goes back to its last good files.

The preview starts with the last good version, then shows the current one. It ignores files with `.test.` in their name and folders such as `.git`, `node_modules` and `dist`. If you change `preview.json`, close the preview and open it again.

## Saved values

The preview keeps the values of `Settings` in `saved.bin`, in a folder with the `name` of your app:

| System | Folder |
| --- | --- |
| Windows | `%LOCALAPPDATA%\qml-preview\<name>` |
| Linux | `~/.local/share/qml-preview/<name>` |
| macOS | `~/Library/Application Support/qml-preview/<name>` |

On Windows, only your Windows account can decrypt the file. On other systems it is plain JSON that only your account can read. Delete the file to start with no saved values.

## Video

On Qt 6, `QtMultimedia` works after you install the [`qt6-all`](docs/qt-versions.md) extra. The rest of this section is about Qt 5.15.

Set `"video": true` in `preview.json`, and install the `video` extra, which also contains `qt5`:

```sh
uv tool install "qml-preview[video] @ ./qml_preview-0.1.0-py3-none-any.whl"
```

On Windows, `QtMultimedia` then works, also with HLS streams. The Qt packages for Python do not contain one library that it needs. The first start downloads about 140 MB to get that library, and checks its SHA-256 hash.

The preview gives `Audio`, `MediaPlayer`, `SoundEffect` and `VideoOutput`. The other types of `QtMultimedia` are not there. An HLS stream plays at 720p or less, and you cannot seek in it. Encrypted streams do not play.

On other systems, `video` changes nothing.

## Test an app from a script

`qml_preview.check` opens the preview outside the screen, and presses keys in it:

```python
from PyQt5.QtCore import Qt

from qml_preview.check import open_hidden

with open_hidden("clock") as check:
	check.press(Qt.Key_Return)
	assert check.evaluate("isLarge") is True
	assert check.problem is None
	check.take_picture("clock.png")
```

Run it with the wheel:

```sh
uv run --no-project --with "qml-preview[qt5] @ ./qml_preview-0.1.0-py3-none-any.whl" test_clock.py
```

On Qt 6, import `Qt` from `PySide6.QtCore`. One process can open apps of one version of Qt only.

`open_hidden(app, data=None)` uses no saved values, unless `data` is a folder that has some. It gives an object with these members:

| Member | What it is |
| --- | --- |
| `press(*keys)` | Presses keys one after the other. |
| `read_texts()` | The texts of all the visible items. |
| `sees(text)` | Whether a visible item has exactly this text. |
| `wait_for_text(text, seconds=35)` | Waits until `sees(text)` is true. |
| `wait_until(condition, label, seconds=35)` | Waits until the function `condition` gives a true value. If it does not, the error starts with `label`. |
| `evaluate(words)` | The value of a QML expression, in the scope of the root item. |
| `take_picture(file)` | Writes a picture of the app. |
| `problem` | What the error card shows: `place`, `message` and `code`. `None` without a card. |
| `updates` | What each version did, as in the terminal: `"opened"`, `"hot update"`, or `"opened again: "` with the reason. |
| `page` | The root item or window of the app. A hot update keeps it, and a new start gives a new one. |

## Reference

- [preview.json](docs/config.md)
- [Qt versions](docs/qt-versions.md)
- [Apps with C++ types](docs/cpp-apps.md)
- [The build command](docs/build-command.md)
- [Hot updates](docs/hot-reload.md)
- [Keep your place over a new start](docs/keep-your-place.md)
- [The `fbx` stand-ins](docs/stand-ins.md), also for `qml` and `qmltestrunner` without the preview
- [Compared with the tools of Qt and Felgo](docs/compared.md)

## Limits

- The preview shows your QML, not a Freebox Player. Its speed, fonts, video engine and system pages are those of your computer.
- Your app has all the rights of your user account. Preview only apps that you trust.

## Develop

```sh
uv sync --all-extras
uv run pytest
uv run pytest --qt 6
bun install
bun run test
```

`example/` is the app of the tests.

## License

All rights reserved. For Qt 5.15, the preview uses [PyQt5](https://www.riverbankcomputing.com/software/pyqt/), which has the GPL v3 license. For Qt 6, it uses [PySide6](https://doc.qt.io/qtforpython-6/), which has the LGPL v3 license.
