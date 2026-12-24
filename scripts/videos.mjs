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
// in the JSON picks which of its voices (af_heart unless set), and `opening`
// the first line's speed (tts.py's OPENING unless set). It
// writes build/video/guides/<tool>.mp4, its captions (.vtt) and a poster
// picture (.jpg). They stay out of the repo: GitHub builds them and, on
// main, uploads them to the site's /static/video/guides/, which the tool's
// guide plays (scripts/upload-guide-files.sh).
//
//   npm run videos -- checklist                    build the video
//   npm run videos -- checklist --voice bf_emma    with another voice
//   npm run videos -- --samples                    one short clip per voice,
//                                                  in build/video/voices/
//   npm run videos -- checklist --no-music         without the music
//
// Music: `music` in the JSON names a theme in scripts/videos/music.py,
// original retro game-style music made in code, mixed quietly under the voice
// (MUSIC_DB) and dipping a little more while Mia speaks.
//
// Short: scenes with `"short": true` also make <tool>-short.mp4, an upright
// 1080x1920 video under a minute for Instagram Reels and YouTube Shorts, with
// the same voice and music, upright stills (screenshots.mjs --portrait) and
// the captions drawn on, since many people watch those muted.
// Needs ffmpeg, espeak-ng and `pip install kokoro soundfile` (GitHub does
// this: .github/workflows/guides.yml). VIDEO_FAKE_VOICE=1 uses silence in
// place of the voice, to try the rest without the model.
import { spawnSync } from 'node:child_process';
import { mkdirSync, readFileSync, writeFileSync, rmSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import puppeteer from 'puppeteer';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
const BUILD = join(ROOT, 'build/video');
const OUT = join(ROOT, 'build/video/guides');
const LEAD = 0.3, TAIL = 0.7, FADE = 0.25;
// The music sits this far below its own set level, about 18 dB under the voice.
const MUSIC_DB = -14;
// The short: 1080x1920, a tool still in the top 1350, captions below it, and
// the bottom left clear for the app's own buttons and caption.
const SHORT = { W: 1080, H: 1920, TOP: 90, STAGE: 1350, CAPTION_Y: 1480 };

const args = process.argv.slice(2);
const flag = (name, dflt) => { const i = args.indexOf(name); return i >= 0 ? args.splice(i, 2)[1] : dflt; };
const voiceFlag = flag('--voice', null);
const samples = args.includes('--samples');
const noMusic = args.includes('--no-music');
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

const shortScenes = spec.scenes.filter((s) => s.short);
const framesP = join(BUILD, 'frames-portrait', tool);

// 1. Stills of the tool, from sample data, upright too for the short.
if (spec.scenes.some((s) => s.frame)) run('node', ['scripts/screenshots.mjs', '--frames', tool]);
if (shortScenes.some((s) => s.frame)) run('node', ['scripts/screenshots.mjs', '--frames', '--portrait', tool]);

// 2. The drawn cards.
const esc = (t) => String(t).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c]);
const icon = (() => { try { return readFileSync(join(ROOT, `public/icons/${tool}.svg`), 'utf8'); } catch { return ''; } })();
function cardHtml(card, portrait = false) {
  const body = {
    reminder: () => `<div class="note"><div class="app">Calendar · now</div><div class="t">${esc(card.text)}</div>
      <div class="s">${esc(card.when || '')}</div></div><div class="swipe">← swiped away</div>`,
    todo: () => `<div class="todo"><div class="h">To do</div>${card.items.map((it, i) =>
      `<div class="it ${i < 3 ? 'done' : 'again'}"><span class="box">${i < 3 ? '✓' : ''}</span>${esc(it)}${i >= 3 ? '<em>again</em>' : ''}</div>`).join('')}</div>`,
    // Talks: the end of a talk, and someone asking for the slides.
    slide: () => `<div class="slide"><div class="st">${esc(card.title)}</div><div class="ss">${esc(card.sub || '')}</div></div>
      <div class="ask">${esc(card.ask)}</div>`,
    // Talks: a paper sign-up sheet beside an upload screen.
    sheet: () => `<div class="paper"><div class="ph">${esc(card.heading || 'Sign up')}</div>${(card.rows || []).map((r) =>
      `<div class="pr">${esc(r)}</div>`).join('')}<div class="pr"></div><div class="pr"></div></div>
      <div class="upload"><div class="uh">Upload</div><div class="ub">${esc(card.file || 'slides.pdf')}</div>
      <div class="bar"><span></span></div><div class="us">Stored on someone else's server</div></div>`,
    // Talks: phones passing a file over Bluetooth, sketched.
    phones: () => `<div class="phones">${[0, 1, 2].map((i) => `<div class="phone${i === 1 ? ' mid' : ''}"><div class="scr"></div></div>`).join(
      '<div class="link">· · ·</div>')}</div><div class="cap">${esc(card.caption || '')}</div>`,
    // A line of the story in large type, with an optional small heading above.
    words: () => `<div class="words">${card.kicker ? `<div class="wk">${esc(card.kicker)}</div>` : ''}<div class="wt">${esc(card.text)}</div></div>`,
    // Nutrition: one question leading to the next, each a step further along.
    questions: () => `<div class="qs">${card.items.map((q, i) => `<div class="q" style="margin-left:${i * 60}px">${esc(q)}</div>`).join('')}</div>`,
    end: () => `<div class="end"><div class="icon">${icon}</div><div class="name">${esc(spec.title)}</div>
      <div class="by">From the desk of Setsuna</div><div class="url">${esc(spec.url)}</div></div>`,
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
    .qs { display: grid; gap: 26px; justify-items: start; }
    .q { background: #fff; border-left: 8px solid #c7a97b; border-radius: 14px; padding: 22px 30px; font-size: 36px; font-weight: 700;
         box-shadow: 0 8px 26px rgba(0,0,0,.08); }
    .end { text-align: center; } .icon svg { width: 120px; height: 120px; }
    .name { font-size: 64px; font-weight: 700; margin-top: 18px; } .by { font-size: 24px; color: #78716c; margin-top: 4px; }
    .url { font-size: 26px; color: #8a6500; margin-top: 28px; font-weight: 700; }
  </style>${portrait ? PORTRAIT_CSS : ''}</head><body>${card.type === 'end' ? '' : '<div class="mark">Setsuna</div>'}${body}</body></html>`;
}
// The same cards upright (720x1280, drawn at 1.5x), with the picture in the
// top part and room for the captions below.
const PORTRAIT_CSS = `<style>
    body { width: 720px; height: 1280px; padding-bottom: 380px; }
    .note { zoom: 1.15; transform: translateX(-10px) rotate(-2deg); } .todo { zoom: 1.12; }
    .swipe { bottom: auto; top: 590px; }
    .slide { width: 620px; height: 349px; transform: translateY(-50px); } .st { font-size: 52px; }
    .ask { bottom: auto; top: 560px; right: 60px; }
    .paper { left: 60px; top: 110px; width: 360px; }
    .upload { right: 40px; top: 470px; width: 380px; }
    .phones { transform: scale(.8) translateY(-40px); }
    .cap { bottom: auto; top: 700px; left: 40px; right: 40px; text-align: center; }
    .qs { width: 640px; } .q { font-size: 32px; }
    .words { max-width: 680px; } .wt { font-size: 46px; }
  </style>`;
const cards = spec.scenes.map((s, i) => [s, i]).filter(([s]) => s.card);
if (cards.length) {
  mkdirSync(frames, { recursive: true });
  mkdirSync(framesP, { recursive: true });
  // Only Google Fonts (and a proxy the machine needs) are reachable.
  const proxy = process.env.HTTPS_PROXY || process.env.https_proxy;
  const reachable = ['fonts.googleapis.com', 'fonts.gstatic.com', ...(proxy ? [new URL(proxy).hostname] : [])];
  const browser = await puppeteer.launch({ args: ['--no-sandbox', '--font-render-hinting=none',
    `--host-resolver-rules=MAP * ~NOTFOUND, ${reachable.map((h) => `EXCLUDE ${h}`).join(', ')}`] });
  const page = await browser.newPage();
  const shoot = async (card, file, portrait) => {
    await page.setContent(cardHtml(card, portrait), { waitUntil: 'load' });
    await page.evaluate(() => document.fonts.ready);
    await page.screenshot({ path: file });
  };
  await page.setViewport({ width: 1280, height: 720, deviceScaleFactor: 1920 / 1280 });
  for (const [s, i] of cards) await shoot(s.card, join(frames, `card-${i}.png`), false);
  await page.setViewport({ width: 720, height: 1280, deviceScaleFactor: SHORT.W / 720 });
  for (const [s, i] of cards) if (s.short) await shoot(s.card, join(framesP, `card-${i}.png`), true);
  await browser.close();
}

// 3. The voice, one file per spoken scene.
// `pronounce` in the JSON spells a word the voice gets wrong, in Kokoro's
// phonemes ({ "nickumia": "nɪkˈumiə" }); captions keep the word as written.
const spoken = spec.scenes.filter((s) => s.say);
const voiced = (text) => Object.entries(spec.pronounce || {}).reduce((t, [word, ph]) =>
  t.replace(new RegExp(`\\b${word}\\b`, 'gi'), (w) => `[${w}](/${ph}/)`), text);
writeFileSync(join(audio, 'lines.json'), JSON.stringify(spoken.map((s) => voiced(s.say))));
run('python3', ['scripts/videos/tts.py', join(audio, 'lines.json'), audio, '--voice', voice,
  ...(spec.opening ? ['--opening', String(spec.opening)] : [])]);
const lengths = JSON.parse(readFileSync(join(audio, 'durations.json'), 'utf8'));

// 4. One clip per scene, then joined; captions alongside. Once for the full
// video, and once upright for the short.
const voiceOf = new Map();   // scene -> its voice file and length
spec.scenes.filter((s) => s.say).forEach((s, k) => voiceOf.set(s, { wav: join(audio, `${k}.wav`), len: lengths[k] }));
const ts = (x, sep = '.') => { const ms = Math.round(x * 1000); const h = Math.floor(ms / 3600000), m = Math.floor(ms / 60000) % 60, s = Math.floor(ms / 1000) % 60;
  return `${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}${sep}${String(ms % 1000).padStart(3, '0')}`; };
mkdirSync(OUT, { recursive: true });

function build(scenes, short) {
  const W = short ? SHORT.W : 1920, H = short ? SHORT.H : 1080;
  const name = short ? `${tool}-short` : tool;
  const dir = join(segs, short ? 'short' : 'full');
  mkdirSync(dir, { recursive: true });
  const cues = [], list = [];
  let t = 0;
  scenes.forEach((s) => {
    const i = spec.scenes.indexOf(s);
    const stills = short ? framesP : frames;
    const img = s.card ? join(stills, `card-${i}.png`) : join(stills, `${s.frame}.png`);
    const v = voiceOf.get(s);
    const dur = v ? LEAD + v.len + TAIL : (s.hold || 2);
    const seg = join(dir, `${String(i).padStart(2, '0')}.mp4`);
    const audioIn = v ? ['-i', v.wav] : ['-f', 'lavfi', '-i', 'anullsrc=r=24000:cl=mono'];
    // A tool still sits in the short's top part; a card already fills it.
    const fit = short && !s.card
      ? `scale=${W}:${SHORT.STAGE}:force_original_aspect_ratio=decrease,pad=${W}:${H}:(ow-iw)/2:${SHORT.TOP}+(${SHORT.STAGE}-ih)/2:color=#faf7f2`
      : `scale=${W}:${H}:force_original_aspect_ratio=decrease,pad=${W}:${H}:(ow-iw)/2:(oh-ih)/2:color=#faf7f2`;
    // In the short, each still drifts in slowly (4% over the scene). The
    // perspective filter samples between pixels, so the move stays smooth
    // instead of stepping a whole pixel at a time.
    const frames30 = Math.round(dur * 30);
    const A = `(0.0192*in/${frames30})`;
    const drift = short ? `,perspective=x0='W*${A}':y0='H*${A}':x1='W*(1-${A})':y1='H*${A}':` +
      `x2='W*${A}':y2='H*(1-${A})':x3='W*(1-${A})':y3='H*(1-${A})':interpolation=cubic:eval=frame` : '';
    ffmpeg(['-loop', '1', '-framerate', '30', '-i', img, ...audioIn, '-filter_complex',
      `[0:v]${fit}${drift},format=yuv420p,` +
      `fade=t=in:st=0:d=${FADE},fade=t=out:st=${(dur - FADE).toFixed(3)}:d=${FADE}[v];` +
      `[1:a]adelay=${LEAD * 1000}:all=1,apad[a]`,
      '-map', '[v]', '-map', '[a]', '-t', dur.toFixed(3), '-r', '30', '-c:v', 'libx264', '-preset', 'medium', '-crf', '24',
      '-tune', 'stillimage', '-c:a', 'aac', '-b:a', '96k', '-ar', '48000', '-ac', '1', seg]);
    list.push(`file '${seg}'`);
    if (v) cues.push([t + LEAD, t + LEAD + v.len, s.caption || s.say]);
    t += dur;
  });
  writeFileSync(join(dir, 'list.txt'), list.join('\n') + '\n');
  ffmpeg(['-f', 'concat', '-safe', '0', '-i', join(dir, 'list.txt'), '-c', 'copy', join(dir, 'joined.mp4')]);

  // The voice at a steady, comfortable loudness (-16 LUFS, usual for the web;
  // -14 in the short, as Instagram and YouTube play it), and the music quietly
  // under it, dipping a little more while she speaks.
  const norm = `asetpts=PTS-STARTPTS,loudnorm=I=${short ? -14 : -16}:TP=-1.5:LRA=11,aresample=48000`;
  let audioArgs = ['-af', norm], inputs = ['-i', join(dir, 'joined.mp4')], amap = ['-map', '0:a'];
  if (spec.music && !noMusic) {
    const wav = join(dir, 'music.wav');
    run('python3', ['scripts/videos/music.py', spec.music, t.toFixed(3), wav]);
    inputs.push('-i', wav);
    audioArgs = ['-filter_complex', `[0:a]${norm},asplit=2[voice][key];[1:a]volume=${MUSIC_DB}dB,aresample=48000[m];` +
      '[m][key]sidechaincompress=threshold=0.02:ratio=3:attack=40:release=600[md];' +
      '[voice][md]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.89[a]'];
    amap = ['-map', '[a]'];
  }
  // One clean encode of the whole video, never a stitched copy: the joined
  // clips carry shifted start times and a gap at the start, which Chrome
  // shrugs off but iPhones may not; timestamps restart at zero here. Main profile, a keyframe every two
  // seconds and stereo sound, the safest mix for iPhones and social apps.
  // The short also has its captions drawn on.
  const ass = join(dir, 'captions.ass');
  if (short) writeFileSync(ass, assCaptions(cues));
  const video = ['-vf', `setpts=PTS-STARTPTS${short ? `,subtitles=${ass}` : ''}`, '-c:v', 'libx264', '-preset', 'medium',
    '-crf', short ? '22' : '24', '-profile:v', 'main', '-level:v', '4.0', '-pix_fmt', 'yuv420p', '-g', '60',
    '-tag:v', 'avc1'];
  ffmpeg([...inputs, ...audioArgs, '-map', '0:v', ...amap, ...video,
    '-c:a', 'aac', '-b:a', '128k', '-ar', '48000', '-ac', '2',
    '-movflags', '+faststart', join(OUT, `${name}.mp4`)]);
  if (!short) writeFileSync(join(OUT, `${tool}.vtt`), 'WEBVTT\n\n' + cues.map(([a, b, c], n) => `${n + 1}\n${ts(a)} --> ${ts(b)}\n${c}\n`).join('\n'));
  console.log(`${name}.mp4: ${t.toFixed(1)}s, voice ${voice}${spec.music && !noMusic ? `, music ${spec.music}` : ''}`);
  if (short && t > 59) console.warn(`  ${name}.mp4 runs ${t.toFixed(1)}s; Shorts and Reels are best under 60s. Take a scene out of the short.`);
}

// Short captions: a line at a time, split at sentences and commas, each shown
// for its share of the time the voice takes to say the scene.
function assCaptions(cues) {
  const chunks = (text) => {
    const out = [];
    for (const sentence of text.match(/[^.!?:]+[.!?:]*\s*/g) || [text]) {
      let cur = '';
      for (const part of sentence.split(/(?<=,)\s+/)) {
        if (cur && (cur + ' ' + part).length > 56) { out.push(cur); cur = part; } else cur = cur ? `${cur} ${part}` : part;
      }
      if (cur.trim()) out.push(cur.trim());
    }
    return out;
  };
  const at = (x) => ts(x).slice(1, -1);   // ASS time: H:MM:SS.cc
  const lines = [];
  for (const [a, b, text] of cues) {
    const parts = chunks(text), total = parts.reduce((n, p) => n + p.length, 0);
    let t0 = a;
    for (const p of parts) {
      const t1 = t0 + (b - a) * p.length / total;
      lines.push(`Dialogue: 0,${at(t0)},${at(Math.max(t1, t0 + 0.4))},Cap,,0,0,0,,${p.replace(/[{}\\]/g, '').replace(/\n/g, ' ')}`);
      t0 = t1;
    }
  }
  // Dark text on a soft white box (BorderStyle 4: one box per caption, padded
  // by Outline), so it stays clear over a busy still; Inter like the tools.
  return `[Script Info]
ScriptType: v4.00+
PlayResX: ${SHORT.W}
PlayResY: ${SHORT.H}
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,Inter,58,&H00242529,&H00242529,&H00FFFFFF,&H14FFFFFF,-1,0,0,0,100,100,0,0,4,24,0,8,110,110,${SHORT.CAPTION_Y},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
${lines.join('\n')}
`;
}

build(spec.scenes, false);
if (shortScenes.length) build(shortScenes, true);
const poster = spec.poster || spec.scenes.find((s) => s.frame)?.frame;
if (poster) ffmpeg(['-i', join(frames, `${poster}.png`), '-vf', 'scale=1280:-2', '-q:v', '4', join(OUT, `${tool}-poster.jpg`)]);
