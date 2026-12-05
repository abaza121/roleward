import reactHooks from "eslint-plugin-react-hooks";
import reactRefresh from "eslint-plugin-react-refresh";
import js from "@eslint/js";
import tseslint from "typescript-eslint";

/**
 * ESLint flat configuration for the Roleward web workspace.
 *
 * JavaScript files get the core recommended rules; TypeScript and TSX files add
 * typescript-eslint, the React Hooks rules (including the compiler checks that
 * plugin 7 ships) and the Fast Refresh export constraint Vite expects. Build
 * output and test artefacts are ignored so `eslint .` only reads source.
 */
export default tseslint.config(
  {
    ignores: [
      "dist/",
      "coverage/",
      "node_modules/",
      "playwright-report/",
      "test-results/",
    ],
  },
  js.configs.recommended,
  ...tseslint.configs.recommended,
  {
    files: ["**/*.{ts,tsx}"],
    ...reactHooks.configs.flat.recommended,
  },
  {
    files: ["**/*.{ts,tsx}"],
    ...reactRefresh.configs.vite,
  },
);
