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
  { id: 'talks', name: 'Looseleaf', link: '/talks', description: 'A sign-up sheet for your talk: the audience leaves an email, and you send the materials yourself.',
    story: "At the end of a talk, a sheet of paper makes its way around the room, and anyone who wants the slides writes down an email. That sheet never found a worthy digital equivalent. Looseleaf is one, and the sending stays with you.",
    moment: "“Can you share that with me?” in a room full of strangers.",
    guide: true, status: 'open' },
  { id: 'nutrition', name: 'Nutrition', link: '/nutrition', description: 'Tick what you ate and drank, and see at a glance what’s falling short of your own targets.',
    story: "It began with a single question: am I getting enough protein? Everything else accrued from there, one question at a time. Start with your own question, and add the next when it arrives.",
    moment: "Noticing what's running low while there's still time in the day.",
    guide: true, status: 'beta' },
  { id: 'checklist', name: 'Checklist', link: '/checklist', description: 'Life’s recurring upkeep, brought back into view when it’s due, with no deadlines to miss.',
    story: "A calendar reminder gets swiped away; a to-do list forgets a task the moment it’s ticked. Checklist keeps a memory of when you last did each thing, and returns it to view when it’s due again.",
    moment: "“Wait, when did I last do that?”",
    guide: true, status: 'open' },
  { id: 'fitness', name: 'Fitness', link: '/fitness', description: 'Every set you log, how far each part of your body has come, and what comes next.',
    story: "Most fitness trackers record what you did. This one also tells you where you stand and what’s next. You log one set at a time, and the progression is worked out for you.",
    moment: "“I could do a harder one now.”",
    guide: true, status: 'closed' },
  { id: 'energy', name: 'Energy', link: '/energy', description: 'One-tap check-ins on how connected you feel, accumulating into a line you can look back on.',
    story: "It grew out of my life tracker, which had become too elaborate. I kept the question about energy and let the rest fall away: compared to my last check-in, do I feel more connected, or less?",
    moment: "“Can I make the life I want real?”",
    guide: true, status: 'closed' },
];

// Where a tool's Guide link goes: its guide page once it has one, otherwise
// its entry on /tools.
export const guideHref = (t: Tool) => (t.guide ? `/tools/${t.id}` : `/tools#${t.id}`);

// Where a tool's Feedback link goes (#233): the end of its guide, which offers
// the GitHub forms and email. Without a guide, straight to the forms.
export const feedbackHref = (t: Tool) => (t.guide ? `/tools/${t.id}#feedback` : `${site.repo}/issues/new/choose`);

export const toolByName = (name: string) => tools.find((t) => t.name === name);
