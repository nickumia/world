// @ts-check
import { defineConfig } from 'astro/config';
import { readdirSync } from 'node:fs';

// Tool pages are endpoints named *.html.ts (web/pages/nutrition.html.ts ->
// /nutrition.html). Live, the deploy serves them extensionless (/nutrition);
// this makes `astro dev` answer those same URLs. Dev server only.
const htmlEndpoints = new Set(
  readdirSync(new URL('./web/pages/', import.meta.url))
    .filter((f) => f.endsWith('.html.ts'))
    .map((f) => '/' + f.replace(/\.html\.ts$/, '')),
);
const extensionlessTools = {
  name: 'extensionless-tool-pages',
  configureServer(server) {
    server.middlewares.use((req, _res, next) => {
      const [path, query] = (req.url || '').split('?');
      if (htmlEndpoints.has(path)) req.url = path + '.html' + (query ? '?' + query : '');
      next();
    });
  },
};

// Pages are emitted as flat files (dist/kumia.html, dist/spiritualtech/1.html).
// scripts/deploy.sh uploads them to S3 without the .html suffix and with a
// text/html content type, matching the extensionless URLs the site uses today.
export default defineConfig({
  site: 'https://setsunaya.com',
  srcDir: './web',
  publicDir: './public',
  outDir: './dist',
  trailingSlash: 'never',
  build: {
    format: 'file',
  },
  devToolbar: { enabled: false },
  vite: { plugins: [extensionlessTools] },
  // Pages were renamed from _ to - in e003f47/d4d1a9a (Mar 2026). The old
  // keys are still in S3 (deploys never delete) with stale content; these
  // build small meta-refresh pages that overwrite them, so links shared
  // before the rename keep working and land on the current page.
  redirects: Object.fromEntries(
    [
      ['career_day', 'career-day'],
      ['sanatan_dharma', 'sanatan-dharma'],
      ['2026_peru', '2026-peru'],
      ['quality_v_quantity', 'quality-v-quantity'],
      ['one_percent', 'one-percent'],
      ['floating_rocks', 'floating-rocks'],
      ['road_change_home', 'road-change-home'],
      ['road-change_home', 'road-change-home'],
      ['good_and_bad_are_selfish', 'good-and-bad-are-selfish'],
      ['fi_value', 'fi-value'],
      ['learning_and_testing', 'learning-and-testing'],
      ['learning_v_knowledge', 'learning-v-knowledge'],
      ['2025_09_11', '2025-09-11'],
      ['struggling_to_return', 'struggling-to-return'],
      ['spiritualtech/one_year_later', 'spiritualtech/one-year-later'],
      ['spiritualtech_being_wrong', 'spiritualtech-being-wrong'],
      ['keep_notes', 'keep-notes'],
      ['introduction_legacy', 'introduction-legacy'],
      ['2023_london', '2023-london'],
      ['2023_new_york', '2023-new-york'],
      ['2025_vietnam', '2025-vietnam'],
      // older names found in the bucket audit (#167)
      ['london', '2023-london'],
      ['begin-2014', 'd20141228'],
      // the collaboration page moved into the Commons (Dec 2026)
      ['spiritualtech-collab', 'commons/work-with-me'],
      // signup is open: no request form or invite codes any more (#232)
      ['request', 'subscribe'],
      ['invite', 'subscribe'],
    ].map(([from, to]) => [`/${from}`, `/${to}`]),
  ),
});
