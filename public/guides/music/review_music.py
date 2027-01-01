#!/usr/bin/env python3
"""A small listening page for sorting songs by ear. Uses only Python, installs nothing.

Start it (it only listens on this computer):
    python3 review_music.py /srv/music
Then open http://127.0.0.1:8765 in your browser.

For each song you can play it, pick a group, and type the artist and title if
you know them. Choices save as you go to ~/music-report/review_decisions.csv,
so you can stop and come back. Nothing moves while you listen.

When you're done, move the songs you sorted:
    python3 review_music.py /srv/music --apply
Every move is logged in ~/music-report/undo_review.csv. To put them back:
    python3 review_music.py /srv/music --undo

Other folders work too, like --folder _damaged. Default is _review.

To name songs that are already in their groups, give it the naming list:
    python3 review_music.py /srv/music --list "_review/Songs to name.csv"
Type the artist and title you know; leave the group empty to keep the song
where it is. --apply (with the same --list) then renames it "Artist - Title"
and writes those tags, only if the audio is unchanged afterwards. --undo puts
the names back.

Copyright (c) 2026 nickumia. MIT license:
https://github.com/nickumia/world/blob/main/LICENSE
Guide: https://setsunaya.com/commons/guides/music
"""
import argparse
import csv
import html
import json
import os
import re
import shutil
import sys
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

AUDIO_EXT = {".mp3", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".wav", ".wma", ".aiff", ".aif"}
GROUPS = ["English", "Movie-Show Songs", "International", "Hindi", "Soundtracks", "Mixes", "Fusions", "Bhajans", "Soca-Chutney", "Dancehall"]
FLAT = ("English", "Movie-Show Songs", "International", "Dancehall", "Mixes", "Fusions", "Bhajans")
OTHER = ["Damaged", "Not music", "Not sure"]
MIME = {".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".aac": "audio/aac", ".flac": "audio/flac", ".ogg": "audio/ogg",
        ".opus": "audio/ogg", ".wav": "audio/wav", ".wma": "audio/x-ms-wma", ".aiff": "audio/aiff", ".aif": "audio/aiff"}
FIELDS = ["file", "group", "artist", "title", "note"]


def clean_part(s, fallback):
    s = re.sub(r"[\x00-\x1f/\\:*?\"<>|]+", " ", s or "").strip(" .")
    return re.sub(r"\s+", " ", s)[:80].strip(" .") or fallback


def list_songs(folder):
    out = []
    for dp, dn, fn in os.walk(folder):
        dn.sort()
        for f in sorted(fn):
            if os.path.splitext(f)[1].lower() in AUDIO_EXT:
                out.append(os.path.relpath(os.path.join(dp, f), folder))
    return out


def read_list(root, list_path):
    """Songs named in a CSV (any column holding a path) or a plain list of paths, relative to root."""
    with open(list_path, encoding="utf-8-sig", errors="surrogateescape", newline="") as fh:
        rows = list(csv.reader(fh.read().splitlines()))
    head = [h.strip().lower() for h in rows[0]] if rows else []
    songs, labels, prefill, seen, missing = [], [], {}, set(), 0
    index = None
    for n, r in enumerate(rows):
        hit, named_path = None, False
        for cell in r:
            c = cell.strip()
            if os.path.splitext(c)[1].lower() not in AUDIO_EXT:
                continue
            full = os.path.normpath(c if os.path.isabs(c) else os.path.join(root, c))
            if full.startswith(os.path.normpath(root) + os.sep):
                named_path = True
                if os.path.isfile(full):
                    hit = full
                    break
        if not hit:
            # a bare file name or a path relative to somewhere else: look it up by name across the library
            for cell in r:
                c = cell.strip()
                if os.path.splitext(c)[1].lower() in AUDIO_EXT:
                    if index is None:
                        index = {}
                        for dp, dn, fn in os.walk(root):
                            dn[:] = [x for x in dn if x not in ("_extras", ".Trash-1000")]
                            for f in fn:
                                index.setdefault(f, []).append(os.path.join(dp, f))
                    found = index.get(os.path.basename(c), [])
                    if len(found) == 1:
                        hit = found[0]
                        break
        if not hit:
            missing += named_path
            continue
        rel = os.path.relpath(hit, root)
        if rel in seen:
            continue
        seen.add(rel)
        songs.append(rel)
        row = dict(zip(head, r)) if n else {}
        lab = next((row[k] for k in head if k and any(w in k for w in ("cd", "disc", "album", "batch")) and row.get(k, "").strip()), "")
        labels.append(lab.strip() or os.path.dirname(rel))
        pre = {k: row[k].strip() for k in ("artist", "title") if row.get(k, "").strip()}
        if pre:
            prefill[rel] = pre
    return songs, labels, prefill, missing


