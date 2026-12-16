// @vitest-environment node
// Outside src/, like the plugin it tests: both use Node's own modules, which the app's
// type-check leaves alone.
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { EventEmitter } from "node:events";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { editMode, save } from "./editMode";
import { changes } from "./src/lib/editMode";

describe("edit mode (`/__pittari/edit`)", () => {
  let src: string;
  const write = (name: string, text: string) => {
    fs.mkdirSync(path.dirname(path.join(src, name)), { recursive: true });
    fs.writeFileSync(path.join(src, name), text);
  };
  const read = (name: string) => fs.readFileSync(path.join(src, name), "utf8");

  beforeEach(() => {
    src = fs.mkdtempSync(path.join(os.tmpdir(), "edit-mode-"));
    write(
      "pages/Page.tsx",
      [
        'const STEPS = [{ title: "Share your cards", line: "Only the cards are uploaded." }];',
        "export function Page() {",
        "  return (",
        "    <main>",
        "      <p>",
        "        The CLI asks before it sends anything, and you&apos;re free to",
        '        say no. It{" "}',
        "        <b>never</b> uploads code.",
        "      </p>",
        "      <button>Delete</button>",
        '      <button aria-label="Delete card">Delete card now</button>',
        "      <span>{STEPS[0].title}</span>",
        "    </main>",
        "  );",
        "}",
        "",
      ].join("\n"),
    );
    write(
      "test/page.test.tsx",
      'expect(screen.getByText("Share your cards")).toBeTruthy();\n',
    );
  });
  afterEach(() => fs.rmSync(src, { recursive: true, force: true }));

  it("changes a piece of text where it stands, and the test that quotes it", async () => {
    const reply = await save(src, "Share your cards", "Share a card");
    expect(reply.status).toBe(200);
    expect(reply.body.where).toEqual(["pages/Page.tsx:1"]);
    expect(read("pages/Page.tsx")).toContain('title: "Share a card"');
    expect(read("pages/Page.tsx")).toContain("Only the cards are uploaded.");
    expect(read("test/page.test.tsx")).toContain('getByText("Share a card")');
  });

  it("finds text that wraps over lines or is written with an entity", async () => {
    const reply = await save(
      src,
      "The CLI asks before it sends anything, and you're free to say no. It ",
      "The CLI asks first. It ",
    );
    expect(reply.status).toBe(200);
    expect(read("pages/Page.tsx")).toContain('The CLI asks first. It{" "}');
    expect(read("pages/Page.tsx")).toContain("<b>never</b> uploads code.");
  });

  it("takes quotes and apostrophes, wherever the text sits", async () => {
    expect(
      (
        await save(
          src,
          "Only the cards are uploaded.",
          `Your code isn't "sent".`,
        )
      ).status,
    ).toBe(200);
    expect(read("pages/Page.tsx")).toContain(
      String.raw`line: "Your code isn't \"sent\"."`,
    );
    expect(
      (await save(src, "uploads code.", `uploads "code". Don't worry.`)).status,
    ).toBe(200);
    expect(read("pages/Page.tsx")).toContain(`uploads "code". Don't worry.`);
  });

  it("refuses text that could break the file, and writes nothing", async () => {
    const before = read("pages/Page.tsx");
    for (const bad of ["Share {cards}", "Share <b>", "Share `x`", "a\\b"]) {
      expect((await save(src, "Share your cards", bad)).status).toBe(422);
    }
    expect((await save(src, "   ", "Share a card")).status).toBe(400);
    expect(read("pages/Page.tsx")).toBe(before);
  });

  it("asks before changing text that is in more than one place", async () => {
    write("pages/Other.tsx", 'export const title = "Share your cards";\n');
    const reply = await save(src, "Share your cards", "Share a card");
    expect(reply.status).toBe(409);
    expect(reply.body).toMatchObject({ count: 2 });
    expect(read("pages/Other.tsx")).toContain("Share your cards");

    expect(
      (await save(src, "Share your cards", "Share a card", true)).status,
    ).toBe(200);
    expect(read("pages/Other.tsx")).toContain('"Share a card"');
    expect(read("pages/Page.tsx")).toContain('"Share a card"');
  });

  it("only matches a short piece of text when it is all there is", async () => {
    // "Delete" is also inside "Delete card" and "Delete card now".
    expect((await save(src, "Delete", "Remove")).status).toBe(200);
    expect(read("pages/Page.tsx")).toContain("<button>Remove</button>");
    expect(read("pages/Page.tsx")).toContain('aria-label="Delete card"');
    expect(read("pages/Page.tsx")).toContain("Delete card now");
  });

  it("leaves a longer sentence alone when the text is a whole string somewhere", async () => {
    write(
      "pages/Other.tsx",
      'export const note = "Share your cards with anyone you like.";\n',
    );
    expect((await save(src, "Share your cards", "Share a card")).status).toBe(
      200,
    );
    expect(read("pages/Page.tsx")).toContain('title: "Share a card"');
    expect(read("pages/Other.tsx")).toContain("Share your cards with anyone");
  });

  it("keeps a space typed at the end of a string, and takes text out of one", async () => {
    expect(
      (
        await save(
          src,
          "Only the cards are uploaded.",
          " Only cards are sent. ",
        )
      ).status,
    ).toBe(200);
    expect(read("pages/Page.tsx")).toContain('line: " Only cards are sent. "');
    // Adding or dropping only the space is a change too.
    expect(
      (await save(src, " Only cards are sent. ", "Only cards are sent."))
        .status,
    ).toBe(200);
    expect(read("pages/Page.tsx")).toContain('line: "Only cards are sent."');

    expect((await save(src, "Share your cards", "")).status).toBe(200);
    expect(read("pages/Page.tsx")).toContain('title: ""');
    // The test that quoted it keeps its wording, for its author to see fail.
    expect(read("test/page.test.tsx")).toContain("Share your cards");
    // Part of a longer run of text can't be emptied.
    expect((await save(src, "asks before it sends", "")).status).toBe(422);
  });

  it("says when the text isn't written anywhere", async () => {
    expect((await save(src, "3 requests this week", "x y z")).status).toBe(404);
  });

  it("only listens to a page it served, open on this machine", async () => {
    type Handler = (req: unknown, res: unknown) => void;
    let handle: Handler = () => {};
    const plugin = editMode(src) as unknown as {
      configureServer: (server: unknown) => void;
    };
    plugin.configureServer({
      middlewares: {
        use: (_path: string, handler: Handler) => (handle = handler),
      },
    });
    const post = (
      origin: string | undefined,
      address: string,
      method = "POST",
    ) =>
      new Promise<number>((resolve) => {
        const req = Object.assign(new EventEmitter(), {
          method,
          headers: { host: "localhost:5173", ...(origin ? { origin } : {}) },
          socket: { remoteAddress: address },
        });
        const res = {
          statusCode: 0,
          setHeader() {},
          end() {
            resolve(this.statusCode);
          },
        };
        handle(req, res);
        req.emit(
          "data",
          Buffer.from(
            JSON.stringify({ old: "Share your cards", new: "Share a card" }),
          ),
        );
        req.emit("end");
      });

    expect(await post("https://evil.example", "127.0.0.1")).toBe(403);
    expect(await post(undefined, "127.0.0.1")).toBe(403);
    expect(await post("http://localhost:5173", "10.0.0.8")).toBe(403);
    expect(await post("http://localhost:5173", "127.0.0.1", "GET")).toBe(403);
    expect(read("pages/Page.tsx")).toContain("Share your cards");
    expect(await post("http://localhost:5173", "127.0.0.1")).toBe(200);
    expect(read("pages/Page.tsx")).toContain("Share a card");
  });
});

