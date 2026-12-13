import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// MapLibre GL JS ships its own Web Worker. When Vite optimises deps
// it cannot follow the worker URL inside the maplibre bundle.
// Excluding it from optimisation lets Vite serve it as-is.
export default defineConfig({
  plugins: [react()],
  server: { host: "127.0.0.1", port: 5174, strictPort: true },
  preview: { host: "127.0.0.1", port: 5175, strictPort: true },
  optimizeDeps: {
    exclude: ["maplibre-gl"],
  },
});
