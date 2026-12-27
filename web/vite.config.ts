import { defineConfig } from "vite";

export default defineConfig({
  server: {
    port: 5173,
    proxy: {
      "/api": {
        target: "http://127.0.0.1:8765",
        changeOrigin: true,
      },
    },
  },
  build: {
    target: "es2022",
    sourcemap: false,
    // O MapLibre GL JS concentra a maior parte do bundle; o worker é emitido à parte.
    chunkSizeWarningLimit: 1400,
  },
});
