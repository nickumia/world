#!/usr/bin/env python3
"""Read-only check of a music folder: finds duplicates and broken or cut-off songs.

It never changes, moves or deletes anything in the music folder. It only reads
the songs (with ffprobe and ffmpeg) and writes a report into a separate folder.

Usage:
    python3 music_check.py /srv/music
    python3 music_check.py /srv/music --out ~/music-report --jobs 4

Re-running is fast: songs already checked (same path, size and date) are
skipped, so you can run it again after a copy finishes.

Report files (in --out, default ~/music-report):
    summary.txt   counts, formats, broken songs, duplicate groups
    files.csv     one row per song, with a "pick" column:
                    keep   = best copy in its group (or the only copy)
                    extra  = another copy of a song that has a better one
                    broken = cut short, unreadable or badly damaged, and no better copy exists
                  A song with a few decode errors that still plays to its full length is
                  marked "glitches" and still counts as fine.
    cache.jsonl   results kept for the next run

Copyright (c) 2026 nickumia. MIT license:
https://github.com/nickumia/world/blob/main/LICENSE
Guide: https://setsunaya.com/commons/guides/music
"""
import argparse
import csv
import json
import os
import re
import subprocess
import sys
import unicodedata
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed

AUDIO_EXT = {".mp3", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".wav", ".wma", ".alac", ".aiff", ".aif"}
PLAYLIST_EXT = {".m3u", ".m3u8", ".xspf", ".pls"}
CODEC_RANK = {"flac": 5, "alac": 5, "pcm_s16le": 4, "pcm_s24le": 4, "aac": 3, "opus": 3, "vorbis": 3, "mp3": 2, "wmav2": 1}
GENERIC_NAMES = {"", "track", "audio", "unknown", "untitled", "song", "new recording", "recording"}
UNKNOWN_ARTISTS = {"", "unknown", "unknown artist", "various", "various artists", "artist"}


def is_generic(key):
    """True for names that say nothing about the song, like "Track 1", "01", "Audio Track 3" or "Untitled"."""
    k = re.sub(r"\d+", " ", key)
    k = re.sub(r"\b(audio|cd|disc|track|trk|side|part|no)\b", " track ", k)
    k = re.sub(r"\s+", " ", k).strip()
    k = re.sub(r"\btrack(?: track)+\b", "track", k)
    return k in GENERIC_NAMES or len(re.sub(r"[^a-z]", "", key)) <= 2


def probe(path):
    """Header info: codec, bitrate, duration the file claims, tags."""
    cmd = ["ffprobe", "-v", "error", "-select_streams", "a:0",
           "-show_entries", "format=duration,bit_rate:format_tags:stream=codec_name,sample_rate,channels,bit_rate",
           "-of", "json", path]
    r = subprocess.run(cmd, capture_output=True, text=True, errors="replace")
    info = {"probe_error": r.stderr.strip()[:300] if r.returncode else ""}
    try:
        data = json.loads(r.stdout or "{}")
    except json.JSONDecodeError:
        data = {}
    fmt = data.get("format", {})
    st = (data.get("streams") or [{}])[0]
    tags = {k.lower(): v for k, v in (fmt.get("tags") or {}).items()}
    br = st.get("bit_rate") or fmt.get("bit_rate")
    info.update(
        codec=st.get("codec_name", ""),
        sample_rate=int(st.get("sample_rate") or 0),
        channels=int(st.get("channels") or 0),
        bitrate_kbps=round(int(br) / 1000) if br and str(br).isdigit() else 0,
        header_s=float(fmt.get("duration") or 0),
        artist=tags.get("artist", "") or tags.get("album_artist", ""),
        title=tags.get("title", ""),
        album=tags.get("album", ""),
    )
    return info


def decode(path):
    """Plays the whole song silently. Returns decoded length, error count, audio fingerprint."""
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-progress", "pipe:2", "-nostats",
           "-i", path, "-map", "0:a:0", "-f", "md5", "-"]
    r = subprocess.run(cmd, capture_output=True, text=True, errors="replace")
    out_us = 0
    errors = []
    for line in r.stderr.splitlines():
        m = re.match(r"^([a-z_]+)=(.*)$", line)
        if m:
            if m.group(1) in ("out_time_us", "out_time_ms") and m.group(2).strip().lstrip("-").isdigit():
                out_us = max(out_us, int(m.group(2)))
        elif line.strip():
            errors.append(line.strip())
    md5 = ""
    m = re.search(r"MD5=([0-9a-f]+)", r.stdout)
    if m:
        md5 = m.group(1)
    if r.returncode and not errors:
        errors.append(f"ffmpeg exit {r.returncode}")
    return {"decoded_s": round(out_us / 1e6, 2), "decode_errors": len(errors),
            "error_sample": errors[0][:200] if errors else "", "audio_md5": md5}


