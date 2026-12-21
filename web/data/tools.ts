// Private tools: pages behind Google sign-in (see web/tracker/render.ts).
// Listed on /tools and in the site footer's Tools column (with a link to
// /request), and in the tools' own navbar. Add new tools here.
//
//   id           matches the page (/checklist) and the billing API's tool id
//   description  one line, said to the visitor ("you"); also the sign-in
//                screen's blurb unless the page passes its own
//   guide        set to true once content/guides/<id>.md exists and is
//                published at /tools/<id>. Until then the tool's Guide link
//                opens its entry on /tools, so the link always works.
//
// Archived (still built and reachable by URL, just not listed): /tracker and
// /analytics, the life growth tracker. See content/posts/thoughts-on-life-tracking.html.
export interface Tool {
  id: string;
  name: string;
  link: string;
  description: string;
  guide?: boolean;
}

export const tools: Tool[] = [
  { id: 'checklist', name: 'Checklist', link: '/checklist', description: 'Recurring life maintenance: what has come around, with no deadlines.', guide: true },
  { id: 'energy', name: 'Energy', link: '/energy', description: 'Quick check-ins of how connected you feel, and the running total over time.', guide: true },
  { id: 'talks', name: 'Handout', link: '/talks', description: 'Email lists for talk materials: one link and QR code per talk.', guide: true },
  { id: 'nutrition', name: 'Nutrition', link: '/nutrition', description: 'A daily food and habit checklist, with totals against your targets and history.' },
  { id: 'reach', name: 'Reach', link: '/reach', description: 'How much reaches you from social sites and chats, counted from your own data downloads.' },
];

// Where a tool's Guide link goes: its guide page once it has one, otherwise
// its entry on /tools.
export const guideHref = (t: Tool) => (t.guide ? `/tools/${t.id}` : `/tools#${t.id}`);

export const toolByName = (name: string) => tools.find((t) => t.name === name);
