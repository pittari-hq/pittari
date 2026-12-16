import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";
import { previewHandoff } from "./previewHandoff";
import { editMode } from "./editMode";

export default defineConfig({
  // editMode: edit text on the page while developing; see editMode.ts.
  plugins: [react(), tailwindcss(), previewHandoff(), editMode()],
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: "./src/test/setup.ts",
  },
});