def check(path, size, mtime):
    rec = {"path": path, "size": size, "mtime": mtime}
    rec.update(probe(path))
    rec.update(decode(path))
    return rec


def norm(text):
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    text = re.sub(r"\[[^\]]*\]|\((?:\d+|copy|official[^)]*|audio|lyrics?[^)]*|hq|hd)\)", " ", text)
    text = re.sub(r"\b(copy of|copy)\b", " ", text)
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def name_key(path):
    stem = os.path.splitext(os.path.basename(path))[0]
    stem = re.sub(r"^\s*(?:disc\s*\d+\s*)?\d{1,3}\s*[-._)]?\s+", "", stem, flags=re.I)  # leading track number
    stem = re.sub(r"\s*\(\d+\)\s*$|\s*-\s*copy(\s*\(\d+\))?\s*$|_\d$", "", stem, flags=re.I)  # (1), - Copy
    return norm(stem)


def flags_for(r):
    f = []
    if r.get("probe_error") and not r.get("codec"):
        f.append("unreadable")
    hdr, dec = r["header_s"], r["decoded_s"]
    cut = hdr > 0 and dec < hdr - max(2.0, 0.02 * hdr)
    if cut:
        f.append("cut_short")
    if r["decode_errors"]:
        # a few errors in a song that still plays to its full length are glitches you rarely hear;
        # only many errors, or errors in a song that stops early, count as damage
        f.append("decode_errors" if cut or r["decode_errors"] > 50 else "glitches")
    if 0 < dec < 30:
        f.append("under_30s")
    if dec == 0:
        f.append("no_audio")
    return f


def score(r):
    """Higher is better: works first, then longest, then quality."""
    healthy = not ({"unreadable", "decode_errors", "cut_short", "no_audio"} & set(r["flags"]))  # "glitches" still counts as healthy
    # real average bitrate from file size, so VBR files aren't misjudged by their header
    eff_kbps = round(r["size"] * 8 / r["decoded_s"] / 1000) if r["decoded_s"] else 0
    copy_name = bool(re.search(r"\(\d+\)|\bcopy\b", os.path.basename(r["path"]), re.I))
    return (healthy, round(r["decoded_s"]), CODEC_RANK.get(r["codec"], 0), eff_kbps, -r["decode_errors"],
            not copy_name, -len(r["path"]))


class DSU:
    def __init__(self):
        self.p = {}

    def find(self, x):
        self.p.setdefault(x, x)
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a, b):
        self.p[self.find(a)] = self.find(b)


def close_len(a, b):
    if not a or not b:
        return True
    return abs(a - b) <= max(5.0, 0.05 * max(a, b))


