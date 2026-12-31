// What the guide screenshots show. Each scene opens a page, gets it into the
// state a guide talks about, and saves one picture to
// build/screenshots/guides/<tool>/<name>.png, which the site serves as
// /static/img/guides/<tool>/<name>.png once main uploads it. A guide shows one with
//   ![What the picture shows](/static/img/guides/checklist/list.png)
// To add a picture: add a scene here, run `npm run screenshots`, and link it.
//
// size: 'desktop' (1280 wide) or 'phone' (390 wide, drawn at 2x).
// clip: a selector to picture just that part of the page.
// fullPage: the whole page, not just the first screenful.
// setup(page): clicks and waits that get the page ready.

// The energy page, once its running total has loaded.
const energyReady = (page) => page.waitForFunction(() => /\d/.test(document.getElementById('total')?.textContent || ''));
async function energyTimeline(page) {   // every check-in so far
  await energyReady(page);
  await page.click('[data-tab="timeline"]');
  await page.click('[data-range="0"]');
  await page.waitForSelector('#chart circle');
}

// The nutrition page, once the log has loaded and the bar is drawn.
const nutritionReady = (page) => page.waitForFunction(() => /\d+\s*\/ 100/.test(document.getElementById('hp')?.textContent || ''));

// One of setup's five steps (3: which nutrients to follow, 5: starring foods).
// Reached the way a person would, so it saves as it goes (the same choices).
async function nutritionSetup(page, last) {
  await nutritionPlan(page);
  await page.$eval('#rerun-setup', (e) => e.click());
  for (let step = 2; step <= last; step++) {
    await page.$eval('#setup-next', (e) => e.click());
    await page.waitForFunction((n) => document.getElementById('setup-step').textContent.startsWith(`Step ${n} `)
      && !document.getElementById('setup-next').disabled, {}, step);
  }
  await page.evaluate(() => { document.activeElement?.blur(); window.scrollTo(0, 0); });
}
async function nutritionPlan(page) {
  await nutritionReady(page);
  await page.click('[data-tab="plan"]');
  await page.waitForSelector('#targets-list [data-edit]');
}

// The fitness page, once the body is drawn; and its dialog, on one activity.
// It remembers its last view, so each picture starts from the same one; and
// the Add button stays in its place instead of floating over the picture.
async function fitnessReady(page) {
  await page.waitForSelector('#figs svg');
  await page.addStyleTag({ content: '#add{position:static!important}' });
  await page.click('#mode [data-v="strength"]');
  await page.$eval('[data-tab="activity"]', (e) => e.click());
}
async function fitnessAdd(page, activity) {
  await fitnessReady(page);
  await page.click('#add');
  if (activity) await page.click(`[data-do="choose"][data-a="${activity}"]`);
  await page.waitForSelector('#dlg[open]');
}
async function fitnessLevel(page) {   // Find my level, filled in
  await fitnessReady(page);
  await page.$eval('[data-tab="progress"]', (e) => e.click());
  await page.$eval('[data-do="baseline"][data-a="squat"]', (e) => e.click());
  await page.$eval('[data-do="base-step"][data-as="Split squat"]', (e) => e.click());
  await page.$eval('[data-do="base-long"][data-as="Full squat"]', (e) => e.click());
  await page.$eval('#n', (e) => { e.value = '8'; });
  await page.$eval('#e', (e) => { e.value = '30'; });
}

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
        .find((r) => r.textContent.includes('A tour of the Setsuna tools')).click());
      await page.waitForFunction(() => !document.getElementById('detail-view').hidden
        && document.getElementById('d-qr').childElementCount > 0);
    },
  },
  {
    tool: 'talks', name: 'sign-up', size: 'phone', path: '/talk?t=setsuna-tools-tour-k3m9p',
    note: 'What your audience sees after scanning the code.',
    setup: async (page) => { await page.waitForFunction(() => document.body.innerText.includes('A tour of the Setsuna tools')); },
  },
  {
    tool: 'energy', name: 'check-in', size: 'phone', path: '/energy',
    note: 'A check-in: one tap, compared to the last one, with flow marked on its own.',
    setup: energyReady,
  },
  {
    tool: 'energy', name: 'timeline', size: 'desktop', path: '/energy',
    note: 'Two weeks of check-ins as a running total, with the stretches in flow shaded.',
    setup: energyTimeline,
  },
  {
    tool: 'nutrition', name: 'today-phone', size: 'phone', path: '/nutrition',
    note: 'Today: the bar, fluids, and what is running low.',
    setup: nutritionReady,
  },
  {
    tool: 'nutrition', name: 'status', size: 'desktop', path: '/nutrition', clip: '#tab-today > div:has(#hp)',
    note: 'The bar with its numbers open.',
    setup: async (page) => {
      await nutritionReady(page);
      await page.click('#hp-toggle');
      await page.waitForSelector('#totals:not(.hidden)');
    },
  },
  {
    tool: 'nutrition', name: 'targets', size: 'desktop', path: '/nutrition', clip: '#targets-list',
    note: "Daily targets in the person's own order, the rest switched off.",
    setup: nutritionPlan,
  },
  {
    tool: 'nutrition', name: 'setup', size: 'phone', path: '/nutrition',
    note: 'Setup, step 3: which nutrients to follow.',
    setup: (page) => nutritionSetup(page, 3),
  },
  {
    tool: 'fitness', name: 'body-phone', size: 'phone', path: '/fitness',
    note: 'The body: shade for the weight moved, outline for how recently you worked it.',
    setup: fitnessReady,
  },
  {
    tool: 'fitness', name: 'add-set', size: 'phone', path: '/fitness', clip: '#dlg',
    note: 'Adding a set, with every level listed and yours picked.',
    setup: (page) => fitnessAdd(page, 'pushup'),
  },
  {
    tool: 'fitness', name: 'level', size: 'phone', path: '/fitness',
    note: 'Find my level: the hardest version, and the most in one set.',
    setup: fitnessLevel,
  },
  {
    tool: 'fitness', name: 'progress', size: 'desktop', path: '/fitness', clip: '#main .card',
    note: 'Each activity: the step you are on, your last and best, and what comes next.',
    setup: async (page) => { await fitnessReady(page); await page.$eval('[data-tab="progress"]', (e) => e.click()); },
  },
];

