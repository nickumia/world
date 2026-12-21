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
};

// The public-interest research side of the site. `image` fills the top of
// its doorway on the home page (a 5:4 crop, see public/static/img/doors).
export const commons = {
  name: 'Setsuna Commons',
  link: '/commons',
  blurb:
    'Research on the overlooked moments that shape people’s lives, shared freely with everyone. ' +
    'It starts with conversations from the SpiritualTech road trip.',
  image: '/static/img/doors/commons.jpg',
  // Sub-navigation shown on every Commons page.
  // Where people can give to the Commons (any amount, nothing locked). Left
  // empty, the giving line and its link are not rendered.
  giveLink: '',
  giveText:
    'Knowledge here is free, and it always will be. If something here helped you and you’d like ' +
    'to give back, give whatever feels right. Gifts aren’t tax-deductible yet, and the Commons is ' +
    'working on that.',
  pages: [
    { name: 'Overview', link: '/commons' },
    { name: 'Research', link: '/commons/research' },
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
