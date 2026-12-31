import { afterEach, expect, test } from "bun:test";
import { existsSync } from "node:fs";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { standInsFolder } from "../../npm/index.js";

const ROOT = join(import.meta.dir, "../..");

const folders: string[] = [];

/** Runs a build command with `requests` builds, and gives its answers. */
const runCommand = async (body: string, requests = 1, files: Record<string, string> = {}) => {
  const folder = await mkdtemp(join(tmpdir(), "freebox-preview-"));

  folders.push(folder);
  await Promise.all(Object.entries(files).map(([name, text]) => writeFile(join(folder, name), text)));
  await writeFile(
    join(folder, "build.ts"),
    `import { serveBuilds } from ${JSON.stringify(join(ROOT, "npm/index.ts"))};\n` +
      `import { context } from ${JSON.stringify(Bun.resolveSync("esbuild", ROOT))};\n${body}`,
  );

  const command = Bun.spawn(["bun", "build.ts"], {
    cwd: folder,
    stdin: new Blob(["build\n".repeat(requests)]),
    stderr: "pipe",
    windowsHide: true,
  });
  const output = await new Response(command.stdout).text();

  expect(await command.exited).toBe(0);

  return output
    .trim()
    .split("\n")
    .map((line) => JSON.parse(line));
};

afterEach(async () => {
  await Promise.all(folders.splice(0).map((folder) => rm(folder, { recursive: true, force: true })));
});

test("the folder of the stand-ins has the fbx modules", () => {
  expect(existsSync(join(standInsFolder, "fbx/application/qmldir"))).toBe(true);
});

test("one program answers all the builds", async () => {
  const answers = await runCommand("let count = 0;\nawait serveBuilds(() => `out${++count}`);", 2);

  expect(answers).toEqual([
    { ok: true, folder: "out1" },
    { ok: true, folder: "out2" },
  ]);
});

test("an error of esbuild has its place, and the next build still comes", async () => {
  const answers = await runCommand(
    `const bundler = await context({ entryPoints: ["main.js"], logLevel: "silent", outdir: "out" });
await serveBuilds(async () => {
  await bundler.rebuild();
  return "out";
});`,
    2,
    { "main.js": "const a = 1;\nconst b = ;\n" },
  );

  const answer = { ok: false, problem: { message: 'Unexpected ";"', file: "main.js", line: 2, column: 11 } };

  expect(answers).toEqual([answer, answer]);
});

test("an error of Babel in a plugin of esbuild has the place in the source", async () => {
  const answers = await runCommand(
    `const plugin = {
  name: "babel",
  setup: (build) => build.onLoad({ filter: /./ }, () => {
    throw new Error("C:/app/Page.tsx: Unexpected token (3:4)\\n\\n  1 | code");
  }),
};
const bundler = await context({ entryPoints: ["main.js"], logLevel: "silent", outdir: "out", plugins: [plugin] });
await serveBuilds(async () => {
  await bundler.rebuild();
  return "out";
});`,
    1,
    { "main.js": "" },
  );

  expect(answers).toEqual([
    { ok: false, problem: { message: "Unexpected token", file: "C:/app/Page.tsx", line: 3, column: 5 } },
  ]);
});

test("another error has only its message", async () => {
  expect(await runCommand('await serveBuilds(() => { throw new Error("No words: (none)"); });')).toEqual([
    { ok: false, problem: { message: "No words: (none)" } },
  ]);
});
