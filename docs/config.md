# preview.json

One file describes one app. All the paths start at the folder of the file, except `entry` and `to`, which are paths inside the app. Use `/` in all of them.

```json
{
	"name": "Clock",
	"icon": "app/icon.png",
	"entry": "main.qml",
	"qt": 5,
	"folders": ["app", { "from": "../packages/buttons/qml", "to": "buttons" }],
	"build": {
		"command": ["bun", "preview/build.ts"],
		"watch": ["src"],
		"restart": ["tools"]
	},
	"keeper": "preview/State.qml",
	"video": true
}
```

| Field | Type | What it does |
| --- | --- | --- |
| `name` | text, required | The title of the window, and the name of the shortcut and of the data folder. It must be a correct file name. |
| `icon` | path, required | The picture of the window and of the shortcut. |
| `entry` | path inside the app, required | The QML file to open. Its capitals must be exact. |
| `qt` | `5` or `6` | The version of Qt. The default is `5`, which is Qt 5.15. See [Qt versions](qt-versions.md). |
| `imports` | list of folders | Where the app finds more QML modules, also those with a C++ plugin. See [apps with C++ types](cpp-apps.md). |
| `program` | list of words | The program of an app that registers its own C++ types, and its arguments. See [apps with C++ types](cpp-apps.md). |
| `folders` | list | The folders that make the app. Required without `build`. |
| `build` | object | The command that makes the other files. See [the build command](build-command.md). |
| `keeper` | path | The QML file that keeps your place. See [keep your place](keep-your-place.md). |
| `video` | `true` or `false` | Makes `QtMultimedia` of Qt 5.15 work on Windows. The default is `false`. It changes nothing on Qt 6. |

The preview refuses a field that it does not know. Each error names the field, for example `folders[1].from points to no, which does not exist`.

## folders

A text is a folder that goes to the root of the app. An object also gives its place:

| Field | Type | What it does |
| --- | --- | --- |
| `from` | path, required | The folder to copy, with all that it contains. |
| `to` | path inside the app | Where its files go. The default is the root of the app. |

If two folders give the same file, the one of the last folder wins. The files of the build command win over both.

Put QML from packages where your release has it, so that the imports of your app work in both.

## build

| Field | Type | What it does |
| --- | --- | --- |
| `command` | list of words, required | The program and its arguments. It runs in the folder of `preview.json`. |
| `watch` | list of paths | A change here asks for a build. |
| `restart` | list of paths | A change here also starts the command again. Put the files of the command itself here. |

A change in `folders` alone does not ask for a build. If the build reads a folder of the app, name it in `watch` too.

## keeper

The file must be outside `folders`. Your release then cannot contain it.
