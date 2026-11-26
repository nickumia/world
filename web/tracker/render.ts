// Shared build step for the life-tracker tool pages (tracker.html,
// analytics.html). They are standalone Tailwind pages served as-is; the
// build only injects:
//   <!--NAVBAR-->     the site navbar (these pages don't use Base.astro,
//                     so it's styled with the Tailwind they already load)
//   {{API_ENDPOINT}}  API Gateway URL, from the API_ENDPOINT env var
//                     (GitHub secret in CI; local default otherwise)

const ICONS = [
  { name: 'Home', link: '/index', d: 'M10 20v-6h4v6h5v-8h3L12 3 2 12h3v8z' },
  { name: 'NLP', link: '/nlp', d: 'M21 3H3c-1.11 0-2 .89-2 2v5h2V5h18v16c1.1 0 2-.9 2-2V5c0-1.11-.9-2-2-2zM8.5 13c1.93 0 3.5-1.57 3.5-3.5S10.43 6 8.5 6 5 7.57 5 9.5 6.57 13 8.5 13zM1 18v3h15v-3c0-2.66-5.33-4-7.5-4S1 15.34 1 18z' },
  { name: 'Posts', link: '/index', d: 'M18 2H6c-1.1 0-2 .9-2 2v16c0 1.1.9 2 2 2h12c1.1 0 2-.9 2-2V4c0-1.1-.9-2-2-2zM6 4h5v8l-2.5-1.5L6 12V4z' },
  { name: 'Kumia', link: '/kumia', d: 'M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20zm0 4a2 2 0 1 1 0 4 2 2 0 0 1 0-4zm-5 5a1.5 1.5 0 1 1 0 3 1.5 1.5 0 0 1 0-3zm10 0a1.5 1.5 0 1 1 0 3 1.5 1.5 0 0 1 0-3zm-5 4a2 2 0 1 1 0 4 2 2 0 0 1 0-4z' },
];

function navbar(title: string) {
  const links = ICONS.map(
    (i) =>
      `<a href="${i.link}" title="${i.name}" aria-label="${i.name}" class="p-3 rounded-full hover:bg-white/10">` +
      `<svg viewBox="0 0 24 24" class="w-6 h-6 fill-current"><path d="${i.d}"/></svg></a>`,
  ).join('');
  return (
    `<header class="flex items-center justify-between min-h-16 px-6 text-white shadow-md" style="background:#c7a97b">` +
    `<a href="/" class="text-xl font-medium text-white no-underline">${title}</a>` +
    `<nav class="flex">${links}</nav></header>`
  );
}

export function renderTool(raw: string, title: string): Response {
  const endpoint = process.env.API_ENDPOINT || 'http://localhost:5000/tracker';
  const html = raw.replace('<!--NAVBAR-->', navbar(title)).replaceAll('{{API_ENDPOINT}}', endpoint);
  return new Response(html, { headers: { 'Content-Type': 'text/html; charset=utf-8' } });
}
