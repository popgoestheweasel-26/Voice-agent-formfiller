// Tests for the browser code in ActivityAssistant.Web/wwwroot/js (development only: the site
// itself needs no Node). Run with: npm test
import { defineConfig } from "vitest/config";

export default defineConfig({
  test: {
    include: ["tests/js/**/*.test.js"],
    environment: "node",
  },
});
