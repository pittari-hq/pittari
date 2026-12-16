// Outside src/, like the plugin it tests: both use Node's own modules, which the app's
// type-check leaves alone.
import { beforeEach, describe, expect, it } from "vitest";
import { EventEmitter } from "node:events";
import { previewHandoff } from "./previewHandoff";
import { readTaskCards } from "./src/api/taskCard";
import { DEMO_CARDS } from "./src/data/demoCards";

const [OFFLINE_SYNC] = DEMO_CARDS;

describe("the dev server's hand-off (`/__pittari/preview/<claimToken>`)", () => {
  type Handler = (req: unknown, res: unknown) => void;
  let handle: Handler;

  beforeEach(() => {
    const plugin = previewHandoff() as unknown as {
      configureServer: (server: unknown) => void;
    };
    plugin.configureServer({
      middlewares: {
        use: (_path: string, handler: Handler) => (handle = handler),
      },
    });
  });

  /** One request, the way the CLI (or a web page, with `origin`) would send it. */
  async function send(
    method: string,
    token: string,
    body?: string,
    from: { origin?: string; address?: string } = {},
  ) {
    const req = Object.assign(new EventEmitter(), {
      method,
      url: `/${token}`,
      headers: from.origin ? { origin: from.origin } : {},
      socket: { remoteAddress: from.address ?? "127.0.0.1" },
    });
    const answer = await new Promise<{ status: number; body?: string }>(
      (resolve) => {
        const res = {
          statusCode: 200,
          setHeader: () => {},
          end: (text?: string) =>
            resolve({ status: res.statusCode, body: text }),
        };
        handle(req, res);
        if (body !== undefined) req.emit("data", Buffer.from(body));
        req.emit("end");
      },
    );
    return answer;
  }

  it("keeps the cards the CLI PUTs and gives them back to the claim page", async () => {
    const body = JSON.stringify({ cards: [OFFLINE_SYNC] });
    expect((await send("GET", "ccl_preview_1")).status).toBe(404);
    expect((await send("PUT", "ccl_preview_1", body)).status).toBe(204);
    expect(await send("GET", "ccl_preview_1")).toEqual({ status: 200, body });
    expect(readTaskCards(JSON.parse(body))).toEqual([OFFLINE_SYNC]);
  });

  it("takes nothing but a card hand-off from this machine", async () => {
    const body = JSON.stringify({ cards: [OFFLINE_SYNC] });
    const put = (token: string, text: string, from = {}) =>
      send("PUT", token, text, from).then((answer) => answer.status);
    expect(await put("clm_old_upload", body)).toBe(404);
    expect(await put("ccl_x", body)).toBe(404);
    expect(await put("ccl_preview_2", "{")).toBe(400);
    expect(await put("ccl_preview_2", '{"sessionCount":3}')).toBe(400);
    expect(await put("ccl_preview_2", '{"cards":[]}')).toBe(400);
    expect(
      await put("ccl_preview_2", JSON.stringify({ cards: Array(21).fill({}) })),
    ).toBe(400);
    expect(await put("ccl_preview_2", "x".repeat(300 * 1024))).toBe(413);
    expect(
      await put("ccl_preview_2", body, { origin: "https://evil.example" }),
    ).toBe(403);
    expect(await put("ccl_preview_2", body, { address: "10.0.0.7" })).toBe(403);
    expect((await send("POST", "ccl_preview_2", body)).status).toBe(405);
    expect((await send("GET", "ccl_preview_2")).status).toBe(404);
  });
});
