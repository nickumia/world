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

// Data-driven pages that appeared in the old "Explore More" list alongside
// posts (from static.sh content_pages). Order values match static.sh.
export const extraListed = [
  { id: 'natural', name: 'Natural', order: 91009 },
  { id: 'language', name: 'Language', order: 91010 },
  { id: 'processing', name: 'Processing', order: 91011 },
  { id: 'kumia', name: 'Kumia', order: 91012 },
  { id: 'privacy', name: 'Privacy', order: 91017 },
];
