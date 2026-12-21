// Letters from the Edge: nickumia's letters from the SpiritualTech work,
// written to read on your own. Each letter is a page under
// web/pages/commons/letters/; add it here too (newest last) so the
// Letters page lists it.

export const letters = {
  name: 'Letters from the Edge',
  link: '/commons/letters',
};

export const letterList: { number: number; title: string; link: string; date: string; summary: string }[] = [
  {
    number: 1,
    title: 'The future is where you are',
    link: '/commons/letters/the-future-is-where-you-are',
    date: 'December 25, 2026',
    summary: 'Four steps from the road trip that you can read and try on your own, and where the work goes next.',
  },
];

// Letter 1's references, in APA 7 order (same author and year, ordered by
// date, so 2024a is the earliest). In-text citations use `key`; video IDs
// come from content/data/one-year-later.json, except the Austin video,
// which isn't a numbered trip day there.
export const letter1Sources: { key: string; year: string; date: string; title: string; video?: string; kind: string }[] = [
  { key: 'austin', year: '2024a', date: '2024a, October 11', title: 'Sharing energy through values based technology', video: '3c9W5nHp5Qk', kind: 'Video' },
  { key: 'day67', year: '2024b', date: '2024b, October 18', title: 'Day 67: Overcoming the distractions of technology', video: 'x8OfVKoS3zc', kind: 'Video' },
  { key: 'day69', year: '2024c', date: '2024c, October 20', title: 'Day 69: Small towns, big cities, connecting people to value', video: 'rZlrQbbSUfo', kind: 'Video' },
  { key: 'day70', year: '2024d', date: '2024d, October 21', title: 'Day 70: The two sides of applying technology', video: '9VzF7RwNp6A', kind: 'Video' },
  { key: 'day79', year: '2024e', date: '2024e, October 30', title: 'Day 79: Cities.. jobs.. mental health.. reality.. being over the BS', video: 'k8H_84GNGVY', kind: 'Video' },
  { key: 'day82', year: '2024f', date: '2024f, November 2', title: 'Day 82: Inspiring and changing your life proactively', video: 'X63LJyOPSds', kind: 'Video' },
  { key: 'day108', year: '2024g', date: '2024g, November 28', title: 'Day 108: The technological disconnect between money and value', video: '2eBFXiX4zsk', kind: 'Video' },
  { key: 'answers', year: '2026', date: '2026, December 20', title: 'Answers to ten open questions from the SpiritualTech trip', kind: 'Unpublished manuscript' },
];
