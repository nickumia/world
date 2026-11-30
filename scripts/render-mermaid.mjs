#!/usr/bin/env node
// Render every mermaid/*.mmd to public/diagrams/<name>.svg (gitignored).
// Runs before `astro build` (see package.json) and can be run alone with
// `npm run diagrams`. Skips diagrams whose SVG is newer than the source.
//
// Use in a page or post:  <img src="/diagrams/<name>.svg" alt="...">
import { execFile } from 'node:child_process';
import { mkdir, readdir, stat, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { promisify } from 'node:util';
import { tmpdir } from 'node:os';

const run = promisify(execFile);
const SRC = 'mermaid';
const OUT = 'public/diagrams';
const MMDC = 'node_modules/.bin/mmdc';

// Ubuntu 23.10+ (including GitHub runners) blocks Chromium's sandbox for
// unprivileged users; we only render our own files, so disable it.
const puppeteerConfig = join(tmpdir(), 'mermaid-puppeteer.json');
await writeFile(puppeteerConfig, JSON.stringify({ args: ['--no-sandbox'] }));

const mtime = (path) => stat(path).then((s) => s.mtimeMs, () => 0);

await mkdir(OUT, { recursive: true });
const sources = (await readdir(SRC)).filter((f) => f.endsWith('.mmd'));

for (const file of sources) {
  const input = join(SRC, file);
  const output = join(OUT, file.replace(/\.mmd$/, '.svg'));
  if ((await mtime(output)) > (await mtime(input))) {
    console.log(`diagrams: ${output} up to date`);
    continue;
  }
  await run(MMDC, ['-q', '-p', puppeteerConfig, '-i', input, '-o', output]);
  console.log(`diagrams: ${input} -> ${output}`);
}
