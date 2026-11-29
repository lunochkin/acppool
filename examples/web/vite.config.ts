// The example board's page, built into dist/, which server.py serves. `npm run dev` serves it live on :5175 and
// hands /api to the board's server.
import path from "node:path";
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  // acppool's components come in through src/acppool, a link: kept as that path, they resolve react and "@/" from here
  resolve: { alias: { "@": path.resolve(import.meta.dirname, "src") }, preserveSymlinks: true },
  build: { outDir: "dist", emptyOutDir: true },
  server: { port: 5175, proxy: { "/api": { target: "http://localhost:8791", changeOrigin: true } } },
});
