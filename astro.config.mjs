// @ts-check
import { defineConfig } from 'astro/config';

// Pages are emitted as flat files (dist/kumia.html, dist/spiritualtech/1.html).
// scripts/deploy.sh uploads them to S3 without the .html suffix and with a
// text/html content type, matching the extensionless URLs the site uses today.
export default defineConfig({
  site: 'https://kamutiv.com',
  srcDir: './web',
  publicDir: './public',
  outDir: './dist',
  trailingSlash: 'never',
  build: {
    format: 'file',
  },
  devToolbar: { enabled: false },
});
