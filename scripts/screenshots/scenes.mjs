// What the guide screenshots show. Each scene opens a page, gets it into the
// state a guide talks about, and saves one picture to
// public/static/img/guides/<tool>/<name>.png. A guide shows one with
//   ![What the picture shows](/static/img/guides/checklist/list.png)
// To add a picture: add a scene here, run `npm run screenshots`, and link it.
//
// size: 'desktop' (1280 wide) or 'phone' (390 wide, drawn at 2x).
// clip: a selector to picture just that part of the page.
// fullPage: the whole page, not just the first screenful.
// setup(page): clicks and waits that get the page ready.

export const scenes = [
  {
    tool: 'checklist', name: 'list', size: 'desktop', path: '/checklist', fullPage: true,
    note: "What's due, at a glance: open items on top, the rest waiting their turn.",
    setup: async (page) => { await page.waitForSelector('#list .row'); },
  },
  {
    tool: 'checklist', name: 'list-phone', size: 'phone', path: '/checklist',
    note: 'The same list on a phone.',
    setup: async (page) => { await page.waitForSelector('#list .row'); },
  },
  {
    tool: 'checklist', name: 'add-item', size: 'phone', path: '/checklist', clip: '#editor',
    note: 'Adding an item: a name and how often it comes around.',
    setup: async (page) => {
      await page.waitForSelector('#list .row');
      await page.click('#add');
      await page.waitForSelector('#editor[open]');
      await page.type('#f-name', 'Change the fridge water filter');
      await page.$eval('#f-days', (e) => { e.value = '180'; });
    },
  },
  {
    tool: 'checklist', name: 'space', size: 'desktop', path: '/checklist',
    note: 'A space keeps a bigger effort apart from the everyday list.',
    setup: async (page) => {
      await page.waitForSelector('[data-space]');
      await page.click('[data-space]');
      await page.waitForFunction(() => !document.querySelector('[data-space]'));
    },
  },
  {
    tool: 'talks', name: 'list', size: 'desktop', path: '/talks',
    note: 'Your talks, and a new one started with just a title.',
    setup: async (page) => {
      await page.waitForSelector('#talks .talk-row');
      await page.type('#new-title', 'How I plan a week without a calendar');
      await page.$eval('#new-title', (e) => e.blur());   // no focus ring or caret mid-frame
    },
  },
  {
    tool: 'talks', name: 'talk', size: 'desktop', path: '/talks',
    note: "One talk: its link and QR code, and who's signed up.",
    setup: async (page) => {
      await page.waitForSelector('#talks .talk-row');
      await page.evaluate(() => [...document.querySelectorAll('#talks .talk-row')]
        .find((r) => r.textContent.includes('Tools that respect your time')).click());
      await page.waitForFunction(() => !document.getElementById('detail-view').hidden
        && document.getElementById('d-qr').childElementCount > 0);
    },
  },
  {
    tool: 'talks', name: 'sign-up', size: 'phone', path: '/talk?t=tools-that-respect-your-time-k3m9p',
    note: 'What your audience sees after scanning the code.',
    setup: async (page) => { await page.waitForFunction(() => document.body.innerText.includes('Tools that respect your time')); },
  },
];
