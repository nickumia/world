import raw from '../tracker/tracker.html?raw';
import { renderTool } from '../tracker/render';

export const GET = () => renderTool(raw, 'Life Growth Tracker');
