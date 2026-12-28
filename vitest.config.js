import { cloudflareTest } from "@cloudflare/vitest-pool-workers";
import { defineConfig } from "vitest/config";

export default defineConfig({
  plugins: [cloudflareTest({
    wrangler: { configPath: "./wrangler.jsonc" },
    miniflare: { bindings: { ADMIN_USERNAME: "editor", ADMIN_PASSWORD: "correct horse", SECRET_KEY: "k".repeat(32) } },
  })],
});
