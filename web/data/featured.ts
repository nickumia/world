// Home page image tiles (was the `images` array in jsx/home_main.js).
// `width` applies on desktop; tiles are full width on small screens.
export const featured = [
  { url: '/static/img/2026_guatemala.jpg', title: 'Guatemala 2026', width: '35%', link: '2026-guatemala' },
  { url: '/static/img/2026_peru.jpg', title: 'Peru 2026', width: '35%', link: '2026-peru' },
  { url: '/static/img/20231014_143134_optimized.jpg', title: 'Kumia', width: '30%', link: 'kumia' },
  { url: '/static/img/2025_vietnam.jpg', title: 'Vietnam 2025', width: '25%', link: '2025-vietnam' },
  { url: '/static/img/20231221_204447_optimized.jpg', title: 'New York 2023', width: '25%', link: '2023-new-york' },
  { url: '/static/img/vlogging.png', title: 'Vlogging!', width: '25%', link: 'https://www.youtube.com/@nickumia' },
  { url: '/static/img/20231020_142059_optimized.jpg', title: 'London 2023', width: '25%', link: '2023-london' },
  { url: '/static/img/road_trip_main.jpg', title: 'US Road Trip 2024 - 2025', width: '30%', link: 'spiritual-tech' },
  { url: '/static/img/financial_background.jpg', title: 'Financial Resources', width: '35%', link: 'financial' },
  { url: '/static/img/spiritual_background.jpg', title: 'Hinduism + Spiritual Resources', width: '35%', link: 'spiritual' },
];

// Small pill links under the home tagline: reference pages worth reaching
// without scrolling past the tiles. Listed here, they're left out of the
// "Explore More" list (like featured tiles).
export const quickLinks = [
  { title: 'Ideas', link: 'ideas' },
  { title: 'Hacks', link: 'hacks' },
  { title: 'NLP', link: 'nlp' },
];

// Data-driven pages that appeared in the old "Explore More" list alongside
// posts. Same order scale as posts: 1 = oldest, higher = newer.
export const extraListed = [
  { id: 'natural', name: 'Natural', order: 9 },
  { id: 'language', name: 'Language', order: 8 },
  { id: 'processing', name: 'Processing', order: 7 },
  { id: 'kumia', name: 'Kumia', order: 6 },
  { id: 'privacy', name: 'Privacy', order: 1 },
];
