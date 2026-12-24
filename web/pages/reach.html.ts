import raw from '../tracker/reach.html?raw';
import core from '../tracker/reach-core.js?raw';
import views from '../tracker/reach-views.js?raw';
import { MAP_CSS } from '../tracker/reach-views.js';
import { renderTool } from '../tracker/render';

// The page is one file, like the other tools, but its reading and drawing
// live in modules of their own so they can be tested (scripts/reach). Each
// goes in as a plain script that sets one name to what the module exports.
function asScript(name: string, source: string): string {
  const exported = [...source.matchAll(/^export (?:async )?(?:function|const) (\w+)/gm)].map((m) => m[1]);
  return `<script>\nconst ${name} = (() => {\n${source.replace(/^export /gm, '')}\nreturn { ${exported.join(', ')} };\n})();\n</script>`;
}

const page = raw
  .replace('/*REACH_MAP_CSS*/', () => MAP_CSS)
  .replace('<!--REACH_SCRIPTS-->', () => asScript('ReachCore', core) + '\n' + asScript('ReachViews', views));

export const GET = () => renderTool(page, 'Reach');