def group(records):
    dsu = DSU()
    by_md5, by_tag, by_name = defaultdict(list), defaultdict(list), defaultdict(list)
    for i, r in enumerate(records):
        dsu.find(i)
        if r["audio_md5"] and r["decoded_s"] > 0:
            by_md5[r["audio_md5"]].append(i)
        # matching by tags or by file name is only safe when they actually name the song:
        # "Track 1" on one CD and "Track 1" on another are different songs
        if r["artist"] and r["title"] and norm(r["artist"]) not in UNKNOWN_ARTISTS and not is_generic(norm(r["title"])):
            by_tag[(norm(r["artist"]), norm(r["title"]))].append(i)
        k = name_key(r["path"])
        if not is_generic(k):
            by_name[k].append(i)
    for ids in by_md5.values():
        for j in ids[1:]:
            dsu.union(ids[0], j)
    for ids in list(by_tag.values()) + list(by_name.values()):
        # same name: only treat as the same song if lengths are close, or one copy is cut short
        # and the other is at least as long as the part that plays
        for a in range(len(ids)):
            for b in range(a + 1, len(ids)):
                ra, rb = records[ids[a]], records[ids[b]]
                cut_a, cut_b = "cut_short" in ra["flags"], "cut_short" in rb["flags"]
                cut_fits = (cut_a and rb["decoded_s"] >= ra["decoded_s"] - 2) or (cut_b and ra["decoded_s"] >= rb["decoded_s"] - 2)
                if cut_fits or close_len(ra["decoded_s"], rb["decoded_s"]):
                    dsu.union(ids[a], ids[b])
    groups = defaultdict(list)
    for i in range(len(records)):
        groups[dsu.find(i)].append(i)
    return list(groups.values())


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("root")
    ap.add_argument("--out", default=os.path.expanduser("~/music-report"))
    ap.add_argument("--jobs", type=int, default=max(1, (os.cpu_count() or 2)))
    args = ap.parse_args()

    root = os.path.abspath(args.root)
    out = os.path.abspath(os.path.expanduser(args.out))
    if out == root or out.startswith(root + os.sep):
        sys.exit("Please put --out outside the music folder, so nothing is written there.")
    os.makedirs(out, exist_ok=True)
    cache_path = os.path.join(out, "cache.jsonl")

    cache = {}
    if os.path.exists(cache_path):
        with open(cache_path, encoding="utf-8") as fh:
            for line in fh:
                try:
                    r = json.loads(line)
                    cache[(r["path"], r["size"], r["mtime"])] = r
                except (json.JSONDecodeError, KeyError):
                    pass

    todo, records, playlists, other = [], [], [], Counter()
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for fn in filenames:
            p = os.path.join(dirpath, fn)
            ext = os.path.splitext(fn)[1].lower()
            if ext in PLAYLIST_EXT:
                playlists.append(os.path.relpath(p, root))
                continue
            if ext not in AUDIO_EXT:
                other[ext or "(none)"] += 1
                continue
            try:
                st = os.stat(p)
            except OSError:
                continue
            key = (p, st.st_size, int(st.st_mtime))
            if key in cache:
                records.append(cache[key])
            else:
                todo.append(key)

    print(f"{len(records) + len(todo)} songs found, {len(todo)} to check ({len(records)} already checked).", flush=True)
    with open(cache_path, "a", encoding="utf-8") as cfh, ThreadPoolExecutor(args.jobs) as pool:
        futs = [pool.submit(check, *k) for k in todo]
        for n, fut in enumerate(as_completed(futs), 1):
            r = fut.result()
            records.append(r)
            cfh.write(json.dumps(r) + "\n")
            cfh.flush()
            if n % 50 == 0 or n == len(futs):
                print(f"  checked {n}/{len(futs)}", flush=True)

    for r in records:
        r["flags"] = flags_for(r)
    groups = group(records)
    gid = 0
    dup_groups = 0
    extra_bytes = 0
    for ids in sorted(groups, key=lambda g: records[g[0]]["path"]):
        gid += 1
        ranked = sorted(ids, key=lambda i: score(records[i]), reverse=True)
        if len(ids) > 1:
            dup_groups += 1
        for rank, i in enumerate(ranked):
            r = records[i]
            r["group"] = gid
            r["copies"] = len(ids)
            if rank == 0:
                r["pick"] = "broken" if not score(r)[0] else "keep"
            else:
                r["pick"] = "extra"
                extra_bytes += r["size"]

    records.sort(key=lambda r: (r["group"], r["pick"] != "keep", r["path"]))
    cols = ["group", "copies", "pick", "flags", "path", "artist", "title", "album", "codec", "bitrate_kbps",
            "sample_rate", "channels", "header_s", "decoded_s", "decode_errors", "error_sample", "size_mb"]
    with open(os.path.join(out, "files.csv"), "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for r in records:
            row = dict(r, flags=" ".join(r["flags"]), path=os.path.relpath(r["path"], root),
                       size_mb=round(r["size"] / 1e6, 2))
            w.writerow(row)

    picks = Counter(r["pick"] for r in records)
    flagc = Counter(f for r in records for f in r["flags"])
    fmts = Counter(r["codec"] or "unknown" for r in records)
    total = sum(r["size"] for r in records)
    lines = [
        f"Music folder: {root}",
        f"Songs: {len(records)}  ({total / 1e9:.1f} GB)",
        f"Formats: " + ", ".join(f"{k} {v}" for k, v in fmts.most_common()),
        f"Distinct songs: {len(groups)}",
        f"Songs with more than one copy: {dup_groups}",
        f"Extra copies: {picks['extra']}  ({extra_bytes / 1e9:.1f} GB could be freed)",
        f"Best copy is still damaged: {picks['broken']}",
        "Problems found (any copy): " + (", ".join(f"{k} {v}" for k, v in flagc.most_common()) or "none"),
        f"Playlist files: {len(playlists)}",
        f"Other files skipped: " + (", ".join(f"{k} {v}" for k, v in other.most_common(10)) or "none"),
        "",
        "Damaged songs with no good copy:",
    ]
    lines += [f"  {os.path.relpath(r['path'], root)}  [{' '.join(r['flags'])}]" for r in records if r["pick"] == "broken"][:200]
    with open(os.path.join(out, "summary.txt"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    print("\n".join(lines[:10]))
    print(f"\nReport written to {out} (summary.txt, files.csv). Nothing in the music folder was changed.")


if __name__ == "__main__":
    main()
