/**
 * Screenshot capture for the golden browser run, written into the CP14 evidence pack.
 *
 * The golden run is a receipt, and a receipt a reviewer cannot look at is only a claim. This module
 * writes one PNG per page at each of the two viewports the card names, into
 * `docs/evidence/i5/cp14/screens/`, plus a manifest listing every image with the page, the address
 * and the viewport it was taken at.
 *
 * **Only when asked.** A capture on every ordinary `npm run test:e2e` would churn committed binary
 * evidence on a run nobody asked to record, so the write happens only when `E2E_CAPTURE=1`. The
 * caller decides that: `captureRequested()` reads the flag and the suite skips the writes without
 * skipping the measurements, so the layout proof still runs on a normal invocation.
 *
 * **Bytes, not evidence of behaviour.** A screenshot proves what a reader saw at one viewport; every
 * behavioural claim in the receipt comes from an assertion, never from a pixel. Nothing here
 * compares images between runs, which would fail on a font or antialiasing change and prove nothing
 * about the contract.
 *
 * **No Node types in the application build.** The web workspace's `tsconfig` types the browser build
 * only, so `@types/node` is absent and a `node:` import would break `npm run build`. The two modules
 * are therefore loaded by name at run time and narrowed to the members this file calls, which is the
 * same technique `fixtures/api-server.ts` uses.
 */

/** The Node globals this module reads, declared because the application types carry no Node ambient. */
declare const process: {
  readonly env: Record<string, string | undefined>;
  readonly cwd: () => string;
};

/** The subset of `node:fs/promises` this module calls. */
type FileSystemPromises = {
  /** Creates a directory, including its parents, when `recursive` is set. */
  mkdir(path: string, options: { readonly recursive: boolean }): Promise<void>;
  /** Reports whether a path exists and is reachable. */
  access(path: string): Promise<void>;
  /** Reads one file's metadata, of which only the byte size is used. */
  stat(path: string): Promise<{ readonly size: number }>;
  /** Writes UTF-8 text, replacing any file at that path. */
  writeFile(path: string, data: string, encoding: "utf8"): Promise<void>;
};

/** The subset of `node:path` this module calls. */
type PathModule = {
  /** Joins path segments with the platform separator. */
  join(...parts: readonly string[]): string;
  /** Resolves segments against the working directory. */
  resolve(...parts: readonly string[]): string;
  /** Returns the parent of a path. */
  dirname(path: string): string;
};

/** One viewport a page is captured at. */
export type CaptureViewport = {
  /** Label written into the file name and the manifest, for example `375x812`. */
  readonly label: string;
  /** Viewport width in CSS pixels. */
  readonly width: number;
  /** Viewport height in CSS pixels. */
  readonly height: number;
};

/** One page the golden run captures. */
export type CapturePage = {
  /** Short ASCII slug used in the file name. */
  readonly slug: string;
  /** Address the page answers at when it is captured. */
  readonly path: string;
};

/** One written image, as the manifest records it. */
export type CaptureEntry = {
  /** Slug of the page the image shows. */
  readonly page: string;
  /** Address the page answered at. */
  readonly path: string;
  /** Viewport label, `widthxheight`. */
  readonly viewport: string;
  /** File name below the screens directory. */
  readonly file: string;
  /** Size of the written PNG in bytes. */
  readonly bytes: number;
};

/** The viewport every phone capture is taken at: a small phone in portrait. */
export const PHONE_CAPTURE: CaptureViewport = { label: "375x812", width: 375, height: 812 };

/** The viewport every desktop capture is taken at: the card's 1280 by 800. */
export const DESKTOP_CAPTURE: CaptureViewport = { label: "1280x800", width: 1280, height: 800 };

/** Both viewports, phone first, which is the order the manifest lists them in. */
export const CAPTURE_VIEWPORTS: readonly CaptureViewport[] = [PHONE_CAPTURE, DESKTOP_CAPTURE];

/** Largest PNG the card accepts for one image, in bytes. */
export const MAX_SCREENSHOT_BYTES = 200 * 1024;

/** The environment variable that turns the writes on. */
export const CAPTURE_ENV_VAR = "E2E_CAPTURE";

/** Path segments of the screens directory, below the repository root. */
const SCREENSHOT_PARTS = ["docs", "evidence", "i5", "cp14", "screens"] as const;

/** Segments that identify the repository root by walking up from the working directory. */
const ROOT_MARKER = ["docs", "evidence", "i5", "cp14"] as const;

/** Name of the manifest file inside the screens directory. */
const MANIFEST_FILE = "manifest.json";

/**
 * Reports whether this run was asked to write screenshots.
 * @returns True when `E2E_CAPTURE` holds the documented `1`.
 */
export function captureRequested(): boolean {
  return process.env[CAPTURE_ENV_VAR] === "1";
}

/**
 * Loads the two Node modules the writes need, by name.
 * @returns The narrowed module facades.
 */
