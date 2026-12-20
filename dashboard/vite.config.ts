import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// In development the API runs separately (`sads serve`); Vite proxies to it so the
// dashboard always talks to its own origin, as it does when served by SADS.
const api = process.env.SADS_API ?? "http://127.0.0.1:8765";

export default defineConfig({
  plugins: [react()],
  build: { outDir: "dist", sourcemap: false },
  server: {
    proxy: {
      "/api/v1/ws": { target: api.replace(/^http/, "ws"), ws: true },
      "/api": api,
    },
  },
});
