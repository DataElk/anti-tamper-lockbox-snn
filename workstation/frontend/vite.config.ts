import { defineConfig } from "vite";
export default defineConfig({
  build: {
    rolldownOptions: {
      output: {
        codeSplitting: {
          groups: [
            { name: "geometry", test: /three\.core\.js$/ },
            { name: "webgl", test: /three\.module\.js$/ },
          ],
        },
      },
    },
  },
});