def write_tags(path, artist, title):
    """Rewrite artist/title by stream copy; keep the result only if the audio packets are identical."""
    import subprocess
    tags = [x for k, v in (("artist", artist), ("title", title)) if v for x in ("-metadata", f"{k}={v}")]
    if not tags or not shutil.which("ffmpeg"):
        return False

    def audio_md5(p):
        r = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", p, "-map", "0:a:0", "-c", "copy", "-f", "md5", "-"],
                           capture_output=True, text=True)
        return r.stdout.strip() if r.returncode == 0 and r.stdout.strip() else None
    base, ext = os.path.splitext(path)
    tmp = os.path.join(os.path.dirname(path), ".tagtmp_" + os.path.basename(base) + ext)
    try:
        before = audio_md5(path)
        r = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", path, "-map", "0", "-c", "copy",
                            "-map_metadata", "0", *tags, tmp], capture_output=True)
        if r.returncode == 0 and before and audio_md5(tmp) == before:
            os.replace(tmp, path)
            return True
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    return False


def load_decisions(path):
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8", errors="surrogateescape") as fh:
        return {r["file"]: r for r in csv.DictReader(fh)}


def save_decisions(path, decisions):
    tmp = path + ".tmp"
    with open(tmp, "w", newline="", encoding="utf-8", errors="surrogateescape") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS)
        w.writeheader()
        for k in sorted(decisions):
            w.writerow({f: decisions[k].get(f, "") for f in FIELDS})
    os.replace(tmp, path)


PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>Sort by ear</title>
<style>
body{font-family:system-ui,sans-serif;margin:0;background:#f6f5f2;color:#222}
header{position:sticky;top:0;background:#fff;border-bottom:1px solid #ddd;padding:10px 16px;z-index:2}
h1{font-size:18px;margin:0 0 4px} .sub{color:#666;font-size:13px}
main{padding:12px 16px;max-width:1000px;margin:auto}
.row{background:#fff;border:1px solid #e2e0da;border-radius:8px;padding:10px 12px;margin:8px 0}
.row.done{border-color:#8bc79a;background:#f3fbf5}
.name{font-weight:600;word-break:break-all;margin-bottom:6px}
.line{display:flex;gap:8px;flex-wrap:wrap;align-items:center}
audio{height:32px;width:320px;max-width:100%}
select,input{font-size:14px;padding:5px 6px;border:1px solid #ccc;border-radius:5px}
input.t{width:170px} input.j{width:90px}input.n{width:200px}
.saved{color:#2e7d43;font-size:12px;min-width:50px}
button{font-size:13px;padding:5px 10px;border-radius:5px;border:1px solid #bbb;background:#fafafa;cursor:pointer}
@media (prefers-color-scheme:dark){body{background:#1d1d1d;color:#eee}header,.row{background:#2a2a2a;border-color:#444}
.row.done{background:#22322a;border-color:#3f7a52}select,input,button{background:#333;color:#eee;border-color:#555}.sub{color:#aaa}}
</style></head><body>
<header><h1>Sort by ear: __FOLDER__</h1>
<div class="sub"><span id="count"></span> · choices save as you go · keys: space = play/pause the current song, n = next song
 · <label><input type="checkbox" id="hide"> hide done</label></div></header>
<main id="list"></main>
<script>
const SONGS = __SONGS__, DEC = __DEC__, GROUPS = __GROUPS__, OTHER = __OTHER__, FOLDER = __FOLDERJS__, LABELS = __LABELS__;
const isDone = d => !!(d && (d.group || (LABELS.length && (d.artist || d.title))));
const list = document.getElementById('list'); let cur = null;
function count(){ const d = SONGS.filter(s => isDone(DEC[s])).length;
  document.getElementById('count').textContent = d + ' of ' + SONGS.length + ' sorted'; }
function opt(v, sel){ const o = document.createElement('option'); o.value = v; o.textContent = v || (LABELS.length ? 'keep its group' : 'pick a group'); if (v === sel) o.selected = true; return o; }
SONGS.forEach((s, i) => {
  const d = DEC[s] || {}; const row = document.createElement('div'); row.className = 'row' + (isDone(d) ? ' done' : ''); row.dataset.i = i;
  row.innerHTML = '<div class="name"></div><div class="line"><audio controls preload="none"></audio></div><div class="line" style="margin-top:6px"></div>';
  const was = s.split('/')[0]; const hint = (FOLDER.indexOf('damaged') >= 0 && GROUPS.indexOf(was) >= 0) ? '   (was in ' + was + ')' : '';
  if (LABELS.length && (i === 0 || LABELS[i] !== LABELS[i - 1])) { const h = document.createElement('h2'); h.textContent = LABELS[i]; list.appendChild(h); }
  row.querySelector('.name').textContent = (i + 1) + '. ' + s + hint;
  const a = row.querySelector('audio'); a.src = '/audio?i=' + i; a.preload = 'metadata';
  a.addEventListener('error', () => { if (!a.dataset.alt) { a.dataset.alt = 1; a.src = '/audio?i=' + i + '&convert=1'; a.load(); }
    else { row.querySelector('.name').textContent += '  (could not play this file)'; } });
  a.addEventListener('play', () => { if (cur && cur !== a) cur.pause(); cur = a; });
  a.addEventListener('ended', () => next(i));
  const seek = row.querySelectorAll('.line')[0];
  [['start', () => 0], ['-10s', () => a.currentTime - 10], ['+10s', () => a.currentTime + 10], ['last 20s', () => a.duration - 20]].forEach(([t, f]) => {
    const b = document.createElement('button'); b.textContent = t;
    b.onclick = () => { const go = () => { a.currentTime = Math.max(0, f() || 0); a.play(); };
      if (isNaN(a.duration)) { a.addEventListener('loadedmetadata', go, {once: true}); a.load(); } else go(); };
    seek.appendChild(b); });
  const jt = Object.assign(document.createElement('input'), {className: 'j', placeholder: 'jump to 1:08'});
  jt.onchange = () => { const m = jt.value.trim().match(/^(?:(\\d+):)?(\\d+)$/); if (m) { a.currentTime = (+(m[1] || 0)) * 60 + (+m[2]); a.play(); } };
  const len = document.createElement('span'); len.className = 'sub';
  a.addEventListener('loadedmetadata', () => { if (isFinite(a.duration)) len.textContent = ' ' + Math.floor(a.duration / 60) + ':' + String(Math.floor(a.duration % 60)).padStart(2, '0'); });
  seek.appendChild(jt); seek.appendChild(len);
  const line = row.querySelectorAll('.line')[1];
  const g = document.createElement('select'); g.appendChild(opt('', d.group));
  GROUPS.concat(OTHER).forEach(x => g.appendChild(opt(x, d.group)));
  const ar = Object.assign(document.createElement('input'), {className: 't', placeholder: 'artist (if known)', value: d.artist || ''});
  const ti = Object.assign(document.createElement('input'), {className: 't', placeholder: 'title (if known)', value: d.title || ''});
  const no = Object.assign(document.createElement('input'), {className: 'n', placeholder: 'note, e.g. playlist idea', value: d.note || ''});
  const sv = document.createElement('span'); sv.className = 'saved';
  function save(){ const body = {i: i, file: s, group: g.value, artist: ar.value, title: ti.value, note: no.value};
    fetch('/save', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)})
      .then(r => { if (!r.ok) throw 0; DEC[s] = body; row.className = 'row' + (isDone(body) ? ' done' : ''); sv.textContent = 'saved'; count(); hide(); setTimeout(() => sv.textContent = '', 1500); })
      .catch(() => sv.textContent = 'not saved!'); }
  g.onchange = save; [ar, ti, no].forEach(x => x.onchange = save);
  [g, ar, ti, no, sv].forEach(x => line.appendChild(x));
  list.appendChild(row);
});
function next(i){ const rows = [...document.querySelectorAll('.row')].filter(r => r.style.display !== 'none' && +r.dataset.i > i);
  if (rows[0]) { rows[0].scrollIntoView({block: 'center'}); rows[0].querySelector('audio').play(); } }
function hide(){ const h = document.getElementById('hide').checked;
  document.querySelectorAll('.row').forEach(r => r.style.display = (h && r.classList.contains('done')) ? 'none' : ''); }
document.getElementById('hide').onchange = hide;
document.addEventListener('keydown', e => { if (e.target.tagName === 'INPUT' || e.target.tagName === 'SELECT') return;
  if (e.key === ' ' && cur) { e.preventDefault(); cur.paused ? cur.play() : cur.pause(); }
  if (e.key === 'n') { const r = cur ? cur.closest('.row') : null; next(r ? +r.dataset.i : -1); } });
count();
</script></body></html>"""


def make_handler(folder, songs, decisions, dec_path, labels=None):
    allowed = set(songs)

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            u = urllib.parse.urlparse(self.path)
            if u.path == "/":
                body = (PAGE.replace("__FOLDER__", html.escape(folder))
                        .replace("__SONGS__", json.dumps([x.encode("utf-8", "replace").decode("utf-8") for x in songs])).replace("__DEC__", json.dumps({k.encode("utf-8", "replace").decode("utf-8"): {f: str(v.get(f, "")).encode("utf-8", "replace").decode("utf-8") for f in FIELDS} for k, v in decisions.items()}))
                        .replace("__FOLDERJS__", json.dumps(os.path.basename(folder))).replace("__LABELS__", json.dumps([x.encode("utf-8", "replace").decode("utf-8") for x in (labels or [])])).replace("__GROUPS__", json.dumps(GROUPS)).replace("__OTHER__", json.dumps(OTHER))).encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if u.path == "/audio":
                q = urllib.parse.parse_qs(u.query)
                try:
                    rel = songs[int(q.get("i", ["-1"])[0])]
                except (ValueError, IndexError):
                    self.send_error(404)
                    return
                path = os.path.join(folder, rel)
                if q.get("convert"):
                    return self.send_converted(path)
                try:
                    size = os.path.getsize(path)
                except OSError:
                    self.send_error(404)
                    return
                start, end = 0, size - 1
                rng = self.headers.get("Range")
                m = re.match(r"bytes=(\d*)-(\d*)", rng or "")
                if m and (m.group(1) or m.group(2)):
                    if m.group(1):
                        start = int(m.group(1))
                        end = int(m.group(2)) if m.group(2) else size - 1
                    else:
                        start = max(0, size - int(m.group(2)))
                    end = min(end, size - 1)
                    if start > end:
                        self.send_error(416)
                        return
                    self.send_response(206)
                    self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
                else:
                    self.send_response(200)
                self.send_header("Content-Type", MIME.get(os.path.splitext(path)[1].lower(), "application/octet-stream"))
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(end - start + 1))
                self.end_headers()
                try:
                    with open(path, "rb") as fh:
                        fh.seek(start)
                        left = end - start + 1
                        while left > 0:
                            chunk = fh.read(min(65536, left))
                            if not chunk:
                                break
                            self.wfile.write(chunk)
                            left -= len(chunk)
                except (BrokenPipeError, ConnectionResetError):
                    pass
                return
            self.send_error(404)

        def send_converted(self, path):
            # for files the browser can't play itself (wma, odd headers): convert to mp3 on the fly with ffmpeg
            import subprocess
            self.send_response(200)
            self.send_header("Content-Type", "audio/mpeg")
            self.end_headers()
            p = subprocess.Popen(["ffmpeg", "-nostdin", "-v", "error", "-i", path, "-map", "0:a:0", "-f", "mp3",
                                  "-b:a", "192k", "-"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            try:
                while True:
                    chunk = p.stdout.read(65536)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
            except (BrokenPipeError, ConnectionResetError):
                pass
            finally:
                p.kill()
                p.wait()
            print(f"  played converted: {os.path.basename(path)}", flush=True)

        def do_POST(self):
            if self.path != "/save":
                self.send_error(404)
                return
            try:
                n = int(self.headers.get("Content-Length", "0"))
                d = json.loads(self.rfile.read(min(n, 100000)) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self.send_error(400)
                return
            try:
                real = songs[int(d.get("i", -1))]
            except (ValueError, TypeError, IndexError):
                real = None
            if real is None or d.get("group", "") not in [""] + GROUPS + OTHER:
                self.send_error(400)
                return
            rec = {f: str(d.get(f, ""))[:200] for f in FIELDS}
            rec["file"] = real
            decisions[real] = rec
            save_decisions(dec_path, decisions)
            self.send_response(204)
            self.end_headers()

    return H


def apply(root, folder, dec_path, undo_path, list_mode=False):
    decisions = load_decisions(dec_path)
    tagged = untagged = 0
    if os.path.exists(undo_path):
        sys.exit(f"{undo_path} exists from an earlier apply. Run --undo first, or move that file away.")
    moved = skipped = 0
    moved_map = {}
    with open(undo_path, "w", newline="", encoding="utf-8", errors="surrogateescape") as ufh:
        log = csv.writer(ufh)
        log.writerow(["now_at", "was_at"])
        for rel, d in sorted(decisions.items()):
            g = d.get("group", "")
            named = bool((d.get("artist") or "").strip() or (d.get("title") or "").strip())
            if g not in GROUPS and g not in ("Damaged", "Not music") and not (list_mode and named):
                continue  # unsorted or "Not sure" stays put
            if g == "Damaged" and os.path.basename(folder) == "_damaged":
                continue  # already in _damaged: leave it where it is
            src = os.path.join(folder, rel)
            if not os.path.exists(src):
                skipped += 1
                continue
            ext = os.path.splitext(rel)[1].lower()
            artist, title = clean_part(d.get("artist"), ""), clean_part(d.get("title"), "")
            name = f"{artist} - {title}{ext}" if artist and title else (f"{title}{ext}" if title else os.path.basename(rel))
            if list_mode and g not in GROUPS and g not in ("Damaged", "Not music"):
                dest_dir = os.path.dirname(src)  # only renaming: keep it where it is
            elif g == "Damaged":
                dest_dir = os.path.join(root, "_damaged", "from review")
            elif g == "Not music":
                dest_dir = os.path.join(root, "_not_music")
            elif g in FLAT:
                dest_dir = os.path.join(root, g)
            else:
                dest_dir = os.path.join(root, g, artist or "_Unknown artist")
            dst = os.path.join(dest_dir, name)
            if os.path.normpath(dst) == os.path.normpath(src) and not named:
                continue
            base, e = os.path.splitext(dst)
            n = 2
            while os.path.exists(dst) and os.path.normpath(dst) != os.path.normpath(src):
                dst = f"{base} ({n}){e}"
                n += 1
            if g not in ("Damaged", "Not music") and named:
                if write_tags(src, artist, title):
                    tagged += 1
                else:
                    untagged += 1
            if os.path.normpath(dst) == os.path.normpath(src):
                continue
            os.makedirs(dest_dir, exist_ok=True)
            os.rename(src, dst)
            log.writerow([dst, src])
            ufh.flush()
            moved_map[src] = dst
            moved += 1
    fixed = update_playlists(root, moved_map, os.path.join(os.path.dirname(undo_path), "playlists_before_" + os.path.basename(undo_path)[:-4]))
    print(f"Moved or renamed {moved} songs. {skipped} were already gone. Updated {fixed} playlist entries. Undo log: {undo_path}")
    if tagged or untagged:
        print(f"Wrote artist/title tags into {tagged} songs." + (f" {untagged} kept their old tags (the audio check didn't pass or ffmpeg is missing)." if untagged else ""))


def undo(root, undo_path):
    if not os.path.exists(undo_path):
        sys.exit("Nothing to undo.")
    with open(undo_path, encoding="utf-8", errors="surrogateescape") as fh:
        rows = list(csv.reader(fh))[1:]
    back = 0
    moved_map = {}
    for now_at, was_at in reversed(rows):
        if os.path.exists(now_at) and not os.path.exists(was_at):
            os.makedirs(os.path.dirname(was_at), exist_ok=True)
            os.rename(now_at, was_at)
            moved_map[now_at] = was_at
            back += 1
    fixed = update_playlists(root, moved_map, None)
    os.rename(undo_path, undo_path + ".done")
    print(f"Put {back} songs back. Updated {fixed} playlist entries.")


def update_playlists(root, moved_map, backup_dir):
    """Point top-level .m3u8/.m3u entries at the songs' new places."""
    if not moved_map:
        return 0
    rel = {os.path.relpath(a, root).replace(os.sep, "/"): os.path.relpath(b, root).replace(os.sep, "/")
           for a, b in moved_map.items()}
    fixed = 0
    for name in sorted(os.listdir(root)):
        if not name.lower().endswith((".m3u8", ".m3u")):
            continue
        path = os.path.join(root, name)
        with open(path, encoding="utf-8", errors="surrogateescape") as fh:
            lines = fh.read().split("\n")
        out, n = [], 0
        for line in lines:
            key = line.strip().lstrip("./") if not line.startswith("#") else None
            if key and key in rel:
                out.append(rel[key]); n += 1
            else:
                out.append(line)
        if n:
            if backup_dir:
                os.makedirs(backup_dir, exist_ok=True)
                b = os.path.join(backup_dir, name)
                if not os.path.exists(b):
                    shutil.copy2(path, b)
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8", errors="surrogateescape") as fh:
                fh.write("\n".join(out))
            os.replace(tmp, path)
            fixed += n
    return fixed


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("root")
    ap.add_argument("--folder", default="_review")
    ap.add_argument("--list", help="a CSV or text file of song paths to go through, like _review/Songs to name.csv")
    ap.add_argument("--report", default=os.path.expanduser("~/music-report"))
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--undo", action="store_true")
    a = ap.parse_args()
    root = os.path.abspath(a.root)
    folder = os.path.abspath(os.path.join(root, a.folder))
    report = os.path.abspath(os.path.expanduser(a.report))
    os.makedirs(report, exist_ok=True)
    labels, prefill = None, {}
    if a.list:
        lp = a.list if os.path.isabs(a.list) else (a.list if os.path.exists(a.list) else os.path.join(root, a.list))
        if not os.path.isfile(lp):
            sys.exit(f"No list at {lp}")
        folder = root
        tag = re.sub(r"[^A-Za-z0-9]+", "_", os.path.splitext(os.path.basename(lp))[0]).strip("_").lower() or "list"
    else:
        tag = re.sub(r"[^A-Za-z0-9]+", "_", a.folder).strip("_") or "review"
    dec_path = os.path.join(report, f"{tag}_decisions.csv")
    undo_path = os.path.join(report, "undo_review.csv" if tag == "review" else f"undo_page_{tag}.csv")
    if a.undo:
        return undo(root, undo_path)
    if not os.path.isdir(folder):
        sys.exit(f"No folder {folder}")
    if a.apply:
        return apply(root, folder, dec_path, undo_path, list_mode=bool(a.list))
    if a.list:
        songs, labels, prefill, missing = read_list(root, lp)
        if missing:
            print(f"{missing} songs on the list aren't at that path any more, so they're left out.")
    else:
        songs = list_songs(folder)
    decisions = load_decisions(dec_path)
    for rel, pre in prefill.items():
        decisions.setdefault(rel, {"file": rel, "group": "", "artist": pre.get("artist", ""), "title": pre.get("title", ""), "note": ""})
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), make_handler(folder, songs, decisions, dec_path, labels))
    print(f"{len(songs)} songs in {folder}." if songs else f"No songs found in {folder}.")
    print(f" Open http://127.0.0.1:{a.port} in your browser. Ctrl+C to stop.")
    print(f"Choices save to {dec_path}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped. Your choices are saved.")


if __name__ == "__main__":
    main()
