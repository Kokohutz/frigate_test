import path, { resolve } from "path";
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import monacoEditorPlugin from "vite-plugin-monaco-editor";

const proxyHost = process.env.PROXY_HOST || "localhost:5000";
const docs = path.resolve(import.meta.dirname, "../docs/docs");

// https://vitejs.dev/config/
export default defineConfig({
  server: {
    fs: {
      // the guides are pages of the documentation
      allow: [".", docs],
    },
    proxy: {
      "/api": {
        target: `http://${proxyHost}`,
        ws: true,
      },
      "/browser_models": {
        target: `http://${proxyHost}`,
      },
      "/library_models": {
        target: `http://${proxyHost}`,
      },
      "/vod": {
        target: `http://${proxyHost}`,
      },
      "/clips": {
        target: `http://${proxyHost}`,
      },
      "/exports": {
        target: `http://${proxyHost}`,
      },
      "/ws": {
        target: `ws://${proxyHost}`,
        ws: true,
      },
      "/live": {
        target: `ws://${proxyHost}`,
        ws: true,
      },
    },
  },
  build: {
    rolldownOptions: {
      input: {
        main: resolve(import.meta.dirname, "index.html"),
        login: resolve(import.meta.dirname, "login.html"),
      },
      output: {
        keepNames: true,
      },
    },
  },
  worker: {
    // lets workers load parts of their code only when they need them
    format: "es",
  },
  experimental: {
    // nginx fills in the base path in quoted addresses of pages, styles and
    // chunks, but not in the ones of the detection's worker and its runtimes
    renderBuiltUrl: (filename, { hostType }) =>
      hostType === "js" && /\.wasm$|\.worker-/.test(filename)
        ? { relative: true }
        : undefined,
  },
  plugins: [
    react(),
    monacoEditorPlugin.default({
      customWorkers: [{ label: "yaml", entry: "monaco-yaml/yaml.worker" }],
      languageWorkers: ["editorWorkerService"], // we don't use any of the default languages
    }),
  ],
  resolve: {
    alias: {
      "@": path.resolve(import.meta.dirname, "./src"),
      "@docs": docs,
    },
  },
});
