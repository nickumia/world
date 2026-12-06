import raw from '../tracker/energy.html?raw';
import { renderTool } from '../tracker/render';

export const GET = () => renderTool(raw, 'Energy');
