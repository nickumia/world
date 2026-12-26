#!/usr/bin/env python3
"""Make copies of your playlists that VLC can play over the network, from any folder.

Each copy ends in .m3u (VLC would mistake .m3u8 over the web for a live stream).
Your playlists in /srv/music list songs by paths like "English/Song.mp3", which only
work next to the music. This writes a copy of each one into /srv/music/_stream/ with
every song as a full web address, like http://192.168.1.20:8080/English/Song.mp3.
A copy works anywhere VLC can reach that address: opened from the browser, saved to
the phone, or opened in VLC with "Open network stream". Your original playlists are
not changed. Run it again after you change a playlist.

    python3 make_stream_playlists.py /srv/music --host 192.168.1.20
For use away from home over WireGuard, use the server's WireGuard address:
    python3 make_stream_playlists.py /srv/music --host 10.8.0.1 --out _stream_vpn
Both sets in one run (song names are read only once):
    python3 make_stream_playlists.py /srv/music --set 192.168.1.20=_stream --set 10.8.0.1=_stream_vpn
Copies of playlists you renamed or removed are moved to _extras/_stream_old/, not kept.

Copyright (c) 2026 nickumia. MIT license:
https://github.com/nickumia/world/blob/main/LICENSE
Guide: https://setsunaya.com/commons/guides/music
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import urllib.parse
from concurrent.futures import ThreadPoolExecutor


def song_name(path):
    """'Artist - Title' from the song's tags, or the file name without its ending."""
    if shutil.which("ffprobe"):
        try:
            r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration:format_tags=artist,title",
                                "-of", "json", path], capture_output=True, timeout=20)
            f = json.loads(r.stdout.decode("utf-8", "replace") or "{}").get("format", {})
            t = {k.lower(): v.strip() for k, v in f.get("tags", {}).items() if v and v.strip()}
            secs = int(float(f.get("duration", -1)))
            if t.get("title"):
                return secs, (t["artist"] + " - " + t["title"]) if t.get("artist") else t["title"]
            return secs, os.path.splitext(os.path.basename(path))[0]
        except (subprocess.SubprocessError, ValueError, OSError):
            pass
    return -1, os.path.splitext(os.path.basename(path))[0]


def read_lines(path):
    # utf-8-sig drops the invisible mark some programs put at the start of a playlist
    with open(path, encoding="utf-8-sig", errors="surrogateescape") as fh:
        return fh.read().splitlines()


def song_path(root, entry):
    """Full path of a playlist line, or None for a web address."""
    if entry.lower().startswith("file://"):
        return os.path.normpath(urllib.parse.unquote(urllib.parse.urlparse(entry).path))
    if "://" in entry:
        return None
    full = os.path.normpath(os.path.join(root, entry))
    if not os.path.exists(full):
        # some programs, VLC included, can write a space as %20
        plain = os.path.normpath(os.path.join(root, urllib.parse.unquote(entry)))
        if os.path.exists(plain):
            return plain
    return full


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("root")
    ap.add_argument("--host", help="the server's address, like 192.168.1.20 or 10.8.0.1")
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--out", default="_stream", help="folder inside the music folder for the copies")
    ap.add_argument("--set", action="append", default=[], metavar="HOST=FOLDER",
                    help="make one set of copies per --set, e.g. --set 192.168.1.20=_stream --set 10.8.0.1=_stream_vpn")
    a = ap.parse_args()
    root = os.path.abspath(a.root)
    sets = []
    for item in a.set:
        host, sep, folder = item.partition("=")
        if not sep or not host or not folder or "/" in folder or folder in (".", ".."):
            sys.exit(f"--set needs HOST=FOLDER, like 10.8.0.1=_stream_vpn (got {item!r})")
        sets.append((host, folder))
    if a.host:
        sets.append((a.host, a.out))
    if not sets:
        sys.exit("Give --host ADDRESS, or one or more --set HOST=FOLDER.")
    if not os.path.isdir(root):
        sys.exit(f"No such folder: {root}")
    # read every song's name once, so the copies show "Artist - Title" in VLC instead of a web address
    wanted = set()
    for name in os.listdir(root):
        if name.lower().endswith((".m3u8", ".m3u")):
            for line in read_lines(os.path.join(root, name)):
                s = line.strip()
                if s and not s.startswith("#"):
                    q = song_path(root, s)
                    if q and os.path.isfile(q):
                        wanted.add(q)
    print(f"Reading names of {len(wanted)} songs...", flush=True)
    with ThreadPoolExecutor(8) as ex:
        names = dict(zip(wanted, ex.map(song_name, wanted)))
    for host, folder in sets:
        write_set(root, host, a.port, folder, names)


def write_set(root, host, port, folder, names):
    out = os.path.join(root, folder)
    base = f"http://{host}:{port}/"
    os.makedirs(out, exist_ok=True)
    # copies of playlists that were renamed or removed would linger, so set the old copies aside first
    old = [f for f in os.listdir(out) if f.lower().endswith((".m3u", ".m3u8"))]
    if old:
        stash = os.path.join(root, "_extras", "_stream_old", folder)
        os.makedirs(stash, exist_ok=True)
        for f in old:
            os.replace(os.path.join(out, f), os.path.join(stash, f))
    made = songs = missing = 0
    for name in sorted(os.listdir(root)):
        if not name.lower().endswith((".m3u8", ".m3u")):
            continue
        lines = read_lines(os.path.join(root, name))
        res = []
        for line in lines:
            s = line.strip()
            if s.upper().startswith("#EXTINF"):
                continue  # replaced below with the song's own name
            full = song_path(root, s) if s and not s.startswith("#") else None
            if not full:
                res.append(line)
                continue
            rel = os.path.relpath(full, root)
            if rel.startswith(".."):
                res.append(line)
                continue
            if not os.path.exists(full):
                missing += 1
            secs, title = names.get(full, (-1, os.path.splitext(os.path.basename(rel))[0]))
            if not res or not res[0].startswith("#EXTM3U"):
                res.insert(0, "#EXTM3U")
            res.append(f"#EXTINF:{secs},{title}")
            path = rel.replace(os.sep, "/").encode("utf-8", "surrogateescape")
            res.append(base + urllib.parse.quote(path, safe="/"))
            songs += 1
        # .m3u, not .m3u8: VLC treats a web address ending in .m3u8 as a live stream (HLS) and plays nothing
        dst = os.path.join(out, os.path.splitext(name)[0] + ".m3u")
        with open(dst, "w", encoding="utf-8", errors="surrogateescape") as fh:
            fh.write("\n".join(res) + "\n")
        made += 1
    # one zip of all copies, for putting them on a phone in a single download
    import zipfile
    zpath = os.path.join(out, "playlists.zip")
    with zipfile.ZipFile(zpath + ".tmp", "w") as z:
        for f in sorted(os.listdir(out)):
            if f.endswith(".m3u"):
                z.write(os.path.join(out, f), f)
    os.replace(zpath + ".tmp", zpath)
    print(f"Wrote {made} playlists ({songs} songs) to {folder}/, plus playlists.zip for the phone.")
    if missing:
        print(f"  {missing} entries point at songs that aren't there; they were kept but won't play.")
    print(f"  Browse them: {base}{urllib.parse.quote(folder)}/  then open a playlist's address in VLC (Open Network Stream).")
    print(f"  Phone: download {base}{urllib.parse.quote(folder)}/playlists.zip and extract it into Music.")


if __name__ == "__main__":
    sys.exit(main())
