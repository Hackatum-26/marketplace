import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

import { buildSiteWorker } from "./src/site/buildWorker";

// In dev, `npm run dev` serves the UI with hot reload and forwards API calls
// to the FastAPI server (`python dev.py` from the repo root). In production
// the build in dist/ is served by FastAPI's app.frontend() on the same origin.
const api = "http://127.0.0.1:8000";

export default defineConfig({
  plugins: [react(), buildSiteWorker()],
  server: {
    port: 5173,
    proxy: { "/v1": api, "/docs": api, "/openapi.json": api },
  },
  build: { outDir: "dist", emptyOutDir: true },
});
