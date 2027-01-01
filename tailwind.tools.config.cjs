// Tailwind for the tool pages only (web/tracker/*.html, Passaround's page
// from its package, and the navbar and sign-in bar in render.ts). npm run
// tools-css builds public/tools.css from it; render.ts links that file. Same defaults the Tailwind CDN script used.
/** @type {import('tailwindcss').Config} */
module.exports = {
  content: ['./web/tracker/**/*.{html,ts}', './node_modules/passaround/web/talks.html'],
};
