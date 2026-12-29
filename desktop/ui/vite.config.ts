import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [react()],
  // The start page shows the recipes' own files, from python/.
  server: { port: 1420, strictPort: true, fs: { allow: ["../.."] } },
  build: { target: "safari18", assetsInlineLimit: 0 },
});
