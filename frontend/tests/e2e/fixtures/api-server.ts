/**
 * Starts and stops the real Roleward API for one Playwright suite.
 *
 * The I2–I4 browser journey is proven against the mounted application, not against route stubs, so
 * the suite owns the server rather than the Playwright configuration: a temporary directory holds
 * a migrated SQLite database and a storage path, `uv run alembic upgrade head` builds the schema
 * (the application never migrates on start), and `uv run python -m roleward.api` serves the fixture
 * mode on the loopback address the Vite proxy targets. The directory and the process are removed on
 * teardown even when a test failed, because the next run must start from nothing.
 *
 * Two rules keep the run honest and offline apart from loopback.
 *
 * **No provider and no key.** The process environment forces, over any inherited value,
 * `ROLEWARD_ENV=dev`, `ROLEWARD_LLM_MODE=fixture`, `ROLEWARD_SEARCH_MODE=fixture`,
 * `ROLEWARD_TELEMETRY_MODE=off` and `ROLEWARD_ANALYSIS_WORKER_ENABLED=1`. Fixture mode opens no
 * socket to a model, a search provider or a telemetry sink, so the suite passes with no key present
 * and this module never reads one. The worker flag is forced for this suite alone: the additive
 * review route only completes while its queued executor runs, and the product default stays off, so
 * no other environment gains an executor. The inherited environment is passed through unchanged
 * apart from those five forced values and the two paths below; nothing here copies a `.env` file or
 * prints a configured value.
 *
 * **Never a foreign server.** The port belongs to this suite. A listener already answering the
 * loopback address is reported as a clear failure instead of reused: a stale server from another
 * checkout would answer with another database, and a journey that ran against it would prove
 * nothing about the tree under test.
 *
 * The Node modules are loaded by name at run time and narrowed to the members this file calls.
 * The application's `tsconfig` types the browser build only, so `@types/node` is absent and a
 * `node:` import would fail `npm run build`; declaring the tiny surface here keeps the application
 * types untouched, which is how `i1-journey.spec.ts` declares `Buffer`.
 */

/** The one Node global this module reads, declared because the application types carry no Node ambient. */
declare const process: {
  readonly env: Record<string, string | undefined>;
  readonly platform: string;
};

/** Loopback address the API binds and the Vite proxy targets. */
const HOST = "127.0.0.1";

/** Port the Vite proxy targets; the suite fails rather than reuse a foreign listener on it. */
const PORT = 8000;

/** Origin every request in this module uses. */
const BASE_URL = `http://${HOST}:${String(PORT)}`;

/** Largest time to wait for the API to answer `/healthz`, in milliseconds. */
const READY_TIMEOUT_MS = 90_000;

/** Time one readiness request may take before it is abandoned, in milliseconds. */
const READY_REQUEST_TIMEOUT_MS = 2_000;

/** How long the loop waits between readiness requests, in milliseconds. */
const READY_POLL_INTERVAL_MS = 250;

/** Longest one `uv` command may take, in milliseconds; the first run may resolve the environment. */
const COMMAND_TIMEOUT_MS = 90_000;

/** Environment values forced over the inherited environment for every child process. */
const FORCED_ENVIRONMENT = {
  ROLEWARD_ENV: "dev",
  ROLEWARD_LLM_MODE: "fixture",
  ROLEWARD_SEARCH_MODE: "fixture",
  ROLEWARD_TELEMETRY_MODE: "off",
  // The mounted application starts the journey's durable review, and that additive route is only
  // completable while its queued executor runs. The product default stays off; only this suite's
  // process is given an executor, so nothing else in the repository gains one.
  ROLEWARD_ANALYSIS_WORKER_ENABLED: "1",
} as const;

/** A readable stream of a spawned process, narrowed to the one event this module listens for. */
interface OutputStream {
  on(event: "data", listener: (chunk: { toString(): string }) => void): void;
}

/** A spawned child process, narrowed to the members this module calls. */
interface SpawnedProcess {
  readonly pid: number | undefined;
  /** Exit code the process reported, or null while it still runs. */
  readonly exitCode: number | null;
  readonly stdout: OutputStream | null;
  readonly stderr: OutputStream | null;
  on(event: "exit", listener: (code: number | null) => void): void;
  on(event: "error", listener: (error: { readonly message: string }) => void): void;
  kill(signal?: string): boolean;
}

