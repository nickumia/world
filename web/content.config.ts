import { defineCollection } from 'astro:content';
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
    // Always first on the home list, whatever its order (the Ideas page).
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

export const collections = { posts };
