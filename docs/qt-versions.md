# Qt versions

The preview runs an app on Qt 5.15 or on Qt 6. The field `qt` of [preview.json](config.md) selects one:

```json
{
	"qt": 6
}
```

Without the field, the app runs on Qt 5.15.

## Install the correct one

The package contains no Qt. Each version is an extra, and you need only the ones that your apps use:

| Extra | What you get |
| --- | --- |
| `qt5` | Qt 5.15.2, through PyQt5 |
| `qt6` | Qt 6.12.1, through PySide6, with the modules of [PySide6-Essentials](https://pypi.org/project/PySide6-Essentials/), such as Qt Quick, Controls, Layouts and Effects |
| `qt6-all` | Also Qt Multimedia, Qt Charts, Qt Quick 3D and the other modules of PySide6 |
| `video` | `qt5`, and the video of Qt 5.15 on Windows |

To install more than one, put a comma between them:

```sh
uv tool install "qml-preview[qt5,qt6] @ ./qml_preview-0.1.0-py3-none-any.whl"
```

If the Qt of an app is not there, the preview tells which extra to install.

## Differences

| | Qt 5.15 | Qt 6 |
| --- | --- | --- |
| Video | Needs `"video": true` and the `video` extra on Windows | Needs the `qt6-all` extra. `"video"` changes nothing. |
| The [`fbx` stand-ins](stand-ins.md) | Work in the preview, and with the tools of Qt | Tested in the preview only |

The root of your app can be an item, or a window such as `Window` or `ApplicationWindow`. The preview shows an item in a window of its own.

All other parts of the preview work the same on both. The automatic tests run on both.
