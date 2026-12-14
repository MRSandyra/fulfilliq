import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import { readdirSync, lstatSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { join } from "node:path";

const allowed =
  /^data\/(?:current\.json|snapshots\/[a-f0-9]{64}\/(?:manifest|overview|sla_daily|sla_regions|sla_categories|quality|risk_summary)\.json)$/;
function verifyPublic(directory: string, prefix = "") {
  for (const entry of readdirSync(directory, { withFileTypes: true })) {
    const relative = prefix + entry.name;
    const full = join(directory, entry.name);
    if (lstatSync(full).isSymbolicLink())
      throw new Error("Public symlinks are forbidden");
    if (entry.isDirectory()) verifyPublic(full, relative + "/");
    else if (entry.name !== ".gitkeep" && !allowed.test(relative))
      throw new Error(
        "Unreviewed public file; move private data outside web/public: " +
          relative,
      );
  }
}
export default defineConfig({
  plugins: [
    react(),
    {
      name: "aggregate-public-boundary",
      buildStart() {
        verifyPublic(fileURLToPath(new URL("./public", import.meta.url)));
      },
      configureServer(server) {
        server.middlewares.use((request, response, next) => {
          const path = decodeURIComponent(
            (request.url ?? "").split("?")[0],
          ).slice(1);
          if (path.startsWith("data/") && !allowed.test(path)) {
            response.statusCode = 404;
            response.end("Not found");
            return;
          }
          next();
        });
      },
    },
  ],
  server: {
    host: "127.0.0.1",
    strictPort: true,
    cors: false,
    allowedHosts: ["localhost", "127.0.0.1"],
    fs: {
      strict: true,
      deny: [
        ".env",
        ".env.*",
        "**/*.pem",
        "**/operations.sqlite3*",
        "**/local-access-keys.json",
      ],
    },
  },
  preview: {
    host: "127.0.0.1",
    strictPort: true,
    cors: false,
    allowedHosts: ["localhost", "127.0.0.1"],
  },
});
