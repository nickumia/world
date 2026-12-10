import raw from '../tracker/nutrition-notes.html?raw';
import { renderTool } from '../tracker/render';

export const GET = () => renderTool(raw, 'Nutrition notes');
