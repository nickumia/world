// Site-wide names and wording, kept in one place so a rename is one edit.

export const site = {
  name: 'Setsuna',
  tagline: 'More in every moment.',
  mission:
    'The moments that define us are often overlooked. Setsuna helps people catch them as they happen, ' +
    'in themselves and with each other, and use their sparks as reference points for what comes next.',
  // Public contact for Setsuna (shown on /commons and in the footer). Left
  // empty, the contact lines are simply not rendered. The address is
  // received and forwarded by infra/site (mail.tf).
  contactEmail: 'hello@setsunaya.com',
  repo: 'https://github.com/nickumia/world',
};

// The public-interest research side of the site. `image` fills the top of
// its doorway on the home page (a 5:4 crop, see public/static/img/doors).
export const commons = {
  name: 'Setsuna Commons',
  link: '/commons',
  // Under its doorway on the home page: about as long as the Notebook's line.
  doorLine: 'Research on noticing the moments we’d otherwise miss, open to everyone.',
  // The grant kit's one-line summary, word for word (see data/commons.ts):
  // link previews and the top of /commons.
  blurb:
    'Technology shapes people faster than they learn to shape it. Setsuna Commons studies how people ' +
    'grow the awareness to notice the moments they’d otherwise miss, starting from a year of conversations ' +
    'across all 50 states, and offers free, hands-on tech help. All of it is open.',
  image: '/static/img/doors/commons.jpg',
  // Sub-navigation shown on every Commons page.
  pages: [
    { name: 'Overview', link: '/commons' },
    { name: 'Research', link: '/commons/research' },
    { name: 'Letters', link: '/commons/letters' },
    { name: 'Work with me', link: '/commons/work-with-me' },
    { name: 'About', link: '/commons/about' },
  ],
};

// The personal side of the site: the old home page (travel, resources,
// writing). Change `name` and `link` here to rename it; `link` is also its
// page file (web/pages/notebook.astro -> /notebook). The section links
// point at the headings on that page; which one a post belongs to is
// worked out in notebookSection() below.
export const personal = {
  name: 'Notebook',
  link: '/notebook',
  blurb: 'Writing, travel and notes from nickumia: the road trip, trips abroad, ideas and resources.',
  image: '/static/img/doors/notebook.jpg',
  pages: [
    { name: 'Overview', link: '/notebook' },
    { name: 'Travel', link: '/notebook#travel' },
    { name: 'Resources', link: '/notebook#resources' },
    { name: 'Writing', link: '/notebook#writing' },
    { name: 'About nickumia', link: '/kumia' },
  ],
};

// Header links, left to right.
export const nav = [
  { name: 'Commons', link: commons.link },
  { name: personal.name, link: personal.link },
];
