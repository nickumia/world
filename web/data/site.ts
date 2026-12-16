// Site-wide names and wording, kept in one place so a rename is one edit.

export const site = {
  name: 'Setsuna',
  tagline: 'More than what you live.',
  mission:
    'The moments that define us are often overlooked. Setsuna helps people catch them as they happen, ' +
    'in themselves and with each other, and use their sparks as reference points for what comes next.',
  // Public contact for Setsuna Commons (shown on /commons and in the footer).
  // Left empty, the contact lines are simply not rendered. The address is
  // received and forwarded by infra/mail.
  contactEmail: 'hello@setsunaya.com',
};

// The personal side of the site: the old home page (travel tiles, posts).
// Change `name` and `link` here to rename it; `link` is also its page file
// (web/pages/notebook.astro -> /notebook).
export const personal = {
  name: 'Notebook',
  link: '/notebook',
  blurb: 'Writing, travel and notes from nickumia: the road trip, trips abroad, ideas and resources.',
};

export const commons = {
  name: 'Setsuna Commons',
  link: '/commons',
  blurb:
    'Open research on the overlooked moments that shape people’s lives, starting with conversations recorded on the SpiritualTech road trip.',
};

// Header links, left to right.
export const nav = [
  { name: 'Commons', link: commons.link },
  { name: personal.name, link: personal.link },
];
