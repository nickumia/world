// Private tools: pages behind Google sign-in (see web/tracker/render.ts).
// Listed on /tools (named the Desk) and in the site footer's Desk column (with a link to
// /subscribe), and in the tools' own navbar. Add new tools here;
// the Desk shows them in this order.
//
//   id           matches the page (/checklist) and the billing API's tool id
//   description  one line, said to the visitor ("you"); also the sign-in
//                screen's blurb unless the page passes its own
//   story        where the tool came from, in two or three short sentences, on
//                its Desk row (#235 to #238). Condensed from "Why it exists"
//                in its guide; the row's headline is the guide's tagline.
//   moment       the small moment the tool helps someone catch, which is how
//                it ties back to the Setsuna story (/story)
//   guide        set to true once content/guides/<id>.md exists and is
//                published at /tools/<id>. Until then the tool's Guide link
//                opens its entry on /tools, so the link always works.
//   status       who can get in, shown as a label on its Desk row:
//                open (anyone can subscribe), beta (invited testers only)
//                or closed (not open to others). Keep it in step with the
//                billing API's closed list and the guide's beta/closed flag.
//   accent       the tool's own color, a CSS variable from styles/global.css
//                (--tool-<id>): its icon tile, headline and Guide panel.
//
// A new tool also goes in the "Tool" lists in .github/ISSUE_TEMPLATE and
// .github/workflows/label_tool.yml, with a "Tool: <name>" label on GitHub.
//
// Archived (still built and reachable by URL, just not listed): /tracker and
// /analytics, the life growth tracker. See content/posts/thoughts-on-life-tracking.html.
import { site } from './site';

export interface Tool {
  id: string;
  name: string;
  link: string;
  description: string;
  story: string;
  moment: string;
  guide?: boolean;
  status: 'open' | 'beta' | 'closed';   // required, so a new tool is never shown as open by accident
}

export const statusLabel: Record<Tool['status'], string> = {
  open: 'Open to new people',
  beta: 'Invite only',
  closed: 'Not open to others',
};

export const accentVar = (t: Tool) => `var(--tool-${t.id}, var(--primary))`;

export const tools: Tool[] = [
  { id: 'talks', name: 'Looseleaf', link: '/talks', description: 'A sign-up sheet for your talk: people leave an email, and you send them the materials.',
    story: "You give a talk, pass a sheet of paper around, and people who want the slides write down their email. That sheet never got a good digital version. Looseleaf is meant to be one, and you still send the materials yourself.",
    moment: "“Can you share that with me?” in a room full of strangers.",
    guide: true, status: 'open' },
  { id: 'nutrition', name: 'Nutrition', link: '/nutrition', description: 'A daily food and habit checklist, with totals against your targets and history.',
    story: "It started with a single question: am I getting enough protein? Everything else grew from there, one question at a time. Start with your one question, and add the next when you have it.",
    moment: "Noticing what's running low while there's still time in the day.",
    guide: true, status: 'beta' },
  { id: 'checklist', name: 'Checklist', link: '/checklist', description: 'Recurring life maintenance: what has come around, with no deadlines.',
    story: "A calendar reminder gets swiped away, and a to-do list forgets a task the moment you tick it. Checklist remembers when you last did each thing, and brings it back when it's due again.",
    moment: "“Wait, when did I last do that?”",
    guide: true, status: 'open' },
  { id: 'energy', name: 'Energy', link: '/energy', description: 'Quick check-ins of how connected you feel, and the running total over time.',
    story: "It grew out of my life tracker, which became too complex. I kept the question about energy and let the rest go: compared to the last time I checked in, do I feel more connected or less?",
    moment: "“Can I make the life I want real?”",
    guide: true, status: 'closed' },
  { id: 'reach', name: 'Reach', link: '/reach', description: 'A map of what reaches you from social sites and chats, and how loudly, drawn from your own data downloads.',
    story: "In my first letter I asked you to imagine a map of your entire digital life, where the closer a place is, the louder it reaches you. Reach draws that map from your own numbers. It counts what arrives and never reads what it says.",
    moment: "“What is reaching me, and how loudly?”",
    status: 'closed' },
];

// Where a tool's Guide link goes: its guide page once it has one, otherwise
// its entry on /tools.
export const guideHref = (t: Tool) => (t.guide ? `/tools/${t.id}` : `/tools#${t.id}`);

// Where a tool's Feedback link goes (#233): the end of its guide, which offers
// the GitHub forms and email. Without a guide, straight to the forms.
export const feedbackHref = (t: Tool) => (t.guide ? `/tools/${t.id}#feedback` : `${site.repo}/issues/new/choose`);

export const toolByName = (name: string) => tools.find((t) => t.name === name);
