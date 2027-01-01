[![CI](https://github.com/nickumia/world/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/nickumia/world/actions/workflows/ci.yml)

# setsunaya.com

Setsuna's site: Setsuna Commons (open research), the Notebook (nickumia's own
writing, travel, the SpiritualTech road trip, resume and the archived PLaN / NLP
research) and the Desk (small tools behind sign-in). Static [Astro](https://astro.build) build
served from S3 behind CloudFront.

## Layout

| Path | What |
|---|---|
| `content/posts/` | Posts: HTML body with YAML front matter. URL = path, e.g. `spiritualtech/1.html` → `/spiritualtech/1` |
| `content/data/` | Structured page data: `resume.json`, `realms.json` (NLP), `syntax.json` |
| `content/maps/` | Trip route maps (`/map/<name>`), see below |
| `mermaid/` | Mermaid diagrams, rendered to `/diagrams/<name>.svg` at build |
| `web/` | Astro source: `layouts/`, `components/`, `pages/`, `styles/`, `scripts/` |
| `web/tracker/` | Private tools behind Google sign-in (backed by the lambda): checklist, fitness, energy, talks, nutrition, and the archived life tracker. Each listed tool gets a **Guide** link in its bar; the list and where each Guide link goes live in `web/data/tools.ts`. A **Feedback** link in the footer opens the end of its guide: email, or the GitHub forms in `.github/ISSUE_TEMPLATE/`, whose issues get a `Tool: <name>` label (`label_tool.yml`) |
| `public/` | Static files served as-is (`/static/img/*`, per-page css/js, favicon) |
| `scripts/` | `render-mermaid.mjs`, `build-nutrition.mjs`, `deploy.sh`; `sankey/` (career-path Sankey for sankeymatic.com, not part of the build) |
| `infra/` | Terraform stacks (tools lambda, email lists, lottery, site), state in S3, see `infra/README.md` |
| `docs/` | Not part of the site (yet) |

## Develop

Needs Node 22.23.4+ (`nvm install 22`).

```bash
npm install
npm run dev        # http://localhost:4321, live reload
npm run build      # renders diagrams, then builds dist/
npm run preview    # serve dist/
npm run dev:local  # dev server plus a local copy of the tools API (below)
```

`npm run dev:local` previews the private tools (/nutrition, /checklist,
/energy, ...) without deploying. It runs the real lambda from
`infra/lifegrowth/` on :5000 (`scripts/dev-api.py`) with S3 swapped for the
gitignored `.dev-data/` folder, and skips Google sign-in in dev mode only.
Nothing talks to AWS. Delete `.dev-data/` to start fresh.

## Writing a post

Create `content/posts/<slug>.html`:

```html
---
title: My Post ✨
posted_time: November 26th, 2026
section: kumia          # kumia | nlp | travel | general
order: 458              # home list position: 1 = oldest; use the newest post's number + 1
                        # (spiritualtech "One Year Later" days: 100 + day number)
# optional: subtitle, description, author, tags: [], draft: true (not built), unlisted: true (built, hidden from the home list), comments: false (no comment box), pinned: true (always first on the home list)
# optional per-page assets from public/: css: [vedic-knowledge.css], scripts: [career_day.js]
---
<p>Post body as plain HTML.</p>
```

It shows up at `/<slug>` and in the Notebook page (`/notebook`) Writing list. The tab
title is `My Post ✨ | Setsuna`. Its utterances comment thread is keyed on
the URL path (`[/<slug>]`), so renaming or moving the file starts a new thread;
set `comments_key:` to the old issue's title to keep one. Featured
tiles on the Notebook page live in `web/data/featured.ts`.

### Site sections

The home page (`/`) is Setsuna's front door: tagline, mission and two
doorways, one into each side. Names, the mission, each side's pages and door
picture, and the public contact email live in `web/data/site.ts`. Hovering
over Commons or Notebook in the header opens a row with that side's pages;
on touch screens the current side's row shows under the header instead.

- **Setsuna Commons** (`/commons`, `/commons/research`, `/commons/about`):
  the public-interest research, sharing `web/layouts/Commons.astro`. Add
  each monthly release to `episodes` in `web/pages/commons/research.astro`.
  How-to guides are `content/commons-guides/<id>.md`, at `/commons/guides/<id>`;
  scripts they offer for download go in `public/guides/<id>/`. `draft: true`
  keeps one off the live site; `npm run dev` still shows it.
- **Notebook** (`/notebook`): the personal side (the old home page), in
  Travel, Resources and Writing parts. Tiles live in `web/data/featured.ts`,
  which also decides which part a page belongs to (`notebookSection`).
  Rename the Notebook with `personal` in `web/data/site.ts` and the page file.

Every page that uses `web/layouts/Base.astro` follows the visitor's light or
dark setting. Take colors from the variables at the top of
`web/styles/global.css` (`--card-bg`, `--tint`, `--text`, `--primary`,
`--on-primary`...) and a new page works in both. The tools themselves
(`web/tracker/`) are separate pages and stay light.

`<Base description="..." image="/static/img/...">` sets the text and picture
of link previews. Posts use `description:` from their front matter, or else
their opening words and first picture.

Astro drops a line break between text and a tag, so `shared under\n<a ...>`
renders as "shared under<a>". Write `{' '}` at the end of such a line.

Bootstrap-style carousels (`class="carousel"` + `data-bs-slide`) work
without Bootstrap via `web/scripts/carousel.ts`.

### Diagrams

Add `mermaid/<name>.mmd`; reference it as `<img src="/diagrams/<name>.svg">`.

### Trip maps

Add `content/maps/<name>.json` and embed `<iframe src="/map/<name>">`:

```json
{ "title": "Peru 2026", "stops": [
  { "code": "MIA", "name": "Miami", "lat": 25.76, "lng": -80.19 },
  { "code": "BOG", "name": "Bogotá", "lat": 4.71, "lng": -74.07, "layover": true },
  { "code": "CUZ", "name": "Cusco", "lat": -13.53, "lng": -71.97, "label": "right" }
] }
```

### One Year Later (spiritualtech road trip)

`/spiritualtech/one-year-later` is a contribution-style calendar of the trip
(Aug 11, 2024 - Jul 7, 2025) with a day panel and the route map
`/map/road-trip`, all drawn by `public/one-year-later.js` from
`/one-year-later.json`.

- **Day numbers skip side quests.** Side-quest days weren't trip days, so
  Day N is not Aug 11 + N - 1. Look a date up in
  `content/data/one-year-later.csv` (date, trip day, states, overlay places).
- **Posting a day:** add `content/posts/spiritualtech/<N>.html` with
  `order: 100 + N`. The calendar, panel preview and map link it
  automatically (a day counts as posted when that file exists).
- **Changing the data:** edit the CSV (or a day's `videos` in
  `content/data/one-year-later.json`), then run
  `python3 scripts/one_year_later.py` to rebuild the JSON. Map points are
  geocoded once and cached in `one-year-later.geocache.json`; fix a wrong
  point in the script's `OVERRIDES`.

## Tool guides

Each tool's guide is `content/guides/<id>.md` (markdown with `title`,
`tagline` and `tool` in its front matter), shown at `/tools/<id>`.
`/tools/phone` is the shared "put a tool on your phone" guide every tool
guide links to. Once a guide is written, set `guide: true` for that tool
in `web/data/tools.ts`: its Guide link and its `/tools` entry then open
the guide instead of the tool's spot on `/tools`. `draft: true` keeps a
guide out of the build.

The guides' pictures are never taken by hand. `npm run screenshots`
starts the local preview with made-up sample data
(`scripts/screenshots/fixtures.mjs`), opens each scene in
`scripts/screenshots/scenes.mjs` in a headless browser with its clock
pinned to the sample data's date, and saves the pictures to
`build/screenshots/guides/<tool>/<name>.png`; `npm run screenshots --
checklist` takes one tool's. The pictures never go in the repo. On a pull
request that changes the tools or the scenes, GitHub takes them
(`.github/workflows/guides.yml`) and offers them as the
"guide-screenshots" download on the run's page; after the merge, main takes
them again and uploads them to the site's `/static/img/guides/`
(`scripts/upload-guide-files.sh`). Running the site locally shows no guide
pictures. To add a picture, add a scene and link
`/static/img/guides/<tool>/<name>.png` from the guide.

Each guide can open with a short narrated video, built the same way:
`npm run videos -- checklist` takes 1920x1080 stills from the sample data
(`videoFrames` in `scripts/screenshots/scenes.mjs`), draws the simple
cards, has Kokoro (a free, open-source voice) read each scene's line from
`scripts/videos/<tool>.json`, and joins them into
`build/video/guides/<tool>.mp4` with captions (`.vtt`) and a poster.
It needs ffmpeg, espeak-ng and the packages in `scripts/videos/requirements.lock`,
so GitHub usually does it (`.github/workflows/guides.yml`). The videos never
go in the repo. On a pull request that changes a video or its scenes, or that
has the `videos` label, GitHub builds them to watch (the "guide-videos" download on the run's
page), one job per tool side by side. After the merge, main builds them
again and uploads them to the site's `/static/video/guides/`
(`scripts/upload-guide-files.sh`). Running the site locally shows no video. To
change the voice, set `voice` in the tool's JSON. The voice rushes some lines,
so `tts.py` reads the opening one more slowly (`OPENING`, or `opening` in the tool's JSON) and any other that
rushes again to match the rest; the build log shows each line's pace.

`music` in the tool's JSON names a theme in `scripts/videos/music.py`:
original retro game-style music made entirely in code, mixed quietly under
the voice. Scenes marked `"short": true` also make
`build/video/guides/<tool>-short.mp4`, an upright 1080x1920 version under a
minute for Instagram Reels and YouTube Shorts, with the captions drawn on.

## Life hacks

`/hacks` (`web/pages/hacks.astro`) is a public, read-only list of small life
hacks built from `content/hacks.yaml`. The build fails on a missing field, a
bad status or a duplicate id (schema in `web/content.config.ts`).

Fields: `id` (stable, lowercase-dashes, never renamed; also the card's
`#anchor`), `title`, `section` (free-text heading; sections show in the order
of their first entry), `problem` (one line), `how` (steps, `|-` block),
`works_on` (list of what it's actually been tested on), `status`
(`idea | tried | tested | didnt-work`), `added` (YYYY-MM-DD); optional
`tested` (date last tried), `notes`, `caution`, `tags`.

Filtered views can be linked: `/hacks#?section=Cleaning&status=tested&q=ice`.

**Rule for future sessions:** when told "new hack: ...", append an entry (in
its section's group). If it's the same hack tried on something new, update the
existing entry instead: add to `works_on`, bump `tested`, and adjust `status`.
Keep the user's wording for anything that's a result, and ask before marking
something `tested` that they didn't say they tested.

## Deploy

Pushes to `main` run `.github/workflows/ci.yml`, whose site part
(`site.yml`) runs `npm ci`, `npm run build`, then `scripts/deploy.sh`. Pull
requests run the build only. Each pull request or push is one CI run: the
first job (`.github/scripts/changes.py`) decides which parts it needs
(checks, site, guides, Terraform), and **All checks** at the end is green only
if everything that ran passed.

`deploy.sh` uploads pages as extensionless keys with `text/html`, syncs
assets, and never deletes anything from the bucket. To run it by hand:

```bash
npm run build
DRY_RUN=1 ./scripts/deploy.sh   # preview
./scripts/deploy.sh             # BUCKET defaults to offline.kamutiv.com
```

Secrets used by CI: `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`,
`API_ENDPOINT` (the tools' API, injected into the tool pages at build).
Variables: `EMAIL_QUERY_ENDPOINT` (Passaround) and `BILLING_ENDPOINT`.

| Name | On the site's domain | Direct (works too, with more requests) |
|---|---|---|
| `API_ENDPOINT` | `https://setsunaya.com/api/tools/tracker` | lifegrowth's `api_endpoint` output |
| `EMAIL_QUERY_ENDPOINT` | `https://setsunaya.com/api/looseleaf` | email-query's `api_endpoint` output |
| `BILLING_ENDPOINT` | `https://setsunaya.com/api/billing` | billing's `api_endpoint` output |

The `/api/*` paths are CloudFront's (`infra/site/main.tf`). Rebuild the site
after changing one (Actions → CI → Run workflow).

## History

Until late 2026 this repo was `nlp-web`: a Flask app (EC2 + RDS) with a
React/MUI front-end, later exported to S3 via `static.sh` + docker. All of
that is in git history before the `revamp/slim-down` branch.

## License

- **Code**, all of it, including the tools: [MIT](LICENSE), Copyright (c) 2026 nickumia. Run your own copy for free; a subscription is only for using the copy hosted at setsunaya.com.
- **Setsuna Commons writing** (`web/pages/commons.astro` and `web/pages/commons/`): [CC BY 4.0](LICENSE-CONTENT). Credit it as "by nickumia, setsunaya.com".
- **Guides and reference material**: also [CC BY 4.0](LICENSE-CONTENT). That's `content/guides/`, `content/commons-guides/`, `content/hacks.yaml`, `content/nutrition/`, `content/maps/`, the road trip data (`content/data/one-year-later.*`), `docs/` and `mermaid/`.
- **The Notebook** is nickumia's personal writing: © nickumia, all rights reserved. That's `content/posts/`, the resume and NLP text (`resume.json`, `realms.json` and `syntax.json` in `content/data/`), and the words on the Notebook's pages in `web/`.
- **The Setsuna name, logo, story, mission and tagline**, and any other words on the site not listed above: © nickumia, all rights reserved. Setsuna Commons uses them with permission.
- **Photos, logos and other images** in `public/static/img/` are not covered by either license. Some are other people's logos or show other people, so they stay all rights reserved.
