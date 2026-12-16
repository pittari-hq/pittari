// Edit mode, for local development only: change a piece of text on the page and it is written
// back to the file it came from. The page half is src/lib/editMode.ts; this is the dev server's.
//
// POST /__pittari/edit { old, new, all? } finds `old` in a .ts or .tsx file under src and
// replaces it with `new`. Found once, it is replaced. Found more than once, nothing changes and
// the places are listed (409), unless `all` is set. Tests that quote the same text are kept in
// step. Only the text changes: the file must still parse, or nothing is written.
//
// `apply: "serve"` keeps all of this out of a build.

import fs from "node:fs";
import path from "node:path";
import { transformWithEsbuild, type Plugin } from "vite";

export const EDIT_PATH = "/__pittari/edit";

const LOOPBACK = new Set(["127.0.0.1", "::1", "::ffff:127.0.0.1"]);
const MAX_BYTES = 64 * 1024;
// Shorter than this, text only matches a whole string or a whole element: "No" is inside too many others.
const MIN_PART = 12;
/** Characters that could end a string, open a tag or start an expression. */
const UNSAFE = /[{}<>`\\\n\r]|\$\{/;

export interface EditReply {
  status: number;
  body: { error?: string; count?: number; where?: string[] };
}

const escapeRegExp = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

/** How one character of the page's text may be written in source. */
const WRITTEN: Record<string, string> = {
  "'": "(?:'|&apos;|&#39;|\\\\')",
  '"': '(?:"|&quot;|\\\\")',
  "&": "(?:&amp;|&)",
};

/** `old` as it is written in source: any run of spaces may be a line break in JSX. */
function written(old: string) {
  return old
    .trim()
    .split(/\s+/)
    .map((word) =>
      [...word].map((ch) => WRITTEN[ch] ?? escapeRegExp(ch)).join(""),
    )
    .join("\\s+");
}

interface Match {
  at: number;
  length: number;
  /** All of a string, or all of an element's text. */
  whole: boolean;
  /** A whole string: its spaces at either end are part of the copy. */
  quote?: string;
  /** What stays around the text: a string's quotes, or an element's line breaks. */
  before: string;
  after: string;
}

/**
 * Where `old` is in `text`. Where it is all of a string or all of an element's text, only
 * those places count, so "Share your cards" never matches inside a longer sentence.
 */
export function matches(text: string, old: string): Match[] {
  const body = written(old);
  const whole: Match[] = [];
  for (const m of text.matchAll(
    new RegExp(`(["'\`])[ \\t]*${body}[ \\t]*\\1`, "g"),
  ))
    whole.push({
      at: m.index,
      length: m[0].length,
      whole: true,
      quote: m[1],
      before: m[1],
      after: m[1],
    });
  for (const m of text.matchAll(
    new RegExp(`(?<=[>}])(\\s*)${body}(\\s*)(?=[<{])`, "g"),
  ))
    whole.push({
      at: m.index,
      length: m[0].length,
      whole: true,
      before: m[1],
      after: m[2],
    });
  if (whole.length || old.trim().length < MIN_PART)
    return whole.sort((a, b) => a.at - b.at);
  return [...text.matchAll(new RegExp(body, "g"))].map((m) => ({
    at: m.index,
    length: m[0].length,
    whole: false,
    before: "",
    after: "",
  }));
}

function sourceFiles(dir: string): string[] {
  return fs.readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const file = path.join(dir, entry.name);
    if (entry.isDirectory()) return sourceFiles(file);
    return /\.tsx?$/.test(entry.name) && !entry.name.endsWith(".d.ts")
      ? [file]
      : [];
  });
}

const isTest = (file: string) =>
  /\.test\.tsx?$/.test(file) || file.split(path.sep).includes("test");

const lineOf = (text: string, index: number) =>
  text.slice(0, index).split("\n").length;

async function parses(text: string, file: string) {
  try {
    await transformWithEsbuild(text, file, { sourcemap: false });
    return true;
  } catch {
    return false;
  }
}

/**
 * `text` with every match replaced, written the plainest way that still parses: as typed,
 * or with its quotes escaped when it sits in a string that uses the same quote.
 */
