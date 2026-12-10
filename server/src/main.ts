/** `make dev-server`: serve the GitHub endpoints to the web app on this machine. */
import { createServer } from "node:http";
import { loadConfig } from "./config.ts";
import { GitHubApp } from "./github.ts";
import { createHandler } from "./server.ts";

const loaded = loadConfig();
if ("missing" in loaded) {
  console.error("No GitHub App is set up yet. Run: make github-app");
  process.exit(1);
}

const app = new GitHubApp(loaded.config);
const handler = createHandler({
  app,
  webOrigin: loaded.webUrl,
  secret: loaded.config.stateSecret,
  log: (line) => console.log(line),
});

// 127.0.0.1 only: this server has no sign-in of its own.
createServer(handler).listen(loaded.port, "127.0.0.1", () => {
  console.log(`GitHub App "${app.slug}" ready on http://localhost:${loaded.port} for ${loaded.webUrl}`);
});
