#!/usr/bin/env node
// Builds a tool's narrated guide video: `npm run videos -- checklist`.
//
// scripts/videos/<tool>.json lists the scenes in order. Each scene shows a
// still, either a frame of the tool (`frame`, taken from sample data by
// `node scripts/screenshots.mjs --frames <tool>`, as named in
// videoFrames in scripts/screenshots/scenes.mjs) or a simple drawn card
// (`card`), while the voice reads its `say` line. `caption` overrides the
// caption text when the spoken words are spelled for the voice (O. B. E.).
// `hold` is how long a silent scene stays up, in seconds.
//
// The voice is Kokoro (scripts/videos/tts.py), free and open source; `voice`
// in the JSON picks which of its voices (af_heart unless set). It
// writes build/video/guides/<tool>.mp4, its captions (.vtt) and a poster
// picture (.jpg). They stay out of the repo: GitHub builds them and, on
// main, uploads them to the site's /static/video/guides/, which the tool's
// guide plays (scripts/upload-guide-files.sh).
//
//   npm run videos -- checklist                    build the video
//   npm run videos -- checklist --voice bf_emma    with another voice
//   npm run videos -- --samples                    one short clip per voice,
//                                                  in build/video/voices/
// Needs ffmpeg, espeak-ng and `pip install kokoro soundfile` (GitHub does
// this: .github/workflows/videos.yml). VIDEO_FAKE_VOICE=1 uses silence in
// place of the voice, to try the rest without the model.
import { spawnSync } from 'node:child_process';
import { mkdirSync, readFileSync, writeFileSync, rmSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import puppeteer from 'puppeteer';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
const BUILD = join(ROOT, 'build/video');
const OUT = join(ROOT, 'build/video/guides');
const W = 1920, H = 1080, LEAD = 0.3, TAIL = 0.7, FADE = 0.25;

const args = process.argv.slice(2);
const flag = (name, dflt) => { const i = args.indexOf(name); return i >= 0 ? args.splice(i, 2)[1] : dflt; };
const voiceFlag = flag('--voice', null);
const samples = args.includes('--samples');
const tool = args.find((a) => !a.startsWith('--'));

function run(cmd, cmdArgs) {
  const r = spawnSync(cmd, cmdArgs, { cwd: ROOT, stdio: ['ignore', 'inherit', 'inherit'] });
  if (r.status !== 0) throw new Error(`${cmd} ${cmdArgs.slice(0, 3).join(' ')}… failed`);
}
const ffmpeg = (a) => run('ffmpeg', ['-hide_banner', '-loglevel', 'error', '-y', ...a]);

if (samples) {
  const dir = join(BUILD, 'voices');
  rmSync(dir, { recursive: true, force: true });
  run('python3', ['scripts/videos/tts.py', '--samples', dir,
    'Hi, I\'m Mia. Let me show you around. Checklist gives a to-do list the best part of a calendar: it remembers when you last did each thing, and brings it back when it\'s due.']);
  for (const f of readdirWav(dir)) ffmpeg(['-i', join(dir, f), '-b:a', '96k', join(dir, f.replace('.wav', '.mp3'))]);
  console.log(`Voice samples in ${dir}`);
  process.exit(0);
}
function readdirWav(dir) { return spawnSync('ls', [dir]).stdout.toString().split('\n').filter((f) => f.endsWith('.wav')); }

if (!tool) { console.error('Usage: npm run videos -- <tool> [--voice af_heart] | --samples'); process.exit(1); }
const spec = JSON.parse(readFileSync(join(ROOT, 'scripts/videos', `${tool}.json`), 'utf8'));
const voice = voiceFlag || spec.voice || 'af_heart';
const frames = join(BUILD, 'frames', tool), audio = join(BUILD, 'audio', tool), segs = join(BUILD, 'segments', tool);
for (const d of [audio, segs]) { rmSync(d, { recursive: true, force: true }); mkdirSync(d, { recursive: true }); }

// 1. Stills of the tool, from sample data.
if (spec.scenes.some((s) => s.frame)) run('node', ['scripts/screenshots.mjs', '--frames', tool]);

// 2. The drawn cards.
const esc = (t) => String(t).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c]);
const icon = (() => { try { return readFileSync(join(ROOT, `public/icons/${tool}.svg`), 'utf8'); } catch { return ''; } })();
function cardHtml(card) {
  const body = {
    reminder: () => `<div class="note"><div class="app">Calendar · now</div><div class="t">${esc(card.text)}</div>
      <div class="s">${esc(card.when || '')}</div></div><div class="swipe">← swiped away</div>`,
    todo: () => `<div class="todo"><div class="h">To do</div>${card.items.map((it, i) =>
      `<div class="it ${i < 3 ? 'done' : 'again'}"><span class="box">${i < 3 ? '✓' : ''}</span>${esc(it)}${i >= 3 ? '<em>again</em>' : ''}</div>`).join('')}</div>`,
    // Talks: the end of a talk, and someone asking for the slides.
    slide: () => `<div class="slide"><div class="st">${esc(card.title)}</div><div class="ss">${esc(card.sub || '')}</div></div>
      <div class="ask">${esc(card.ask)}</div>`,
    // Talks: a crumpled sign-up sheet beside an upload screen.
    sheet: () => `<div class="paper"><div class="ph">${esc(card.heading || 'Sign up')}</div>${(card.rows || []).map((r) =>
      `<div class="pr">${esc(r)}</div>`).join('')}<div class="pr"></div><div class="pr"></div></div>
      <div class="upload"><div class="uh">Upload</div><div class="ub">${esc(card.file || 'slides.pdf')}</div>
      <div class="bar"><span></span></div><div class="us">Stored on someone else's server</div></div>`,
    // Talks: phones passing a file over Bluetooth, sketched.
    phones: () => `<div class="phones">${[0, 1, 2].map((i) => `<div class="phone${i === 1 ? ' mid' : ''}"><div class="scr"></div></div>`).join(
      '<div class="link">· · ·</div>')}</div><div class="cap">${esc(card.caption || '')}</div>`,
    // A line of the story in large type, with an optional small heading above.
    words: () => `<div class="words">${card.kicker ? `<div class="wk">${esc(card.kicker)}</div>` : ''}<div class="wt">${esc(card.text)}</div></div>`,
    end: () => `<div class="end"><div class="icon">${icon}</div><div class="name">${esc(spec.title)}</div>
      <div class="by">A Setsuna tool</div><div class="url">${esc(spec.url)}</div></div>`,
  }[card.type]();
  return `<!doctype html><html><head><meta charset="utf-8">
  <link rel="stylesheet" href="https://fonts.googleapis.com/css?family=Karla:400,700&display=swap">
  <style>
    * { box-sizing: border-box; margin: 0; }
    body { width: 1280px; height: 720px; background: #faf7f2; font-family: Karla, sans-serif; color: #292524;
           display: grid; place-items: center; position: relative; }
    .mark { position: absolute; top: 36px; left: 48px; font-weight: 700; font-size: 26px; color: #8a6500; }
    .note { width: 560px; background: #fff; border-radius: 22px; padding: 22px 28px; box-shadow: 0 12px 40px rgba(0,0,0,.12);
            transform: translateX(-60px) rotate(-2deg); opacity: .85; }
    .app { font-size: 16px; color: #78716c; } .t { font-size: 30px; font-weight: 700; margin-top: 6px; } .s { font-size: 18px; color: #78716c; margin-top: 4px; }
    .swipe { position: absolute; bottom: 210px; left: 50%; transform: translateX(-50%); color: #a8a29e; font-size: 20px; }
    .todo { width: 600px; background: #fff; border-radius: 18px; padding: 26px 32px; box-shadow: 0 8px 30px rgba(0,0,0,.08); }
    .todo .h { font-size: 22px; font-weight: 700; color: #8a6500; margin-bottom: 12px; }
    .it { display: flex; align-items: center; gap: 14px; font-size: 26px; padding: 8px 0; }
    .box { width: 28px; height: 28px; border: 2px solid #d6d3d1; border-radius: 7px; display: grid; place-items: center; font-size: 18px; color: #fff; }
    .done { color: #a8a29e; text-decoration: line-through; } .done .box { background: #c7a97b; border-color: #c7a97b; }
    .again em { margin-left: auto; font-size: 16px; font-style: normal; color: #b45309; background: #fef3c7; padding: 3px 10px; border-radius: 99px; }
    .slide { width: 760px; height: 428px; background: #fff; border-radius: 14px; box-shadow: 0 10px 34px rgba(0,0,0,.10);
             display: grid; place-content: center; text-align: center; transform: translateY(-30px); }
    .st { font-size: 64px; font-weight: 700; } .ss { font-size: 24px; color: #78716c; margin-top: 10px; }
    .ask { position: absolute; bottom: 70px; right: 170px; background: #8a6500; color: #fff; font-size: 26px; font-weight: 700;
           padding: 16px 24px; border-radius: 22px 22px 4px 22px; box-shadow: 0 8px 24px rgba(0,0,0,.15); }
    .paper { position: absolute; left: 190px; top: 150px; width: 380px; background: #fffdf6; padding: 26px 30px; border-radius: 6px;
             box-shadow: 0 10px 30px rgba(0,0,0,.12); transform: rotate(-5deg); }
    .ph { font-size: 28px; font-weight: 700; margin-bottom: 10px; }
    .pr { height: 46px; border-bottom: 2px solid #e7e5e4; font-size: 22px; padding-top: 12px; color: #57534e; font-style: italic; }
    .upload { position: absolute; right: 170px; top: 230px; width: 400px; background: #fff; border-radius: 16px; padding: 26px 30px;
              box-shadow: 0 10px 30px rgba(0,0,0,.10); }
    .uh { font-size: 16px; color: #78716c; } .ub { font-size: 26px; font-weight: 700; margin-top: 6px; }
    .bar { height: 10px; background: #f5f5f4; border-radius: 99px; margin-top: 16px; overflow: hidden; }
    .bar span { display: block; width: 70%; height: 100%; background: #c7a97b; }
    .us { font-size: 18px; color: #b45309; margin-top: 12px; }
    .phones { display: flex; align-items: center; gap: 26px; transform: translateY(-30px); }
    .phone { width: 150px; height: 290px; border: 4px solid #57534e; border-radius: 28px; padding: 14px 10px; background: #fff; }
    .phone.mid { transform: translateY(-20px); } .scr { height: 100%; border-radius: 14px; background: #f5efe4; }
    .link { font-size: 40px; color: #8a6500; letter-spacing: 6px; }
    .cap { position: absolute; bottom: 110px; font-size: 26px; color: #78716c; }
    .words { max-width: 940px; text-align: center; padding: 0 40px; }
    .wk { font-size: 22px; letter-spacing: .12em; text-transform: uppercase; color: #8a6500; font-weight: 700; margin-bottom: 22px; }
    .wt { font-size: 52px; line-height: 1.2; font-weight: 700; color: #292524; }
    .end { text-align: center; } .icon svg { width: 120px; height: 120px; }
    .name { font-size: 64px; font-weight: 700; margin-top: 18px; } .by { font-size: 24px; color: #78716c; margin-top: 4px; }
    .url { font-size: 26px; color: #8a6500; margin-top: 28px; font-weight: 700; }
  </style></head><body>${card.type === 'end' ? '' : '<div class="mark">Setsuna</div>'}${body}</body></html>`;
}
const cards = spec.scenes.map((s, i) => [s, i]).filter(([s]) => s.card);
if (cards.length) {
  mkdirSync(frames, { recursive: true });
  // Only Google Fonts (and a proxy the machine needs) are reachable.
  const proxy = process.env.HTTPS_PROXY || process.env.https_proxy;
  const reachable = ['fonts.googleapis.com', 'fonts.gstatic.com', ...(proxy ? [new URL(proxy).hostname] : [])];
  const browser = await puppeteer.launch({ args: ['--no-sandbox', '--font-render-hinting=none',
    `--host-resolver-rules=MAP * ~NOTFOUND, ${reachable.map((h) => `EXCLUDE ${h}`).join(', ')}`] });
  const page = await browser.newPage();
  await page.setViewport({ width: 1280, height: 720, deviceScaleFactor: W / 1280 });
  for (const [s, i] of cards) {
    await page.setContent(cardHtml(s.card), { waitUntil: 'load' });
    await page.evaluate(() => document.fonts.ready);
    await page.screenshot({ path: join(frames, `card-${i}.png`) });
  }
  await browser.close();
}