// Stills for the guide videos (scripts/videos.mjs, scripts/videos/<tool>.json
// names them by `name`). Taken in a 960x540 window at 2x, so the tool fills
// a 1920x1080 video frame, into build/video/frames/<tool>/<name>.png, never
// committed. They read the sample data and change nothing.
const rowId = (page, name) => page.$$eval('.row[data-id]', (rows, n) =>
  rows.find((r) => r.textContent.includes(n))?.dataset.id, name);
const center = (page, sel) => page.$eval(sel, (e) => e.scrollIntoView({ block: 'center' }));
const listReady = (page) => page.waitForSelector('#list .row');
const ring = (page, sel) => page.$$eval(sel, (els) => els.forEach((e) => {
  e.style.outline = '3px solid #c9a227'; e.style.outlineOffset = '3px';
}));
const talksReady = (page) => page.waitForSelector('#talks .talk-row');
async function openTour(page) {   // the sample talk's own page
  await talksReady(page);
  await page.evaluate(() => [...document.querySelectorAll('#talks .talk-row')]
    .find((r) => r.textContent.includes('A tour of the Setsuna tools')).click());
  await page.waitForFunction(() => !document.getElementById('detail-view').hidden
    && document.getElementById('d-qr').childElementCount > 0);
}

async function fitnessBody(page) {   // the body fills the frame
  await page.waitForSelector('#figs svg');
  if (await page.evaluate(() => innerWidth > innerHeight)) await page.addStyleTag({ content: '.bodybox{zoom:.82}' });
  await page.$eval('.bodybox', (e) => window.scrollTo(0, e.getBoundingClientRect().top + window.scrollY - 12));
}

