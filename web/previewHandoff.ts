import type { Plugin } from "vite";

/** Where `pittari upload --local-preview` leaves its task definitions. The mock backend reads them back. */
export const PREVIEW_PATH = "/__pittari/preview";

const TOKEN = /^ccl_[A-Za-z0-9_-]{6,64}$/;
const MAX_BYTES = 256 * 1024;
const MAX_CARDS = 20;
const MAX_KEPT = 20;
const LOOPBACK = new Set(["127.0.0.1", "::1", "::ffff:127.0.0.1"]);

/**
 * Dev server only. The CLI PUTs `{ "cards": [...] }` to /__pittari/preview/<claimToken>
 * and opens /claim/<claimToken>. This server keeps the cards in memory, and the mock
 * backend fetches them from the same address when the claim page loads. Nothing leaves
 * this machine. With no dev server to take them, the CLI puts the same JSON in the link
 * instead, as `#cards=`.
 */
export function previewHandoff(): Plugin {
  const kept = new Map<string, string>();
  return {
    name: "pittari-preview-handoff",
    apply: "serve",
    configureServer(server) {
      server.middlewares.use(PREVIEW_PATH, (req, res) => {
        const end = (status: number, body?: string) => {
          res.statusCode = status;
          res.setHeader("Cache-Control", "no-store");
          if (body) res.setHeader("Content-Type", "application/json");
          res.end(body);
        };
        const token = (req.url ?? "").split("?")[0].slice(1);
        if (!TOKEN.test(token)) return end(404);

        if (req.method === "GET") {
          const found = kept.get(token);
          return found ? end(200, found) : end(404);
        }
        if (req.method !== "PUT") return end(405);
        // Only the CLI on this machine writes here. A web page would send an Origin.
        if (req.headers.origin || !LOOPBACK.has(req.socket.remoteAddress ?? ""))
          return end(403);

        const chunks: Buffer[] = [];
        let size = 0;
        req.on("data", (chunk: Buffer) => {
          size += chunk.length;
          if (size <= MAX_BYTES) chunks.push(chunk);
        });
        req.on("end", () => {
          if (size > MAX_BYTES) return end(413);
          const body = Buffer.concat(chunks).toString("utf8");
          try {
            // The mock backend checks each card. Here, only the shape of the hand-off.
            const { cards } = JSON.parse(body) as { cards?: unknown };
            if (
              !Array.isArray(cards) ||
              cards.length < 1 ||
              cards.length > MAX_CARDS
            )
              return end(400);
          } catch {
            return end(400);
          }
          kept.set(token, body);
          // Oldest out first: a Map keeps insertion order.
          for (const old of kept.keys()) {
            if (kept.size <= MAX_KEPT) break;
            kept.delete(old);
          }
          end(204);
        });
      });
    },
  };
}
