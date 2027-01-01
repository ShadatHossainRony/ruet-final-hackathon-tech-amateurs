import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [react()],
  // In production, Caddy sends these paths to the API.
  server: { proxy: { "/api": "http://127.0.0.1:8000" } },
});
