# Keep your place over a new start

Many saves are [hot updates](hot-reload.md), and those keep all the state. The others make a new copy of your app, and all its properties go back to their first values. A state keeper is a QML file that takes what you want to keep from the old copy, and puts it in the new one.

## Write a state keeper

1. Write `preview/State.qml`, outside the folders of your app:

	```qml
	import QtQuick 2.15

	Item {
		id: keeper

		property var app

		signal restored()

		function read() { return JSON.stringify({ isLarge: app.isLarge }); }

		function restore(text) {
			app.isLarge = JSON.parse(text).isLarge;
			keeper.restored();
		}
	}
	```

2. Name it in `preview.json`:

	```json
	{
		"keeper": "preview/State.qml"
	}
	```

3. Close the preview, and open it again.

If your app opens a page after an answer from a server, restore the page when that answer arrives, and call `restored()` after that.

## The contract

| Member | What the preview does with it |
| --- | --- |
| `property var app` | Sets it to the root item of your app, before it calls anything. |
| `function read()` | Calls it on the old version. It gives a text. The format is yours. |
| `function restore(text)` | Calls it on the new version, with the text of `read()`. |
| `signal restored()` | Waits for it, then shows the new version. |

The last picture of the old version stays on the screen until `restored()`. After 10 seconds, the preview shows the new version without it.

If you save again before `restored()`, the next version gets the same text. A half-restored page is thus never saved.

An error in the keeper goes to the console, and your app opens on its first page.

The keeper is an item inside your app, also if the root of your app is a window. It can use timers and connections. It can only read what your app exposes from its root item, such as properties and aliases.

The state lives in memory. It goes away when you close the preview.