/** Module facade of `node:child_process`. */
interface ChildProcessModule {
  spawn(
    command: string,
    args: readonly string[],
    options: {
      readonly cwd: string;
      readonly env: Record<string, string | undefined>;
      readonly stdio: readonly string[];
      readonly windowsHide: boolean;
    },
  ): SpawnedProcess;
}

/** Options accepted by `fs.rm`, narrowed to the ones this module passes. */
type RemoveOptions = {
  readonly recursive: boolean;
  readonly force: boolean;
  readonly maxRetries: number;
  readonly retryDelay: number;
};

/** Module facade of `node:fs/promises`. */
interface FileSystemPromises {
  access(path: string): Promise<void>;
  mkdtemp(prefix: string): Promise<string>;
  mkdir(path: string, options: { readonly recursive: boolean }): Promise<void>;
  readFile(path: string, encoding: "utf8"): Promise<string>;
  rm(path: string, options: RemoveOptions): Promise<void>;
}

/** Module facade of `node:os`. */
interface OsModule {
  tmpdir(): string;
  homedir(): string;
}

/** Node modules one start needs, loaded once per suite. */
type NodeModules = {
  readonly fs: FileSystemPromises;
  readonly os: OsModule;
  readonly childProcess: ChildProcessModule;
};

/** One running API process and the temporary directory it serves from. */
export type ApiServer = {
  /** Origin the API answers on, which the Vite proxy reaches from the browser. */
  readonly baseUrl: string;
  /** Temporary directory holding the database and the storage path. */
  readonly directory: string;
  /** Path of the migrated SQLite database the process serves. */
  readonly databasePath: string;
  /** Path of the storage directory the process writes under. */
  readonly storagePath: string;
  /** Kills the process and removes the directory; safe to call more than once. */
  stop(): Promise<void>;
};

/** One completed command's exit status and output. */
type CommandResult = {
  /** Exit code the process reported, or null when it was killed by a signal. */
  readonly code: number | null;
  /** Standard error the command wrote, trimmed for a failure message. */
  readonly stderr: string;
};

/**
 * Loads the three Node modules this file uses by name, so no `node:` literal reaches the type checker.
 * @returns The narrowed module facades.
 */
async function loadNodeModules(): Promise<NodeModules> {
  const fs = (await import("node:fs/promises" as string)) as unknown as FileSystemPromises;
  const os = (await import("node:os" as string)) as unknown as OsModule;
  const childProcess = (await import("node:child_process" as string)) as unknown as ChildProcessModule;
  return { fs, os, childProcess };
}

/**
 * Builds the environment every child process receives.
 *
 * The inherited environment is passed through so `uv` and Python find their own configuration, and
 * the five forced values plus the two paths are written last, so an inherited value can never turn a
 * fixture-mode suite into a live one or point it at another database.
 * @param databasePath Migrated database the API serves and the migration writes.
 * @param storagePath Directory the API writes generated artefacts under.
 * @returns The environment object a spawn call accepts.
 */
function childEnvironment(
  databasePath: string,
  storagePath: string,
): Record<string, string | undefined> {
  return {
    ...process.env,
    ...FORCED_ENVIRONMENT,
    ROLEWARD_DB_PATH: databasePath,
    ROLEWARD_STORAGE_PATH: storagePath,
  };
}

/**
 * Joins path parts with the platform separator.
 *
 * Windows accepts forward slashes in most filesystem calls but not in every executable lookup, so a
 * path handed to `spawn` is built with the separator the platform expects.
 * @param parts Path parts to join; trailing separators are trimmed from each.
 * @returns The joined path.
 */
function joinPath(...parts: readonly string[]): string {
  const separator = process.platform === "win32" ? "\\" : "/";
  return parts
    .map((part) => part.replace(separator === "\\" ? /[\\/]+$/u : /\/+$/u, ""))
    .filter((part) => part !== "")
    .join(separator);
}