async function replaced(
  text: string,
  file: string,
  found: Match[],
  next: string,
) {
  const ways = [
    (s: string) => s,
    (s: string) => s.replace(/"/g, '\\"'),
    (s: string) => s.replace(/'/g, "\\'"),
    (s: string) => s.replace(/["']/g, "\\$&"),
  ];
  for (const way of ways) {
    let out = "";
    let from = 0;
    for (const m of found) {
      // Inside a string, a space typed at either end is kept. Around an element's text it is layout.
      const copy = way(m.quote ? next : next.trim());
      out += text.slice(from, m.at) + m.before + copy + m.after;
      from = m.at + m.length;
    }
    out += text.slice(from);
    if (await parses(out, file)) return out;
  }
  return null;
}

async function tidy(text: string, file: string) {
  try {
    // Formats the file the way the project does, when prettier is installed here.
    const name = "prettier";
    const prettier = await import(/* @vite-ignore */ name);
    const config = await prettier.resolveConfig(file);
    return await prettier.format(text, { ...config, filepath: file });
  } catch {
    return text;
  }
}

/** Replaces `old` with `next` in the source under `src`. An empty `next` takes the text out. */
export async function save(
  src: string,
  old: string,
  next: string,
  all = false,
): Promise<EditReply & { files?: string[] }> {
  next = next.replace(/\u00a0/g, " ");
  if (!old.trim() || old === next)
    return { status: 400, body: { error: "bad-request" } };
  if (UNSAFE.test(next)) return { status: 422, body: { error: "unsafe" } };

  const found = sourceFiles(src).flatMap((file) => {
    const text = fs.readFileSync(file, "utf8");
    const at = matches(text, old);
    return at.length ? [{ file, text, at }] : [];
  });
  // Where the text is all of a string or an element on some page, a longer sentence
  // elsewhere that happens to contain it is left alone.
  const pages = found.filter((f) => !isTest(f.file));
  const whole = pages.some((f) => f.at.some((m) => m.whole));
  const used = (f: (typeof found)[number]) =>
    whole && !isTest(f.file) ? f.at.filter((m) => m.whole) : f.at;
  const count = pages.reduce((n, f) => n + used(f).length, 0);
  const where = pages.flatMap((f) =>
    used(f).map((m) => `${path.relative(src, f.file)}:${lineOf(f.text, m.at)}`),
  );
  if (count === 0) return { status: 404, body: { error: "not-found" } };
  if (count > 1 && !all)
    return { status: 409, body: { error: "many", count, where } };
  // Text can only be taken out where it is a whole string or a whole element.
  if (!next.trim() && !whole)
    return { status: 422, body: { error: "unsafe", where } };

  const writes: Array<[string, string]> = [];
  for (const f of found) {
    // A test keeps its own wording when the text is taken out.
    if (isTest(f.file) && !next.trim()) continue;
    const at = used(f);
    if (!at.length) continue;
    const out = await replaced(f.text, f.file, at, next);
    // A test that can't take the new text is left for its author. A page that can't, stops the edit.
    if (out === null && isTest(f.file)) continue;
    if (out === null) return { status: 422, body: { error: "unsafe", where } };
    writes.push([f.file, await tidy(out, f.file)]);
  }
  for (const [file, out] of writes) fs.writeFileSync(file, out);
  return { status: 200, body: { count, where }, files: writes.map(([f]) => f) };
}

export function editMode(
  src = path.resolve(import.meta.dirname, "src"),
): Plugin {
  return {
    name: "pittari-edit-mode",
    apply: "serve",
    configureServer(server) {
      server.middlewares.use(EDIT_PATH, (req, res) => {
        const reply = (status: number, body: EditReply["body"]) => {
          res.statusCode = status;
          res.setHeader("Content-Type", "application/json");
          res.setHeader("Cache-Control", "no-store");
          res.end(JSON.stringify(body));
        };
        // Only a page this server served, open on this machine, may write files.
        const origin = req.headers.origin;
        let sameOrigin = false;
        try {
          sameOrigin = !!origin && new URL(origin).host === req.headers.host;
        } catch {
          sameOrigin = false;
        }
        if (
          req.method !== "POST" ||
          !sameOrigin ||
          !LOOPBACK.has(req.socket.remoteAddress ?? "")
        )
          return reply(403, { error: "forbidden" });

        const chunks: Buffer[] = [];
        let size = 0;
        req.on("data", (chunk: Buffer) => {
          size += chunk.length;
          if (size <= MAX_BYTES) chunks.push(chunk);
        });
        req.on("end", async () => {
          if (size > MAX_BYTES) return reply(413, { error: "too-large" });
          try {
            const sent = JSON.parse(Buffer.concat(chunks).toString("utf8")) as {
              old?: unknown;
              new?: unknown;
              all?: unknown;
            };
            if (typeof sent.old !== "string" || typeof sent.new !== "string")
              return reply(400, { error: "bad-request" });
            const { status, body, files } = await save(
              src,
              sent.old,
              sent.new,
              sent.all === true,
            );
            // So the reload that follows gets the new text, without waiting on the file watcher.
            for (const file of files ?? [])
              server.moduleGraph?.onFileChange(file);
            reply(status, body);
          } catch (err) {
            reply(500, { error: String(err) });
          }
        });
      });
    },
  };
}
