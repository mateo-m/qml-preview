import { createInterface } from "node:readline";
import { fileURLToPath } from "node:url";

/** The folder with the `fbx` modules, for `qml -I` and `qmltestrunner -import`. */
export const standInsFolder = fileURLToPath(new URL("../src/freebox_preview/stand_ins", import.meta.url));

export type Problem = {
  message: string;
  file?: string;
  /** Counts from 1. */
  line?: number;
  /** Counts from 1. */
  column?: number;
};

type EsbuildError = {
  text: string;
  location: { file: string; line: number; column: number } | null;
};

const getEsbuildError = (error: Error) => {
  if (!("errors" in error) || !Array.isArray(error.errors)) return undefined;

  const [first] = error.errors as EsbuildError[];

  return typeof first?.text === "string" ? first : undefined;
};

/** Babel writes its place in the message, and an esbuild plugin passes only that message on. */
const readBabelMessage = (text: string): Problem | undefined => {
  const [, file, message, line, column] = text.match(/^(.+?\.\w+): (.+) \((\d+):(\d+)\)/) ?? [];

  if (!file || !message) return undefined;

  return { file, message, line: Number(line), column: Number(column) + 1 };
};

const getProblem = (error: unknown): Problem => {
  if (!(error instanceof Error)) return { message: String(error) };

  const failure = getEsbuildError(error);
  const text = failure?.text ?? error.message;
  const problem = readBabelMessage(text);

  if (problem) return problem;

  if (!failure?.location) return { message: text };

  const { file, line, column } = failure.location;

  return { message: text, file, line, column: column + 1 };
};

/**
 * Serves the builds that `freebox-preview` asks for. `build` gives the folder with its result.
 * An error that it throws goes to the preview, with the place that esbuild or Babel gives.
 */
export const serveBuilds = async (build: () => string | Promise<string>) => {
  for await (const _ of createInterface({ input: process.stdin })) {
    try {
      const folder = await build();

      console.log(JSON.stringify({ ok: true, folder }));
    } catch (error) {
      console.log(JSON.stringify({ ok: false, problem: getProblem(error) }));
    }
  }

  // A bundler that stays warm keeps the program open.
  process.exit();
};
