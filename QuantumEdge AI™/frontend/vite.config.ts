import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// In development the dashboard runs on :5173 and proxies the API on :8000.
// run.bat serves the built dashboard straight from the API on :8000.
export default defineConfig({
  plugins: [react()],
  base: "/",
  server: { port: 5173, proxy: { "/api": "http://127.0.0.1:8000" } },
  // Libraries in their own files: an app update then re-downloads only the app's own code.
  build: { rollupOptions: { output: { manualChunks: { react: ["react", "react-dom"], charts: ["lightweight-charts"] } } } },
});
