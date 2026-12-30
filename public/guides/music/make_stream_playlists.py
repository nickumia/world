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

Each copy also names itself (#PLAYLIST), so newer VLC can show "Road Trip" rather than
"Road Trip.m3u", and points each song at its cover picture (#EXTALBUMARTURL), so VLC can
show the cover while it plays. Covers are pulled out of the songs once, into _art/, and
reused on later runs. --no-art skips them.

Your own playlists can sit in a Playlists folder inside the music folder (it is used when it
exists), or loose in the music folder itself. Song lines are read relative to the playlist's
own folder, like any player reads them, with the music folder as a fallback.

Copyright (c) 2026 nickumia. MIT license:
https://github.com/nickumia/world/blob/main/LICENSE
Guide: https://setsunaya.com/commons/guides/music
"""
import hashlib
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


def song_art(root, path):
    """Web path (under _art/) of the song's cover picture, pulled out once and reused; None if it has none."""
    rel = os.path.relpath(path, root).encode("utf-8", "surrogateescape")
    dst = os.path.join(root, "_art", hashlib.sha1(rel).hexdigest()[:16] + ".jpg")
    none = dst + ".none"
    try:
        mt = os.path.getmtime(path)
        if os.path.exists(dst) and os.path.getmtime(dst) >= mt:
            return os.path.relpath(dst, root)
        if os.path.exists(none) and os.path.getmtime(none) >= mt:
            return None
        if not shutil.which("ffmpeg"):
            return None
        tmp = dst + ".tmp.jpg"
        r = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", path, "-an", "-map", "0:v:0",
                            "-frames:v", "1", "-vf", "scale='min(500,iw)':-2", "-q:v", "3", tmp],
                           capture_output=True, timeout=30)
        if r.returncode == 0 and os.path.exists(tmp) and os.path.getsize(tmp) > 0:
            os.replace(tmp, dst)
            return os.path.relpath(dst, root)
        if os.path.exists(tmp):
            os.remove(tmp)
        open(none, "w").close()  # remember that this song has no picture
    except (subprocess.SubprocessError, OSError):
        pass
    return None


def entry_path(root, s, here=None):
    """Where a playlist line points, as a full path, or None for a web stream.

    Handles plain relative paths (from the playlist's folder, then from the music folder),
    file:// addresses, and paths with %20-style escapes, which VLC and other players often write."""
    if s.lower().startswith("file://"):
        p = urllib.parse.urlparse(s).path
        return os.path.normpath(urllib.parse.unquote(p, errors="surrogateescape"))
    if "://" in s:
        return None
    first = None
    for base in ([here] if here and here != root else []) + [root]:
        for t in (s, urllib.parse.unquote(s, errors="surrogateescape") if "%" in s else None):
            if t is None:
                continue
            q = os.path.normpath(os.path.join(base, t))
            if first is None:
                first = q
            if os.path.exists(q):
                return q
    return first


def playlist_dir(root):
    """The folder that holds your own playlists: Playlists/ if it exists, else the music folder."""
    d = os.path.join(root, "Playlists")
    return d if os.path.isdir(d) else root


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("root")
    ap.add_argument("--host", help="the desktop's address, like 192.168.1.20 or 10.8.0.1")
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--out", default="_stream", help="folder inside the music folder for the copies")
    ap.add_argument("--set", action="append", default=[], metavar="HOST=FOLDER",
                    help="make one set of copies per --set, e.g. --set 192.168.1.20=_stream --set 10.8.0.1=_stream_vpn")
    ap.add_argument("--no-art", action="store_true", help="don't point songs at their cover pictures")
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
    pdir = playlist_dir(root)
    print(f"Reading playlists in {pdir}", flush=True)
    for name in os.listdir(pdir):
        if name.lower().endswith((".m3u8", ".m3u")):
            with open(os.path.join(pdir, name), encoding="utf-8", errors="surrogateescape") as fh:
                for line in fh.read().splitlines():
                    s = line.strip()
                    q = entry_path(root, s, pdir) if s and not s.startswith("#") else None
                    if q:
                        if os.path.isfile(q):
                            wanted.add(q)
    print(f"Reading names of {len(wanted)} songs...", flush=True)
    with ThreadPoolExecutor(8) as ex:
        names = dict(zip(wanted, ex.map(song_name, wanted)))
    art = {}
    if not a.no_art:
        os.makedirs(os.path.join(root, "_art"), exist_ok=True)
        print("Finding cover pictures (slow only the first time)...", flush=True)
        with ThreadPoolExecutor(8) as ex:
            art = {k: v for k, v in zip(wanted, ex.map(lambda q: song_art(root, q), wanted)) if v}
        print(f"  {len(art)} of {len(wanted)} songs have a cover picture.")
    for host, folder in sets:
        write_set(root, host, a.port, folder, names, art)


def write_set(root, host, port, folder, names, art=None):
    art = art or {}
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
    pdir = playlist_dir(root)
    for name in sorted(os.listdir(pdir)):
        if not name.lower().endswith((".m3u8", ".m3u")):
            continue
        with open(os.path.join(pdir, name), encoding="utf-8", errors="surrogateescape") as fh:
            lines = fh.read().splitlines()
        res = []
        for line in lines:
            s = line.strip()
            if s.upper().startswith(("#EXTINF", "#PLAYLIST:", "#EXTALBUMARTURL:")):
                continue  # replaced below with the song's own name, picture and the playlist's name
            full_in = entry_path(root, s, pdir) if s and not s.startswith("#") else None
            if full_in is None:
                res.append(line)
                continue
            rel = os.path.relpath(full_in, root)
            if rel.startswith(".."):
                res.append(line)
                continue
            full = os.path.join(root, rel)
            if not os.path.exists(full):
                missing += 1
            secs, title = names.get(os.path.normpath(full), (-1, os.path.splitext(os.path.basename(rel))[0]))
            if not res or not res[0].startswith("#EXTM3U"):
                res.insert(0, "#EXTM3U")
            if len(res) < 2 or not res[1].startswith("#PLAYLIST:"):
                res.insert(1, "#PLAYLIST:" + os.path.splitext(name)[0])
            pic = art.get(os.path.normpath(full))
            if pic:
                res.append("#EXTALBUMARTURL:" + base + urllib.parse.quote(pic.replace(os.sep, "/")))
            res.append(f"#EXTINF:{secs},{title}")
            path = rel.replace(os.sep, "/").encode("utf-8", "surrogateescape")
            res.append(base + urllib.parse.quote(path, safe="/"))
            songs += 1
        # .m3u, not .m3u8: VLC treats a web address ending in .m3u8 as a live stream (HLS) and plays nothing
        dst = os.path.join(out, os.path.splitext(name)[0] + ".m3u")
        with open(dst, "w", encoding="utf-8") as fh:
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
    print(f"  In VLC: Open network stream -> {base}{urllib.parse.quote(folder)}/  then pick a playlist.")
    print(f"  Phone: download {base}{urllib.parse.quote(folder)}/playlists.zip and extract it into Music.")


if __name__ == "__main__":
    sys.exit(main())
