import raw from '../tracker/fitness.html?raw';
import { renderTool } from '../tracker/render';

export const GET = () => renderTool(raw, 'Fitness');
