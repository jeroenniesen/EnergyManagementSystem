import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// Build output goes to ems/web/static/dist, which FastAPI serves (no runtime CDN).
export default defineConfig({
  plugins: [react()],
  build: {
    outDir: "../static/dist",
    emptyOutDir: true,
  },
  test: {
    // Unit tests assert the Dutch copy by default; Node reports navigator.language "en-US".
    setupFiles: ["./src/test-setup.ts"],
  },
  server: {
    // Dev server proxies API/health to the FastAPI backend (SPEC §11.6 fast UI iteration).
    proxy: {
      "/api": "http://localhost:8080",
      "/health": "http://localhost:8080",
    },
  },
});
