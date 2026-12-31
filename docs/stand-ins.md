# The fbx stand-ins

A Freebox Player has the QML modules `fbx.application` and `fbx.system`. A computer does not. This package has stand-ins for the parts below, for the preview, and for the `qml` and `qmltestrunner` tools of Qt.

## Use them without the preview

With Bun, install `freebox-preview-0.1.0.tgz` as in [the build command](build-command.md#write-one-with-bun). `standInsFolder` is the absolute path of the folder:

```ts
import { standInsFolder } from "freebox-preview";

const tests = Bun.spawn(["qmltestrunner", "-import", standInsFolder, "-input", "tests"], { stdio: ["ignore", "inherit", "inherit"] });

process.exit(await tests.exited);
```

With Python, the same folder is `freebox_preview.stand_ins_folder`.

To open an app with saved values:

```sh
qml -I <folder> app/main.qml -- '--saved={"token":"abc"}' --saved-after=400
```

| Option | What it does |
| --- | --- |
| `--saved=<JSON>` | The values that `Settings` loads. The default is `{}`. |
| `--saved-after=<ms>` | How long `Settings` waits before it loads them. The default is 100. |

## fbx.application 1.0

### Application

The root of an app. With the tools of Qt, it is a visible `Window` of 1280 × 720. In the preview, it is an item that fills the window of the preview, with a `title` that has no effect.

An app that uses other members of `Window` on its root does not open in the preview.

### Settings

An object that keeps its own properties. It has the signal `ready()`, which comes after the saved values are there.

| | In the preview | With the tools of Qt |
| --- | --- | --- |
| Loads | the values of the last time | the values of `--saved=` |
| Writes | each change of a text, a number or a boolean | nothing |
| `ready()` | after the page exists | after the time of `--saved-after=` |

With the tools of Qt, the property `isLoaded` is `true` after the values are there. A test can find the object with it.

### App

An object with one function, `urlOpen(url, mime)`. The stand-in does not open anything. It keeps the two values in `App.link` and `App.mime`, for tests.

## fbx.system 1.0

### Device

| Property | Value |
| --- | --- |
| `model` | `"fbx6hd"` |
| `is4k` | `false` |
| `hdrModes` | `0` |

The values are fixed.
