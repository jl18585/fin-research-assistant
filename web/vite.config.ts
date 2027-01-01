import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// `npm run dev` serves the interface on 5173 and passes API calls to a local stack on 8000.
export default defineConfig({
  plugins: [react()],
  server: { proxy: { "/v1": "http://127.0.0.1:8000", "/healthz": "http://127.0.0.1:8000" } },
  build: { assetsInlineLimit: 0 }, // the page's CSP allows files from this origin, not data: URLs
  test: { environment: "jsdom", globals: true, setupFiles: "src/test-setup.ts" },
});