async function loadNodeModules(): Promise<{ fs: FileSystemPromises; path: PathModule }> {
  const fs = (await import("node:fs/promises" as string)) as unknown as FileSystemPromises;
  const path = (await import("node:path" as string)) as unknown as PathModule;
  return { fs, path };
}

/**
 * Reports whether a directory is reachable.
 * @param fs The promise-based filesystem facade.
 * @param path Absolute path to test.
 * @returns True when the path exists and may be read, false for every other answer.
 */
async function exists(fs: FileSystemPromises, path: string): Promise<boolean> {
  try {
    await fs.access(path);
    return true;
  } catch {
    return false;
  }
}

/**
 * Finds the repository root by walking up from the working directory.
 *
 * Playwright's working directory is the config's directory when the suite is started through
 * `npm run test:e2e`, and the repository root when it is started with `npx playwright test` from
 * there. The anchor is the evidence directory itself rather than `package.json`, because that is
 * what the writes resolve below, so a wrong anchor fails with a named error instead of writing
 * images somewhere nobody will look.
 * @returns Absolute path of the repository root.
 * @throws Error If no ancestor holds the CP14 evidence directory.
 */
async function repositoryRoot(): Promise<string> {
  const { fs, path } = await loadNodeModules();
  let current = path.resolve(process.cwd());
  for (let depth = 0; depth < 8; depth += 1) {
    if (await exists(fs, path.join(current, ...ROOT_MARKER))) {
      return current;
    }
    const parent = path.dirname(current);
    if (parent === current) {
      break;
    }
    current = parent;
  }
  throw new Error(
    `No ${ROOT_MARKER.join("/")} directory was found above ${path.resolve(process.cwd())}; ` +
      "the golden run must be started inside the repository.",
  );
}

/**
 * Resolves and creates the screens directory the captures are written into.
 * @returns Absolute path of the directory.
 */
export async function screenshotsDirectory(): Promise<string> {
  const { fs, path } = await loadNodeModules();
  const directory = path.join(await repositoryRoot(), ...SCREENSHOT_PARTS);
  await fs.mkdir(directory, { recursive: true });
  return directory;
}

/**
 * Captures one page at one viewport and reports the image it wrote.
 *
 * The image is viewport-sized rather than full-page. A full-height capture of the data page was
 * measured at 330 KB, which the card's 200 KB limit refuses, and the card asks for one image per
 * page at 375 by 812 and 1280 by 800, which is the viewport. The caret is hidden and the scale is
 * the CSS scale, so the file is one device-independent pixel per CSS pixel and its bytes stay well
 * below the limit.
 * @param page The browser page to capture, already at the viewport's size.
 * @param target The page being captured, used for the file name and the manifest.
 * @param viewport The viewport the browser is currently sized to.
 * @param directory Absolute path of the screens directory.
 * @returns The manifest entry for the written image.
 */
export async function capturePage(
  page: import("@playwright/test").Page,
  target: CapturePage,
  viewport: CaptureViewport,
  directory: string,
): Promise<CaptureEntry> {
  const { fs, path } = await loadNodeModules();
  const file = `golden-${target.slug}-${viewport.label}.png`;
  const absolute = path.join(directory, file);
  await page.screenshot({ path: absolute, type: "png", caret: "hide", scale: "css" });
  const stats = await fs.stat(absolute);
  return {
    page: target.slug,
    path: target.path,
    viewport: viewport.label,
    file,
    bytes: stats.size,
  };
}

/**
 * Writes the manifest that names every image this run produced.
 *
 * The entries are sorted by page then viewport, so two runs of the same suite write byte-identical
 * manifests and the diff shows only images that actually changed.
 * @param directory Absolute path of the screens directory.
 * @param entries The images written, in capture order.
 * @returns The manifest's absolute path.
 */
export async function writeManifest(
  directory: string,
  entries: readonly CaptureEntry[],
): Promise<string> {
  const { fs, path } = await loadNodeModules();
  const sorted = [...entries].sort((left, right) =>
    left.page === right.page
      ? left.viewport.localeCompare(right.viewport)
      : left.page.localeCompare(right.page),
  );
  const document = {
    schema_version: 1,
    captured_by: "frontend/tests/e2e/i5-golden.spec.ts",
    capture_flag: `${CAPTURE_ENV_VAR}=1`,
    viewports: CAPTURE_VIEWPORTS.map((viewport) => ({
      label: viewport.label,
      width: viewport.width,
      height: viewport.height,
    })),
    image_count: sorted.length,
    largest_bytes: sorted.reduce((largest, entry) => Math.max(largest, entry.bytes), 0),
    screenshots: sorted,
  };
  const absolute = path.join(directory, MANIFEST_FILE);
  await fs.writeFile(absolute, `${JSON.stringify(document, null, 2)}\n`, "utf8");
  return absolute;
}
