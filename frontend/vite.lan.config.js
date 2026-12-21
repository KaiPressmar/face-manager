import { fileURLToPath } from "node:url";
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import { frontendLicenseNotices } from "./license-notices.js";

export default defineConfig({
  root: fileURLToPath(new URL("./lan/", import.meta.url)),
  base: "./",
  publicDir: false,
  plugins: [react(), frontendLicenseNotices()],
  build: {
    outDir: fileURLToPath(new URL("./dist-lan/lan/", import.meta.url)),
    emptyOutDir: true,
  },
});
