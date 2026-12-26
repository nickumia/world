import { defineCollection } from 'astro:content';
import { glob } from 'astro/loaders';
import { z } from 'astro/zod';
import { readFile } from 'node:fs/promises';
import { glob as fsGlob } from 'node:fs/promises';
import { parse as parseYaml } from 'yaml';

// Posts are HTML files with YAML front matter:
//
//   ---
//   title: ...
//   posted_time: ...
//   ---
//   <p>Post body as raw HTML</p>
//
// Astro's built-in glob loader only understands markdown/json/yaml, so this
// small loader reads them directly. The id is the path under content/posts
// without the extension (e.g. "spiritualtech/1"), which is also the URL.
const POSTS_DIR = new URL('../content/posts/', import.meta.url);

async function loadPosts() {
  const entries = [];
  for await (const rel of fsGlob('**/*.html', { cwd: POSTS_DIR })) {
    const raw = await readFile(new URL(rel, POSTS_DIR), 'utf8');
    const match = raw.match(/^---\n([\s\S]*?)\n---\n([\s\S]*)$/);
    if (!match) throw new Error(`content/posts/${rel}: missing front matter`);
    entries.push({
      id: rel.replace(/\\/g, '/').replace(/\.html$/, ''),
      ...parseYaml(match[1]),
      body: match[2],
    });
  }
  return entries;
}

const posts = defineCollection({
  loader: loadPosts,
  schema: z.object({
    title: z.string(),
    // utterances thread key; only for posts whose thread predates the default "[/url-path]" key.
    comments_key: z.string().optional(),
    // false: no utterances comment box (e.g. policy pages).
    comments: z.boolean().default(true),
    posted_time: z.union([z.string(), z.date()]).transform(String).default(''),
    section: z.enum(['kumia', 'nlp', 'travel', 'general']),
    // Home list position: 1 = oldest, higher = newer (the list shows highest
    // first). A new post takes the next number after the newest. 100-430 is
    // reserved for the spiritualtech "One Year Later" days: 100 + day number
    // (100 = the series intro), so days sort by day, not by release date.
    order: z.number().int(),
    // Always first on the home list, whatever its order.
    pinned: z.boolean().default(false),
    body: z.string(),
    // draft: not built at all. unlisted: built and reachable by URL, but left off the home page list.
    draft: z.boolean().default(false),
    unlisted: z.boolean().default(false),
    subtitle: z.string().optional(),
    description: z.string().optional(),
    author: z.string().optional(),
    tags: z.array(z.string()).default([]),
    css: z.array(z.string()).default([]),
    fonts: z.array(z.string()).default([]),
    // Extra files from public/ loaded only on this page.
    scripts: z.array(z.string()).default([]),
  }),
});

// Life hacks: one YAML file (content/hacks.yaml), shown at /hacks. The loader
// rejects duplicate ids (Astro would silently keep the last one).
const HACKS_FILE = new URL('../content/hacks.yaml', import.meta.url);

async function loadHacks() {
  const doc = parseYaml(await readFile(HACKS_FILE, 'utf8'));
  if (!doc || !Array.isArray(doc.hacks)) throw new Error('content/hacks.yaml: expected a `hacks:` list');
  const seen = new Set<string>();
  return doc.hacks.map((h: Record<string, unknown>, i: number) => {
    const id = h?.id;
    if (typeof id !== 'string' || !id) throw new Error(`content/hacks.yaml: entry ${i + 1} has no id`);
    if (seen.has(id)) throw new Error(`content/hacks.yaml: duplicate id "${id}"`);
    seen.add(id);
    // Keep the file position so the page can show entries in file order.
    return { ...h, position: i };
  });
}

const isoDate = z
  .union([z.string(), z.date()])
  .transform((d) => (d instanceof Date ? d.toISOString().slice(0, 10) : d))
  .pipe(z.string().regex(/^\d{4}-\d{2}-\d{2}$/, 'use YYYY-MM-DD'));

const hacks = defineCollection({
  loader: loadHacks,
  schema: z
    .object({
      id: z.string().regex(/^[a-z0-9]+(-[a-z0-9]+)*$/, 'lowercase-dashes'),
      position: z.number().int(),
      title: z.string().min(1),
      section: z.string().min(1),
      problem: z.string().min(1),
      how: z.string().min(1),
      works_on: z.array(z.string()),
      status: z.enum(['idea', 'tried', 'tested', 'didnt-work']),
      tested: isoDate.optional(),
      added: isoDate,
      notes: z.string().optional(),
      caution: z.string().optional(),
      tags: z.array(z.string()).default([]),
    })
    .strict(),
});

// Tool guides: content/guides/<id>.md (markdown), shown at /tools/<id>.
// A guide whose id matches a tool in web/data/tools.ts (with guide: true)
// is what that tool's Guide link opens; "phone" is the shared guide to
// putting a tool on a phone's home screen, which every tool guide links to.
const guides = defineCollection({
  loader: glob({ pattern: '*.md', base: './content/guides' }),
  schema: z
    .object({
      title: z.string().min(1),
      // One line under the title.
      tagline: z.string().min(1),
      // The tool's id (its page, /<tool>), for the sign-in and invite links.
      tool: z.string().optional(),
      // A tool that isn't open to others: the guide shares the idea, with no
      // invite or open buttons.
      closed: z.boolean().default(false),
      // In beta: people already invited can open it, but it isn't taking
      // requests (closed_tools in infra/billing/variables.tf), so no Subscribe.
      beta: z.boolean().default(false),
      draft: z.boolean().default(false),
    })
    .strict(),
});

// Commons guides: content/commons-guides/<id>.md, shown at
// /commons/guides/<id>. How to set something up yourself with free tools.
const commonsGuides = defineCollection({
  loader: glob({ pattern: '*.md', base: './content/commons-guides' }),
  schema: z
    .object({
      title: z.string().min(1),
      tagline: z.string().min(1),
      // draft: shown by `npm run dev` only, never built for the live site.
      draft: z.boolean().default(false),
    })
    .strict(),
});

export const collections = { posts, hacks, guides, commonsGuides };
