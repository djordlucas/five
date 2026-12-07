import preact from "@preact/preset-vite";
import { defineConfig } from "vite";

// The UI is served separately from five: this dev server (or `vite preview` of
// the build) proxies the API to five — on the host at :5555, in compose at the
// `five` service (VITE_API_TARGET=http://five:5555).
const api = process.env.VITE_API_TARGET ?? "http://localhost:5555";

export default defineConfig({
  plugins: [preact()],
  build: {
    outDir: "dist",
    emptyOutDir: true,
    // No inline script or data: modules only.
    assetsInlineLimit: 0,
    modulePreload: { polyfill: false },
    sourcemap: false,
  },
  server: {
    // changeOrigin: false keeps the browser's original Host header, so five's
    // cross-origin write check sees the same host the page was loaded from
    // (reaching the UI by LAN IP must not look like a foreign origin).
    proxy: { "/api": { target: api, changeOrigin: false } },
  },
  preview: {
    proxy: { "/api": { target: api, changeOrigin: false } },
  },
});
