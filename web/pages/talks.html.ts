// /talks: private page to create talks and read their email lists. The API
// is infra/email-query (its own lambda, not the tools one), so the page gets
// its own endpoint and the QR code library inlined.
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import raw from '../tracker/talks.html?raw';
import { renderTool } from '../tracker/render';

export const GET = () => {
  const endpoint = process.env.EMAIL_QUERY_ENDPOINT || 'http://localhost:5000';
  const qr = readFileSync(join(process.cwd(), 'node_modules/qrcode-generator/dist/qrcode.js'), 'utf8');
  const page = raw
    .replaceAll('{{EMAIL_QUERY_ENDPOINT}}', endpoint)
    .replace('<!--QRCODE-->', () => `<script>\n${qr}\n</script>`);
  return renderTool(page, 'Passaround', '', [endpoint]);
};
