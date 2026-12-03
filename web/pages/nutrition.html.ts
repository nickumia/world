import raw from '../tracker/nutrition.html?raw';
import { renderTool } from '../tracker/render';

export const GET = () => renderTool(raw, 'Nutrition');
