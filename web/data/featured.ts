
// Notebook image tiles (was the `images` array in jsx/home_main.js), in two
// groups: trips, and reference pages. `width` applies on desktop and each
// row should add up to 100%; tiles are full width on small screens.
export const travel = [
  { url: '/static/img/2026_guatemala.jpg', title: 'Guatemala 2026', width: '35%', link: '2026-guatemala' },
  { url: '/static/img/2026_peru.jpg', title: 'Peru 2026', width: '35%', link: '2026-peru' },
  { url: '/static/img/road_trip_main.jpg', title: 'US Road Trip 2024 - 2025', width: '30%', link: 'spiritual-tech' },
  { url: '/static/img/2025_vietnam.jpg', title: 'Vietnam 2025', width: '25%', link: '2025-vietnam' },
  { url: '/static/img/20231221_204447_optimized.jpg', title: 'New York 2023', width: '25%', link: '2023-new-york' },
  { url: '/static/img/20231020_142059_optimized.jpg', title: 'London 2023', width: '25%', link: '2023-london' },
  { url: '/static/img/vlogging.png', title: 'Vlogging!', width: '25%', link: 'https://www.youtube.com/@nickumia' },
];

export const resources = [
  { url: '/static/img/financial_background.jpg', title: 'Financial Resources', width: '50%', link: 'financial' },
  { url: '/static/img/spiritual_background.jpg', title: 'Hinduism + Spiritual Resources', width: '50%', link: 'spiritual' },
];

// Small pill links under the resource tiles: reference pages worth reaching
// without scrolling to the writing list. Listed here, they're left out of
// the writing list (like tiles).
export const quickLinks = [
  { title: 'Ideas', link: 'ideas' },
  { title: 'Hacks', link: 'hacks' },
  { title: 'NLP', link: 'nlp' },
];

// The about page, reached from the Notebook's sub-navigation instead of a tile.
export const about = { title: 'Kumia', link: 'kumia' };

// Data-driven pages listed in the Notebook's Writing list alongside
// posts. Same order scale as posts: 1 = oldest, higher = newer.
export const extraListed = [
  { id: 'natural', name: 'Natural', order: 9 },
  { id: 'language', name: 'Language', order: 8 },
  { id: 'processing', name: 'Processing', order: 7 },
  { id: 'kumia', name: 'Kumia', order: 6 },
  { id: 'privacy', name: 'Privacy', order: 1 },
];

// Which Notebook section a page belongs to, for the sub-navigation:
// trips (and the road trip's own pages) are Travel, reference pages are
// Resources, the about page is About, everything else is Writing.
export function notebookSection(id: string): string {
  if (id === 'notebook') return 'Overview';
  if (id === about.link) return 'About nickumia';
  if (travel.some((t) => t.link === id) || id.startsWith('spiritualtech') || id.startsWith('map/')) return 'Travel';
  if ([...resources, ...quickLinks].some((r) => r.link === id) || id === 'financial' || id === 'spiritual') return 'Resources';
  return 'Writing';
}
