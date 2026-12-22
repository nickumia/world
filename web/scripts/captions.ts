// Captions for the guide videos: <video data-captions="/…/talks.vtt">.
//
// Added here instead of with a <track> tag because of an iOS 27 bug: with an
// English <track>, the iPhone refuses to play the video at all (error on the
// <source> after 0.3s, before anything plays). iOS hands <track> files to its
// own player along with the video, and drops both when that fails. Captions
// added from a script stay in the page, so the video loads as if it had none.
// Don't put a <track> back without trying it on an iPhone.

// "00:01:02.300" or "01:02.300", in seconds.
const seconds = (t: string) => t.split(':').reduce((sum, part) => sum * 60 + Number(part), 0);

// The plain cues scripts/videos.mjs writes: an optional number, a time line,
// then the text.
export function parseCues(vtt: string) {
  return vtt.replace(/\r\n?/g, '\n').split(/\n{2,}/).flatMap((block) => {
    const lines = block.trim().split('\n');
    const at = lines.findIndex((l) => l.includes('-->'));
    const time = lines[at]?.match(/^([\d:.]+)\s+-->\s+([\d:.]+)/);
    return time ? [{ start: seconds(time[1]), end: seconds(time[2]), text: lines.slice(at + 1).join('\n') }] : [];
  });
}

async function addCaptions(video: HTMLVideoElement) {
  try {
    const res = await fetch(video.dataset.captions!);
    if (!res.ok) return;
    const cues = parseCues(await res.text());
    if (!cues.length) return;
    const track = video.addTextTrack('captions', 'English', 'en');
    for (const c of cues) track.addCue(new VTTCue(c.start, c.end, c.text));
  } catch { /* no captions; the video still plays */ }
}

document.querySelectorAll<HTMLVideoElement>('video[data-captions]').forEach(addCaptions);
