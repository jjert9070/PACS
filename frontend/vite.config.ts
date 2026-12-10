import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react";
import { viteCommonjs } from "@originjs/vite-plugin-commonjs";
import { fileURLToPath } from "node:url";

export default defineConfig(({ mode }) => {
  const env = loadEnv(
    mode,
    fileURLToPath(new URL("..", import.meta.url)),
    "PACS_",
  );
  return {
    plugins: [react(), viteCommonjs()],
    resolve: { alias: { events: "events/" } },
    define: {
      __PACS_PROJECT_ID__: JSON.stringify(
        env.PACS_FIREBASE_PROJECT_ID || "pacs-3f4f6",
      ),
    },
    server: {
      port: 5173,
      strictPort: true,
      proxy: {
        "/api": {
          target: env.PACS_API_PROXY_TARGET || "http://127.0.0.1:8000",
          changeOrigin: true,
        },
      },
    },
    worker: { format: "es" },
    optimizeDeps: {
      exclude: ["@cornerstonejs/dicom-image-loader"],
      include: [
        "dicom-parser",
        "@cornerstonejs/codec-libjpeg-turbo-8bit/decodewasmjs",
        "@cornerstonejs/codec-openjpeg/decodewasmjs",
        "@cornerstonejs/codec-charls/decodewasmjs",
        "@cornerstonejs/codec-openjph/wasmjs",
        "@cornerstonejs/codec-libjxl/decodewasmjs",
      ],
    },
    assetsInclude: ["**/*.wasm"],
    build: {
      chunkSizeWarningLimit: 1400,
      rolldownOptions: {
        output: {
          codeSplitting: {
            groups: [
              { name: "vendor-react", test: /node_modules[\\/](react|react-dom|scheduler)[\\/]/ },
              { name: "vendor-vtk", test: /node_modules[\\/]@kitware[\\/]vtk\.js[\\/]/ },
              { name: "vendor-cornerstone", test: /node_modules[\\/]@cornerstonejs[\\/]/ },
            ],
          },
        },
      },
    },
    test: {
      environment: "jsdom",
      setupFiles: ["./src/test/setup.ts"],
      exclude: ["node_modules/**", "dist/**"],
    },
  };
});
