// /talks: private page to create talks and read their email lists. The page
// itself comes from Passaround (github.com/nickumia/passaround, pinned in
// package.json); this site adds its header, sign-in and footer. The API is
// infra/email-query (its own lambda, not the tools one), so the page gets its
// own endpoint and the QR code library inlined.
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { renderTool } from '../tracker/render';

const fromPackage = (path: string) => readFileSync(join(process.cwd(), 'node_modules', path), 'utf8');

export const GET = () => {
  const endpoint = process.env.EMAIL_QUERY_ENDPOINT || 'http://localhost:5000';
  const qr = fromPackage('qrcode-generator/dist/qrcode.js');
  const page = fromPackage('passaround/web/talks.html')
    .replaceAll('{{PASSAROUND_API}}', endpoint)
    .replaceAll('{{ASSETS}}', '/')
    .replaceAll('{{FORM_PATH}}', '/talk')
    .replace('<!--QRCODE-->', () => `<script>\n${qr}\n</script>`);
  return renderTool(page, 'Passaround', '', [endpoint]);
};
