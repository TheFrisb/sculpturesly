import { globSync } from "node:fs";
import tailwindcss from "@tailwindcss/vite";
import { defineConfig } from "vite";

const reloadOnServerFiles = {
  name: "reload-on-server-files",
  hotUpdate({ file }) {
    if (this.environment.name === "client" && /\.(html|svg)$/.test(file)) {
      this.environment.hot.send({ type: "full-reload" });
    }
  },
};

export default defineConfig({
  base: "/static/dist/",
  plugins: [tailwindcss(), reloadOnServerFiles],
  server: {
    origin: "http://localhost:5173",
    strictPort: true,
    watch: {
      ignored: ["**/.venv/**", "**/collectstatic/**", "**/media/**", "**/logs/**"],
    },
  },
  build: {
    manifest: "manifest.json",
    outDir: "static/dist",
    rolldownOptions: {
      input: ["frontend/src/main.js", ...globSync("frontend/src/pages/*.js")],
    },
  },
});
