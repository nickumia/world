import raw from '../tracker/checklist.html?raw';
import { renderTool } from '../tracker/render';

export const GET = () => renderTool(raw, 'Checklist');