describe("what was typed", () => {
  const P = "the paragraph";
  const SPAN = "the highlighted part";
  /** A paragraph written as text, a space, a highlighted part, and more text. */
  const pieces = (gone: number[] = []) =>
    [
      { old: "I built a CLI that makes", parent: P },
      { old: " ", parent: P },
      { old: "task cards", parent: SPAN },
      { old: ". Your code stays put.", parent: P },
    ].map((piece, i) => ({ ...piece, gone: gone.includes(i) }));

  it("pairs each piece of text with what it became", () => {
    expect(
      changes(pieces(), [
        { piece: 0, parent: P, text: "I made a CLI that makes" },
        { piece: 1, parent: P, text: " " },
        { piece: 2, parent: SPAN, text: "task cards" },
        { piece: 3, parent: P, text: ". Your code stays put." },
      ]),
    ).toEqual([["I built a CLI that makes", "I made a CLI that makes"]]);
  });

  it("keeps a space typed at either end, and nothing else", () => {
    expect(
      changes(pieces(), [
        { piece: 0, parent: P, text: "I built a CLI that makes" },
        { piece: 1, parent: P, text: " " },
        { piece: 2, parent: SPAN, text: "task cards. " },
        { piece: 3, parent: P, text: " Your code stays put." },
      ]),
    ).toEqual([
      ["task cards", "task cards. "],
      [". Your code stays put.", " Your code stays put."],
    ]);
  });

  it("gives text in a node the browser made to the piece beside it", () => {
    expect(
      changes(pieces(), [
        { piece: 0, parent: P, text: "I built a CLI that " },
        { piece: null, parent: P, text: "turns sessions into" },
        { piece: 1, parent: P, text: " " },
        { piece: 2, parent: SPAN, text: "task " },
        { piece: null, parent: SPAN, text: "cards" },
        { piece: 3, parent: P, text: ". Your code stays put." },
      ]),
    ).toEqual([
      ["I built a CLI that makes", "I built a CLI that turns sessions into"],
    ]);
  });

  it("moves words typed into the space between two parts to the text before it", () => {
    expect(
      changes(pieces(), [
        { piece: 0, parent: P, text: "I built a CLI that makes" },
        { piece: 1, parent: P, text: " shareable " },
        { piece: 2, parent: SPAN, text: "task cards" },
        { piece: 3, parent: P, text: ". Your code stays put." },
      ]),
    ).toEqual([
      ["I built a CLI that makes", "I built a CLI that makes shareable"],
    ]);
  });

  it("takes a whole rewrite: the new text goes to the first piece and the rest are emptied", () => {
    // Select all, type. The browser leaves one new node and drops the highlight.
    expect(
      changes(pieces([0, 1, 2, 3]), [
        { piece: null, parent: P, text: "One new sentence." },
      ]),
    ).toEqual([
      ["I built a CLI that makes", "One new sentence."],
      ["task cards", ""],
      [". Your code stays put.", ""],
    ]);
  });

  it("says nothing changed when nothing did", () => {
    expect(
      changes(
        pieces(),
        pieces().map((piece, i) => ({
          piece: i,
          parent: piece.parent,
          text: piece.old,
        })),
      ),
    ).toEqual([]);
  });
});
