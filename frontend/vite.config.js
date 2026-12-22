import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// MapLibre GL JS ships its own Web Worker. When Vite optimises deps
// it cannot follow the worker URL inside the maplibre bundle.
// Excluding it from optimisation lets Vite serve it as-is.
export default defineConfig({
  plugins: [react()],
  server: {
    host: "127.0.0.1", port: 5174, strictPort: true,
    // These snapshots are published by API reads. Watching them causes Vite
    // page reloads which issue the same API reads and publish again.
    watch: { ignored: ["**/public/data/station-bulletins.json", "**/public/data/sensor-survey-candidates.json", "**/public/data/waste-burning-checks.json", "**/public/data/*.tmp"] },
  },
  preview: { host: "127.0.0.1", port: 5175, strictPort: true },
  optimizeDeps: {
    exclude: ["maplibre-gl"],
  },
});