/**
 * Finds the backend project by walking up from a file inside the repository.
 *
 * Playwright's `rootDir` is the test directory, not the workspace root, so every anchor it offers
 * sits inside `tests/e2e`; the repository is found by the project it contains instead. The walk
 * proves the project exists by its `pyproject.toml`, so a wrong anchor fails with a clear message
 * rather than as an ENOENT on the first child process.
 * @param modules Node facades one lookup needs.
 * @param fromFile Absolute path of a file inside the repository, typically the suite's own file.
 * @returns The backend project's absolute path.
 * @throws Error If no ancestor holds a `backend/pyproject.toml`.
 */
async function findBackendDirectory(modules: NodeModules, fromFile: string): Promise<string> {
  const separator = process.platform === "win32" ? "\\" : "/";
  // A caller may hand a path written with either separator, so the walk normalises first.
  let current =
    process.platform === "win32"
      ? fromFile.replaceAll("/", "\\").replace(/[\\]+$/u, "")
      : fromFile.replace(/[\\/]+$/u, "");
  for (let depth = 0; depth < 10; depth += 1) {
    const cut = current.lastIndexOf(separator);
    if (cut === -1) {
      break;
    }
    current = current.slice(0, cut);
    const candidate = joinPath(current, "backend");
    if (await pathIsReadable(modules, joinPath(candidate, "pyproject.toml"))) {
      return candidate;
    }
  }
  throw new Error(
    `No backend/pyproject.toml was found above ${fromFile}; the suite must run inside the repository.`,
  );
}

/**
 * Reports whether an HTTP server already answers this suite's loopback address.
 *
 * Any response, including a failure status, means a listener owns the port; only a refused
 * connection means it is free. The check runs before this suite starts a process so a stale server is
 * named instead of quietly answering.
 * @returns True when the port is taken, false when nothing listens there.
 */
async function isPortTaken(): Promise<boolean> {
  try {
    await fetch(`${BASE_URL}/healthz`, { signal: AbortSignal.timeout(READY_REQUEST_TIMEOUT_MS) });
    return true;
  } catch {
    return false;
  }
}

/**
 * Reports whether a path exists and is readable by this process.
 * @param modules Node facades one check needs.
 * @param path Absolute path to test.
 * @returns True when the path exists and is readable, false for every other answer.
 */
async function pathIsReadable(modules: NodeModules, path: string): Promise<boolean> {
  try {
    await modules.fs.access(path);
    return true;
  } catch {
    return false;
  }
}

/**
 * Resolves the `uv` executable this suite starts.
 *
 * A Playwright worker does not inherit the developer's shell `PATH` faithfully, so a bare `uv` can
 * fail with ENOENT on a machine where `uv` is installed and works from a terminal. The lookup tries
 * the inherited `PATH`, then the locations the standalone installer and `cargo install` use, so the
 * suite runs the documented `uv` commands without depending on one shell's environment.
 * @param modules Node facades one lookup needs.
 * @returns The path of the executable, or the bare name when nothing else was found.
 * @throws Error If no candidate exists, naming what to install.
 */
async function resolveUv(modules: NodeModules): Promise<string> {
  const executable = process.platform === "win32" ? "uv.exe" : "uv";
  const pathEntries = (process.env.PATH ?? "").split(process.platform === "win32" ? ";" : ":");
  const candidates = [
    ...pathEntries.filter((entry) => entry !== "").map((entry) => joinPath(entry, executable)),
    joinPath(modules.os.homedir(), ".local", "bin", executable),
    joinPath(modules.os.homedir(), ".cargo", "bin", executable),
  ];
  for (const candidate of candidates) {
    if (await pathIsReadable(modules, candidate)) {
      return candidate;
    }
  }
  throw new Error(
    `The \`uv\` executable was not found on PATH (${String(pathEntries.length)} entries), in ` +
      `${modules.os.homedir()}/.local/bin or in ${modules.os.homedir()}/.cargo/bin. Install ` +
      "uv, or add it to PATH, then re-run the suite.",
  );
}

