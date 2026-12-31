# The build command

The preview starts the `command` of [preview.json](config.md#build) once, and keeps it open. A bundler can thus stay in memory, and a second build takes less time than the first.

## Write one with Bun

1. Download `freebox-preview-0.1.0.tgz` from the release, and put it in a `vendor` folder of your project.

2. Add it to `package.json`:

	```json
	{
		"devDependencies": {
			"freebox-preview": "file:vendor/freebox-preview-0.1.0.tgz"
		}
	}
	```

3. Run `bun install`.

4. Write `preview/build.ts`. This one keeps an esbuild context open:

	```ts
	import { context } from "esbuild";
	import { serveBuilds } from "freebox-preview";

	const bundler = await context({
		entryPoints: ["src/core.ts"],
		bundle: true,
		outdir: "dist/preview",
		logLevel: "silent",
	});

	await serveBuilds(async () => {
		await bundler.rebuild();

		return "dist/preview";
	});
	```

5. Add the command to `preview.json`:

	```json
	{
		"build": {
			"command": ["bun", "preview/build.ts"],
			"watch": ["src"],
			"restart": ["preview/build.ts"]
		}
	}
	```

`serveBuilds` takes a function that builds the app and gives the folder with the result. If the function throws, the card shows the error. For an error of esbuild or Babel, the card also shows the file and the line.

## The result

The folder holds the files that the command made, at their place in the app. These files lie over those of `folders`. Put only the files that the command makes in it, because it replaces all the files with the same name.

The preview does not watch this folder. It can be inside a folder of `watch`.

If a QML file of the result has an error, the card shows the file of `folders` with the same place in the app, because that is the file that you change.

## The protocol

Any program can be a build command. It talks with the preview through its standard input and output, in UTF-8.

1. The preview writes the line `build` for each build.
2. The command answers with one line of JSON.
3. When its input closes, the command stops. After 2 seconds, the preview stops it.

A build that worked gives its folder. The path is absolute, or starts at the folder of `preview.json`:

```json
{ "ok": true, "folder": "dist/preview" }
```

A build that failed gives its problem. Only `message` is required. `line` and `column` count from 1:

```json
{ "ok": false, "problem": { "message": "Unexpected token", "file": "src/core.ts", "line": 12, "column": 5 } }
```

The command can print other lines at any time. The preview shows them in its console.

If the command stops, the card shows its exit code and the last 12 lines of its error output. The next save starts it again.

After a build that failed, each save asks for a build, until one works.
