// /requests: private page to see who signed up for the tools, and revoke
// (#232). The API is infra/billing (its own lambda), so the page gets its
// own endpoint. Only the owner's Google sign-in is accepted there.
import raw from '../tracker/requests.html?raw';
import { renderTool } from '../tracker/render';

export const GET = () => {
  const endpoint = process.env.BILLING_ENDPOINT || 'http://localhost:5000';
  return renderTool(raw.replaceAll('{{BILLING_ENDPOINT}}', endpoint), 'Requests', 'Who signed up for which tool, and who has access.', [endpoint], true);
};