/**
 * Runs one command and waits for its exit, collecting both streams this file may report.
 *
 * A spawn failure is reported as its own refusal rather than as a slow command, and a command that
 * outlives its budget is killed before its output is thrown, so a hung child cannot outlive the
 * failure it caused.
 * @param modules Node facades one command needs.
 * @param command Executable to start.
 * @param args Arguments passed unchanged.
 * @param cwd Working directory of the command.
 * @param env Environment the command receives.
 * @returns The exit code and trimmed output streams.
 * @throws Error If the command cannot be started or has not exited within `COMMAND_TIMEOUT_MS`.
 */
async function runCommand(
  modules: NodeModules,
  command: string,
  args: readonly string[],
  cwd: string,
  env: Record<string, string | undefined>,
): Promise<CommandResult> {
  const child = modules.childProcess.spawn(command, args, {
    cwd,
    env,
    stdio: ["ignore", "pipe", "pipe"],
    windowsHide: true,
  });
  let stdout = "";
  let stderr = "";
  let spawnError: string | null = null;
  child.stdout?.on("data", (chunk) => {
    stdout += chunk.toString();
  });
  child.stderr?.on("data", (chunk) => {
    stderr += chunk.toString();
  });
  const exit = new Promise<number | null>((resolve) => {
    child.on("exit", (code) => {
      resolve(code);
    });
    // A process this machine refused to start emits no exit event, so the refusal settles the wait
    // at once instead of holding it until the command budget expires.
    child.on("error", (error) => {
      spawnError = error.message;
      resolve(null);
    });
  });
  const timeout = new Promise<"timeout">((resolve) => {
    setTimeout(() => {
      resolve("timeout");
    }, COMMAND_TIMEOUT_MS);
  });
  const settled = await Promise.race([exit, timeout]);
  if (spawnError !== null) {
    throw new Error(`${command} could not be started: ${spawnError}`);
  }
  if (settled === "timeout") {
    child.kill();
    throw new Error(
      `${command} ${args.join(" ")} did not finish within ${String(COMMAND_TIMEOUT_MS)} ms` +
        (stdout.trim() === "" ? "" : `; stdout said: ${stdout.trim()}`) +
        (stderr.trim() === "" ? "" : `; stderr said: ${stderr.trim()}`),
    );
  }
  return { code: settled, stderr: stderr.trim() };
}

/**
 * Kills one process tree.
 *
 * `uv` starts Python as a child, so terminating only the `uv` process could leave the server holding
 * the port and the database. On Windows the tree is killed with `taskkill /T /F`; elsewhere the
 * child's own signal is enough, because `uv` execs into the interpreter on POSIX.
 * @param modules Node facades one kill needs.
 * @param child Process to terminate.
 */
async function killProcessTree(modules: NodeModules, child: SpawnedProcess): Promise<void> {
  const pid = child.pid;
  if (pid === undefined) {
    return;
  }
  if (process.platform === "win32") {
    await runCommand(modules, "taskkill", ["/pid", String(pid), "/T", "/F"], ".", process.env);
    return;
  }
  child.kill("SIGTERM");
}

/**
 * Waits until the API answers `/healthz`, or fails with what the process said.
 *
 * The wait is bounded and names the process output on failure, so a startup error is read from the
 * test instead of timing out silently.
 * @param child The spawned API process, monitored for an early exit.
 * @param output Reads the standard output captured so far.
 * @param stderr Reads the standard error captured so far.
 * @throws Error If the process exited before answering, or the wait timed out.
 */
async function waitForHealthz(
  child: SpawnedProcess,
  output: () => string,
  stderr: () => string,
): Promise<void> {
  const deadline = Date.now() + READY_TIMEOUT_MS;
  while (Date.now() < deadline) {
    if (output().includes("Traceback")) {
      // A traceback is a startup refusal, not a slow start; report it at once.
      throw new Error(`The API refused to start: ${stderr().trim()}`);
    }
    if (child.exitCode !== null && child.exitCode !== 0) {
      throw new Error(
        `The API exited with code ${String(child.exitCode)} before answering /healthz.` +
          (stderr() === "" ? "" : `\nstderr: ${stderr().trim()}`),
      );
    }
    try {
      const response = await fetch(`${BASE_URL}/healthz`, {
        signal: AbortSignal.timeout(READY_REQUEST_TIMEOUT_MS),
      });
      if (response.ok) {
        return;
      }
    } catch {
      // A refused connection is the expected answer while the process is still starting.
    }
    await new Promise((resolve) => {
      setTimeout(resolve, READY_POLL_INTERVAL_MS);
    });
  }
  throw new Error(
    `The API did not answer /healthz within ${String(READY_TIMEOUT_MS)} ms.` +
      (output() === "" ? "" : `\nstdout: ${output().trim()}`) +
      (stderr() === "" ? "" : `\nstderr: ${stderr().trim()}`),
  );
}