// 3. The voice, one file per spoken scene.
// `pronounce` in the JSON spells a word the voice gets wrong, in Kokoro's
// phonemes ({ "nickumia": "nɪkˈumiə" }); captions keep the word as written.
const spoken = spec.scenes.filter((s) => s.say);
const voiced = (text) => Object.entries(spec.pronounce || {}).reduce((t, [word, ph]) =>
  t.replace(new RegExp(`\\b${word}\\b`, 'gi'), (w) => `[${w}](/${ph}/)`), text);
writeFileSync(join(audio, 'lines.json'), JSON.stringify(spoken.map((s) => voiced(s.say))));
run('python3', ['scripts/videos/tts.py', join(audio, 'lines.json'), audio, '--voice', voice]);
const lengths = JSON.parse(readFileSync(join(audio, 'durations.json'), 'utf8'));

// 4. One clip per scene, then joined; captions alongside.
const cues = [];
let t = 0, k = 0;
const list = [];
spec.scenes.forEach((s, i) => {
  const img = s.card ? join(frames, `card-${i}.png`) : join(frames, `${s.frame}.png`);
  const len = s.say ? lengths[k] : 0;
  const dur = s.say ? LEAD + len + TAIL : (s.hold || 2);
  const seg = join(segs, `${String(i).padStart(2, '0')}.mp4`);
  const audioIn = s.say ? ['-i', join(audio, `${k}.wav`)] : ['-f', 'lavfi', '-i', 'anullsrc=r=24000:cl=mono'];
  ffmpeg(['-loop', '1', '-framerate', '30', '-i', img, ...audioIn, '-filter_complex',
    `[0:v]scale=${W}:${H}:force_original_aspect_ratio=decrease,pad=${W}:${H}:(ow-iw)/2:(oh-ih)/2:color=#faf7f2,format=yuv420p,` +
    `fade=t=in:st=0:d=${FADE},fade=t=out:st=${(dur - FADE).toFixed(3)}:d=${FADE}[v];` +
    `[1:a]adelay=${LEAD * 1000}:all=1,apad[a]`,
    '-map', '[v]', '-map', '[a]', '-t', dur.toFixed(3), '-r', '30', '-c:v', 'libx264', '-preset', 'medium', '-crf', '24',
    '-tune', 'stillimage', '-c:a', 'aac', '-b:a', '96k', '-ar', '48000', '-ac', '1', seg]);
  list.push(`file '${seg}'`);
  if (s.say) { cues.push([t + LEAD, t + LEAD + len, s.caption || s.say]); k++; }
  t += dur;
});
writeFileSync(join(segs, 'list.txt'), list.join('\n') + '\n');
mkdirSync(OUT, { recursive: true });
ffmpeg(['-f', 'concat', '-safe', '0', '-i', join(segs, 'list.txt'), '-c', 'copy', join(segs, 'joined.mp4')]);
// The voice at a steady, comfortable loudness (-16 LUFS, usual for the web).
ffmpeg(['-i', join(segs, 'joined.mp4'), '-c:v', 'copy', '-af', 'loudnorm=I=-16:TP=-1.5:LRA=11',
  '-c:a', 'aac', '-b:a', '96k', '-ar', '48000', '-ac', '1', '-movflags', '+faststart', join(OUT, `${tool}.mp4`)]);
const ts = (x) => { const ms = Math.round(x * 1000); const h = Math.floor(ms / 3600000), m = Math.floor(ms / 60000) % 60, s = Math.floor(ms / 1000) % 60;
  return `${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}.${String(ms % 1000).padStart(3, '0')}`; };
writeFileSync(join(OUT, `${tool}.vtt`), 'WEBVTT\n\n' + cues.map(([a, b, c], n) => `${n + 1}\n${ts(a)} --> ${ts(b)}\n${c}\n`).join('\n'));
const poster = spec.poster || spec.scenes.find((s) => s.frame)?.frame;
if (poster) ffmpeg(['-i', join(frames, `${poster}.png`), '-vf', 'scale=1280:-2', '-q:v', '4', join(OUT, `${tool}-poster.jpg`)]);
console.log(`${tool}.mp4: ${t.toFixed(1)}s, voice ${voice}`);
