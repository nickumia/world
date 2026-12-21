import raw from '../tracker/reach.html?raw';
import { renderTool } from '../tracker/render';

export const GET = () => renderTool(raw, 'Reach');