/**
 * Starts one API process from a temporary, migrated database.
 *
 * The steps run in order and each failure removes what the earlier steps created: a temporary
 * directory, a migrated database, then the process. A failure before the server answers leaves
 * nothing behind for the next run, and a failure message names the command that failed.
 * @param fromFile Absolute path of the suite's own file, from which the backend project is found.
 * @returns The running server with its paths and a teardown that kills the process and removes the directory.
 * @throws Error If the port is taken, a command fails, or the API never becomes ready.
 */
export async function startApiServer(fromFile: string): Promise<ApiServer> {
  const modules = await loadNodeModules();
  const backendDirectory = await findBackendDirectory(modules, fromFile);
  if (await isPortTaken()) {
    throw new Error(
      `Port ${String(PORT)} is already answering on ${HOST}, and this suite refuses to reuse a ` +
        "server it did not start: another checkout's database would make the journey prove " +
        "nothing. Stop that process and re-run the suite.",
    );
  }

  const directory = await modules.fs.mkdtemp(joinPath(modules.os.tmpdir(), "roleward-i2i4-e2e-"));
  const databasePath = joinPath(directory, "roleward.sqlite3");
  const storagePath = joinPath(directory, "storage");
  const env = childEnvironment(databasePath, storagePath);

  /**
   * Removes the temporary directory with the retries a just-killed process needs.
   *
   * SQLite may still hold the file for a moment after the process is gone, so the removal retries
   * rather than failing the run on a first, transient lock.
   */
  const removeDirectory = async (): Promise<void> => {
    await modules.fs.rm(directory, {
      recursive: true,
      force: true,
      maxRetries: 6,
      retryDelay: 250,
    });
  };

  try {
    await modules.fs.mkdir(storagePath, { recursive: true });
    const uv = await resolveUv(modules);
    const migration = await runCommand(
      modules,
      uv,
      ["run", "alembic", "upgrade", "head"],
      backendDirectory,
      env,
    );
    if (migration.code !== 0) {
      throw new Error(
        `The schema migration failed with exit code ${String(migration.code)}` +
          (migration.stderr === "" ? "." : `: ${migration.stderr}`),
      );
    }

    const child = modules.childProcess.spawn(
      uv,
      ["run", "python", "-m", "roleward.api", "--host", HOST, "--port", String(PORT)],
      { cwd: backendDirectory, env, stdio: ["ignore", "pipe", "pipe"], windowsHide: true },
    );
    let stdout = "";
    let stderr = "";
    child.stdout?.on("data", (chunk) => {
      stdout += chunk.toString();
    });
    child.stderr?.on("data", (chunk) => {
      stderr += chunk.toString();
    });
    let stopped = false;

    /**
     * Stops the server once and removes its directory, however the suite ended.
     */
    const stop = async (): Promise<void> => {
      if (stopped) {
        return;
      }
      stopped = true;
      await killProcessTree(modules, child);
      await removeDirectory();
    };

    try {
      await waitForHealthz(child, () => stdout, () => stderr);
    } catch (error: unknown) {
      await stop();
      throw error;
    }

    return {
      baseUrl: BASE_URL,
      directory,
      databasePath,
      storagePath,
      stop,
    };
  } catch (error: unknown) {
    await removeDirectory();
    throw error;
  }
}

/**
 * Reads the text of one file a test captured, such as a browser download.
 *
 * A download is written to a temporary file Playwright owns, and a test that asserts its content
 * reads it the same way the browser wrote it: as UTF-8 text, with no reinterpretation here.
 * @param path Absolute path of the file to read.
 * @returns The file's text exactly as stored.
 */
export async function readTextFile(path: string): Promise<string> {
  const modules = await loadNodeModules();
  return modules.fs.readFile(path, "utf8");
}
