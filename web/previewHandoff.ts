import type { Plugin } from "vite";

/** Where `surrender upload --local-preview` leaves its summary. The mock backend reads it back. */
export const PREVIEW_PATH = "/__surrender/preview";

const TOKEN = /^clm_[A-Za-z0-9_-]{6,64}$/;
const MAX_BYTES = 256 * 1024;
const MAX_KEPT = 20;
const LOOPBACK = new Set(["127.0.0.1", "::1", "::ffff:127.0.0.1"]);

/**
 * Dev server only. The CLI's preview link used to carry the whole upload summary in
 * its fragment, which made it thousands of characters long. Now the CLI hands the
 * summary (counts and repo names, never session text) to this server, which keeps it
 * in memory, and the link is just /claim/<token>.
 */
export function previewHandoff(): Plugin {
  const summaries = new Map<string, string>();
  return {
    name: "surrender-preview-handoff",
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
          const found = summaries.get(token);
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
            JSON.parse(body);
          } catch {
            return end(400);
          }
          summaries.set(token, body);
          // Oldest out first: a Map keeps insertion order.
          for (const old of summaries.keys()) {
            if (summaries.size <= MAX_KEPT) break;
            summaries.delete(old);
          }
          end(204);
        });
      });
    },
  };
}
