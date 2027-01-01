/** Test Suite ID: TS-WEB-JV1-T4-HEALTH. Local synthetic fixture only. */
import { fileURLToPath } from "node:url";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: { "@": fileURLToPath(new URL("../../../..", import.meta.url)) },
  },
  define: {
    "process.env": { NEXT_PUBLIC_API_URL: "/api/v1" },
  },
  server: { host: "127.0.0.1", port: 3174, strictPort: true },
});
