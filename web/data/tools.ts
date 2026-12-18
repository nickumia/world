// Private tools: pages behind Google sign-in (see web/tracker/render.ts).
// Listed on /tools and in the site footer's Tools column (with a link to
// /request), and in the tools' own navbar. Add new tools here.
//
// Archived (still built and reachable by URL, just not listed): /tracker and
// /analytics, the life growth tracker. See content/posts/thoughts-on-life-tracking.html.
export const tools = [
  { name: 'Checklist', link: '/checklist', description: 'Recurring life maintenance: what has come around, no deadlines.' },
  { name: 'Energy', link: '/energy', description: 'Quick check-ins of how connected I feel, and the running total over time.' },
  { name: 'Talks', link: '/talks', description: 'Email lists for talk materials: one link and QR code per talk.' },
  { name: 'Nutrition', link: '/nutrition', description: 'Daily food & habit checklist, totals against targets, history.' },
];