export const videoFrames = [
  { tool: 'checklist', name: 'list', size: 'video', path: '/checklist', setup: listReady },
  {
    tool: 'checklist', name: 'add', size: 'video', path: '/checklist',
    setup: async (page) => {
      await listReady(page);
      await page.click('#add');
      await page.waitForSelector('#editor[open]');
      await page.type('#f-name', 'Change the fridge water filter');
      await page.$eval('#f-days', (e) => { e.value = '180'; });
      await page.$eval('#f-name', (e) => e.blur());
    },
  },
  {
    tool: 'checklist', name: 'overdue', size: 'video', path: '/checklist',
    setup: async (page) => {
      await listReady(page);
      await center(page, `.row[data-id="${await rowId(page, 'Pay the water bill')}"]`);
    },
  },
  {
    tool: 'checklist', name: 'obe', size: 'video', path: '/checklist',
    setup: async (page) => {
      await listReady(page);
      const id = await rowId(page, 'Return the library books');
      await center(page, `.row[data-id="${id}"]`);
      await page.hover(`[data-obe="${id}"]`);
    },
  },
  {
    // The everyday list, where the whole move is one quiet row (ringed).
    tool: 'checklist', name: 'space-row', size: 'video', path: '/checklist',
    setup: async (page) => {
      await page.waitForSelector('[data-space]');
      await listReady(page);
      await page.$eval('[data-space]', (e) => {
        e.style.outline = '3px solid #c9a227'; e.style.outlineOffset = '3px'; e.style.borderRadius = '12px';
        window.scrollTo(0, Math.max(0, e.getBoundingClientRect().top + window.scrollY - 120));
      });
    },
  },
  {
    tool: 'checklist', name: 'space', size: 'video', path: '/checklist',
    setup: async (page) => {
      await page.waitForSelector('[data-space]');
      await page.click('[data-space]');
      await page.waitForFunction(() => !document.querySelector('[data-space]'));
    },
  },
  {
    tool: 'checklist', name: 'share', size: 'video', path: '/checklist',
    setup: async (page) => {
      await listReady(page);
      await page.click(`[data-edit="${await rowId(page, 'Call Grandma')}"]`);
      await page.waitForSelector('#editor[open]');
      await page.$eval('#f-share-wrap', (e) => e.scrollIntoView({ block: 'center' }));
    },
  },
  {
    // Talks: starting a talk is just a title.
    tool: 'talks', name: 'new', size: 'video', path: '/talks',
    setup: async (page) => {
      await talksReady(page);
      await page.type('#new-title', 'How I plan a week without a calendar');
      await page.$eval('#new-title', (e) => e.blur());
      await ring(page, '#create-form');
    },
  },
  {
    // The QR code full screen, ready for the last slide.
    tool: 'talks', name: 'qr', size: 'video', path: '/talks',
    setup: async (page) => {
      await openTour(page);
      await page.click('#d-present');
      await page.waitForFunction(() => document.getElementById('p-qr').childElementCount > 0);
    },
  },
  {
    // What people see after they scan it, drawn as a phone in the frame.
    tool: 'talks', name: 'sign-up', size: 'phone', path: '/talk?t=setsuna-tools-tour-k3m9p',
    setup: async (page) => { await page.waitForFunction(() => document.body.innerText.includes('A tour of the Setsuna tools')); },
  },
  {
    // Who signed up, and the button that copies their emails.
    tool: 'talks', name: 'emails', size: 'video', path: '/talks',
    setup: async (page) => {
      await openTour(page);
      await ring(page, '#d-copy-emails');
      await page.$eval('#d-signups', (e) => e.scrollIntoView({ block: 'center' }));
    },
  },
  {
    // Closing sign-ups, and deleting the talk with its list.
    tool: 'talks', name: 'close', size: 'video', path: '/talks',
    setup: async (page) => {
      await openTour(page);
      await ring(page, '#d-toggle, #d-delete');
      await page.$eval('#d-delete', (e) => e.scrollIntoView({ block: 'end' }));
    },
  },
  { tool: 'talks', name: 'talk', size: 'video', path: '/talks', setup: openTour },
  {
    // The question and the five steps, with the total just above.
    tool: 'energy', name: 'check-in', size: 'video', path: '/energy',
    setup: async (page) => {
      await energyReady(page);
      await page.$eval('#logger', (e) => e.scrollIntoView({ block: 'end' }));
    },
  },
  { tool: 'energy', name: 'timeline', size: 'video', path: '/energy', setup: energyTimeline },
  {
    // Taken out this morning: ticked, and quiet until it comes around again.
    tool: 'checklist', name: 'ticked', size: 'video', path: '/checklist',
    setup: async (page) => {
      await listReady(page);
      await center(page, `.row[data-id="${await rowId(page, 'Take out the recycling')}"]`);
    },
  },
  {
    // Nutrition: choosing what counts, in the first setup.
    tool: 'nutrition', name: 'track', size: 'video', path: '/nutrition',
    setup: async (page) => {
      await nutritionSetup(page, 3);
      await page.$eval('#setup', (e) => window.scrollTo(0, e.getBoundingClientRect().top + window.scrollY - 16));
    },
  },
  {
    // Starring foods, setup's last step.
    tool: 'nutrition', name: 'star', size: 'video', path: '/nutrition',
    setup: async (page) => {
      await nutritionSetup(page, 5);
      await page.waitForSelector('#su-foods .fav');
      await page.$eval('#setup', (e) => window.scrollTo(0, e.getBoundingClientRect().top + window.scrollY - 16));
    },
  },
  {
    // The day's own short list, a few already ticked.
    tool: 'nutrition', name: 'foods', size: 'video', path: '/nutrition',
    setup: async (page) => {
      await nutritionReady(page);
      await page.$eval('#checklist', (e) => window.scrollTo(0, e.getBoundingClientRect().top + window.scrollY - 16));
    },
  },
  {
    tool: 'nutrition', name: 'bar', size: 'video', path: '/nutrition',
    setup: async (page) => { await nutritionReady(page); await ring(page, '#hp-box'); },
  },
  {
    tool: 'nutrition', name: 'details', size: 'video', path: '/nutrition',
    setup: async (page) => {
      await nutritionReady(page);
      await page.click('#hp-toggle');
      await page.waitForSelector('#totals:not(.hidden)');
      await center(page, '#tab-today > div:has(#hp)');
    },
  },
  {
    tool: 'nutrition', name: 'search', size: 'video', path: '/nutrition',
    setup: async (page) => {
      await nutritionReady(page);
      await page.type('#item-search', 'banana');
      await page.waitForFunction(() => document.querySelectorAll('#checklist li .fav').length > 3);
      await page.$eval('#item-search', (e) => { e.blur(); window.scrollTo(0, e.getBoundingClientRect().top + window.scrollY - 24); });
    },
  },
  {
    tool: 'nutrition', name: 'targets', size: 'video', path: '/nutrition',
    setup: async (page) => {
      await nutritionPlan(page);
      await page.$eval('#targets-list', (e) => window.scrollTo(0, e.getBoundingClientRect().top + window.scrollY - 24));
    },
  },
  {
    tool: 'nutrition', name: 'history', size: 'video', path: '/nutrition',
    setup: async (page) => {
      await nutritionReady(page);
      await page.click('[data-tab="history"]');
      await page.waitForSelector('#chart path');
      await page.$eval('#history-chart-card', (e) => window.scrollTo(0, e.getBoundingClientRect().top + window.scrollY - 16));
    },
  },
  { tool: 'fitness', name: 'body', size: 'video', path: '/fitness', setup: async (page) => { await fitnessReady(page); await fitnessBody(page); } },
  {
    tool: 'fitness', name: 'endurance', size: 'video', path: '/fitness',
    setup: async (page) => {
      await fitnessReady(page);
      await page.click('#mode [data-v="endurance"]');
      await fitnessBody(page);
      await ring(page, '#mode');
    },
  },
  {
    // One area's level, weight and targets.
    tool: 'fitness', name: 'area', size: 'video', path: '/fitness',
    setup: async (page) => { await fitnessReady(page); await center(page, '#det'); await ring(page, '#det'); },
  },
  { tool: 'fitness', name: 'pick', size: 'video', path: '/fitness', setup: (page) => fitnessAdd(page) },
  { tool: 'fitness', name: 'add', size: 'video', path: '/fitness', setup: (page) => fitnessAdd(page, 'pushup') },
  {
    // Sets close together, joined into one activity.
    tool: 'fitness', name: 'sets', size: 'video', path: '/fitness',
    setup: async (page) => {
      await fitnessReady(page);
      await page.click('#main .grp > summary');   // its timeline
      await page.$eval('#main', (e) => window.scrollTo(0, e.getBoundingClientRect().top + window.scrollY - 24));
    },
  },
  { tool: 'fitness', name: 'level', size: 'video', path: '/fitness', setup: fitnessLevel },
  {
    tool: 'fitness', name: 'offer', size: 'video', path: '/fitness',
    setup: async (page) => { await fitnessReady(page); await center(page, '#offers .offer'); await ring(page, '#offers .card'); },
  },
  {
    tool: 'fitness', name: 'own', size: 'video', path: '/fitness',
    setup: async (page) => {
      await fitnessReady(page);
      await page.$eval('#offers [data-do="next"]', (e) => e.click());
      await page.type('#nx-name', 'Slow push-ups, 3 seconds down');
      await page.$eval('#nx-name', (e) => e.blur());
    },
  },
];
