import raw from '../tracker/analytics.html?raw';
import { renderTool } from '../tracker/render';

export const GET = () => renderTool(raw, 'Life Growth Analytics');
