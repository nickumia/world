import raw from '../tracker/nutrition.html?raw';
import { renderTool } from '../tracker/render';

export const GET = () =>
  renderTool(raw, 'Hearty', 'Log what you eat and drink, and see it against daily targets made for you. Invite only for now.');
