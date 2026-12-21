// ESLint for the tools (.github/workflows/lint.yml).
//   web/tracker/*.html  the tools themselves: the JavaScript in their <script>
//                       tags, checked against ESLint's recommended rules
//   web/**/*.ts         the build code that serves them (render.ts, csp.ts,
//                       the *.html.ts pages, web/data)
// Errors fail the check; warnings only show on the pull request.
// Run it locally from the repo root:
//   npm ci --prefix .github/lint
//   .github/lint/node_modules/.bin/eslint -c .github/lint/eslint.config.mjs
import js from '@eslint/js';
import html from 'eslint-plugin-html';
import globals from 'globals';
import tseslint from 'typescript-eslint';

export default [
  // Paths below are from the repo root, not this folder.
  { basePath: '../..' },
  { ignores: ['node_modules/**', 'dist/**', '.astro/**', 'public/**'] },
  {
    files: ['web/tracker/*.html'],
    plugins: { html },
    ...js.configs.recommended,
  },
  {
    files: ['web/tracker/*.html'],
    languageOptions: {
      ecmaVersion: 'latest',
      sourceType: 'script',
      globals: {
        ...globals.browser,
        // Added by the build (web/tracker/render.ts): the sign-in wrapper
        // around fetch that every tool calls.
        authFetch: 'readonly',
        // Loaded from <script src> tags: Chart.js (analytics) and
        // qrcode-generator (talks).
        Chart: 'readonly',
        qrcode: 'readonly',
      },
    },
    rules: {
      // `catch {}` is used on purpose where storage may be full or blocked.
      'no-empty': ['error', { allowEmptyCatch: true }],
      // Leftovers, not bugs: shown on the pull request without failing it.
      'no-unused-vars': 'warn',
      'no-useless-assignment': 'warn',
    },
  },
  {
    // Nutrition wraps its render functions with keepFocus() on purpose.
    files: ['web/tracker/nutrition.html'],
    rules: { 'no-func-assign': 'off' },
  },
  ...tseslint.configs.recommended.map((config) => ({ ...config, files: ['web/**/*.ts'] })),
];
