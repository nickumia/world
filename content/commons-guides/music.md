---
title: Play your own music anywhere
tagline: Every song you own, back under one roof and riding along wherever you go. No subscription, no account.
draft: true
---

Music has a way of scattering. Some of it's on an old laptop, some on a drive you forgot you owned, some on the phone from two phones ago, and there's always a pile of CD rips that all swear they're "Track 1". Paying every month to stream songs you already own never sat right with me, so here it all comes home: one folder on a computer that stays put, your Wi-Fi carrying it from room to room, and VLC playing it on whatever you happen to be holding.

By the end of step 5 you're listening at home, and you could happily stop there. I'd keep going, though. Step 6 runs a private, encrypted line back to your house, and that first drive where your own playlist follows you out of the driveway is my favorite part of the whole thing.

## What you need

- **A computer that stays on**, running Ubuntu or a Linux close to it. I'll call it the server from here on. An old laptop is perfect for this, and it beats sitting in a drawer.
- **Your music files**, MP3s or whatever you've gathered over the years.
- **[VLC](https://www.videolan.org/vlc/)**, a free player that opens nearly anything, on each device you'll listen from.
- **Python 3** on the server, for the helper scripts. Ubuntu almost always ships with it.

Every command runs in the server's Terminal. Copy the boxes exactly, and swap in your own details only where these show up:

| In this guide | Change it to |
|---|---|
| `192.168.1.20` | your server's address, which you'll find in step 3 |
| `yourname.ddns.net` | your home's internet name, only for step 6 |

## 1. Put your music in one folder

Make the folder:

```sh
sudo mkdir -p /srv/music
sudo chown $USER: /srv/music
```

Copy every song into `/srv/music`. Folders inside it are fine, and a handful of wide ones will be kinder to you later than a warren of tiny ones. Leave your old copies untouched until all of this plays, because they're the net under you while you work.

<details>
<summary>Optional: find duplicates and songs that cut off</summary>

This script listens through every song, quietly, and writes down what it hears. The music itself stays untouched.

```sh
sudo apt install ffmpeg
wget -P ~ https://setsunaya.com/guides/music/music_check.py
python3 ~/music_check.py /srv/music
```

The report lands in `files.csv`, inside a new `music-report` folder in your home folder. Each song gets one of three marks:

- **keep**: the best copy, or the only one.
- **extra**: a second copy of a song you already have.
- **broken**: it stops early or won't open, and there's no better copy to fall back on.

Give the report a second look before you act on it:

- **A glitch or two doesn't make a song broken.** The real question is whether it plays all the way to its true length. If it does, a little crackle along the way is forgivable.
- **Names lie about duplicates.** Old CD rips called "Track 1" or "Track 2" share a name and almost nothing else. Listen before you let an extra go.

</details>

<details>
<summary>Optional: sort your music into groups</summary>

Working from the report, this script keeps the best copy of each song and files it into a few big groups. Nothing moves until you tell it to, and every move can be taken back.

```sh
wget -P ~ https://setsunaya.com/guides/music/organize_music.py
python3 ~/organize_music.py /srv/music
```

That drafts a plan in `plan.csv` and `plan_summary.txt` inside `music-report`, and leaves every file where it is. Read the summary, and once it looks like your collection, let it run:

```sh
python3 ~/organize_music.py /srv/music --apply
```

- The best copy of each song goes into its group.
- Every other copy waits in `_extras`, so nothing is deleted.
- Songs with no good copy go to `_damaged`, and the ones it can't place wait in `_review`.
- Your existing playlists are repointed to the copies it kept.

To put every file back exactly where it started:

```sh
python3 ~/organize_music.py /srv/music --undo
```

The groups, and the words that steer each song into one, sit near the top of the script. Shape them around your own music before you run it. Some shapes hold up better than others:

- **A few broad groups age better than a deep tree of folders.** Let each song's details do the fine sorting.
- **Keep big groups flat**, every song named `Artist - Title.mp3`, and give an album its own folder only when the album is the point, the way a soundtrack is.
- **Let decades be playlists, not folders**, so no song has to live in two places at once.

</details>

<details>
<summary>Optional: sort the leftovers by ear</summary>

Some songs turn up nameless, and only your ear can tell where they belong. This script opens a small listening room on the server, and installs nothing.

```sh
wget -P ~ https://setsunaya.com/guides/music/review_music.py
python3 ~/review_music.py /srv/music
```

Open `http://127.0.0.1:8765` in the server's browser. For each song you can play it, scrub through it, choose a group, and type in the artist and title if they come to you. Every choice saves as you make it. To work through another folder, add `--folder _damaged`.

When you've had enough for one sitting, move and rename what you sorted:

```sh
python3 ~/review_music.py /srv/music --apply
```

`--undo` puts it all back. For songs already in their groups that only need names, hand it a list of file paths with `--list` and leave the group alone.

Some songs can stay nameless for good. They sound exactly the same.

</details>

<details>
<summary>Optional: fix song names and details safely</summary>

VLC reads each song's artist and title from details tucked inside the file. This rewrites only those details and carries the sound across untouched:

```sh
ffmpeg -i "in.mp3" -map 0 -c copy -metadata artist="Artist" -metadata title="Title" "out.mp3"
```

To be certain the sound came through intact, run this on both files and keep the new one only when the two match:

```sh
ffmpeg -v error -i "in.mp3" -map 0:a:0 -c copy -f md5 -
```

`review_music.py --apply` does both of these for the names you type. If you look songs up in [MusicBrainz](https://musicbrainz.org/), a free music database, keep to one lookup a second, which is what they ask of everyone. Cover art goes in the same copy-only way.

</details>

## 2. Make your playlists

1. On the server, open VLC and add songs from `/srv/music`.
2. Choose **Media > Save Playlist to File**.
3. Pick the **M3U8** type and save it directly in `/srv/music`, not in a folder inside it.

Saved at the top, a playlist lists songs by short paths like `English/Artist - Title.mp3`, and those survive if the whole folder ever moves house. A full path like `C:\Users\...` snaps the moment the songs move.

## 3. Share the folder at home

This installs nginx, a small, sturdy web server, and points it at your music. Only devices on your home network, or on the private line from step 6, can reach it, and even they can only listen.

```sh
sudo apt install nginx
sudo tee /etc/nginx/sites-available/music >/dev/null <<'CONF'
server {
    listen 8080;
    root /srv/music;
    autoindex on;
    charset utf-8;
    allow 192.168.0.0/16;
    allow 10.8.0.0/24;
    allow 127.0.0.1;
    deny all;
    location / { limit_except GET HEAD { deny all; } }
}
CONF
sudo ln -sf /etc/nginx/sites-available/music /etc/nginx/sites-enabled/music
sudo chmod -R o+rX /srv/music
sudo nginx -t && sudo systemctl reload nginx
```

The `allow` lines are the guest list: your home network and the private line, nobody else. `limit_except` makes it a one-way door that hands files out and never takes any in.

Now find your server's address:

```sh
hostname -I
```

It's the first one listed, something like `192.168.1.20`. Reserve it for the server in your router's settings, so it doesn't wander.

**Check it:** on your phone or laptop, on the same Wi-Fi, open `http://192.168.1.20:8080` in a browser. Your folders should be there waiting, and tapping any song should start it.

## 4. Make playlists that work on other devices

The playlists from step 2 only make sense sitting next to the music. This script makes copies that can travel to any device in the house, and leaves your originals alone.

```sh
sudo apt install ffmpeg
wget -P ~ https://setsunaya.com/guides/music/make_stream_playlists.py
python3 ~/make_stream_playlists.py /srv/music --host 192.168.1.20
```

Run that last line again whenever a playlist changes. The copies carry each song's name and cover art into VLC, too. When you rename or retire a playlist, its old copy moves to `_extras/_stream_old`, so stale names don't haunt your devices.

They end in `.m3u` on purpose. nginx labels `.m3u8` files as live video, and VLC would politely open them and play nothing.

## 5. Listen

**On a laptop**

1. Open `http://192.168.1.20:8080/_stream/` in a browser. Your playlists are listed there.
2. Right-click a playlist and copy its link.
3. In VLC, choose **Media > Open Network Stream**, paste the link and press **Play**.

To keep the playlists on a Windows laptop, download [`Get playlists.bat`](/guides/music/windows/Get%20playlists.bat) and [`get_playlists.ps1`](/guides/music/windows/get_playlists.ps1) into the same folder. They expect the single set of playlists from step 6, so until you get there, change the two lines at the top of `get_playlists.ps1` to `http://192.168.1.20:8080` and `_stream`. Double-click `Get playlists.bat` and your playlists show up in VLC under **My Music > Playlists**. Only the small playlist files land on the laptop, and the songs still stream from the server. Double-click it again whenever a playlist changes.

**On an Android phone**

1. In the phone's browser, open `http://192.168.1.20:8080/_stream/playlists.zip` to download all your playlists.
2. In the Files app, extract the zip into your **Music** folder.
3. In VLC, go to **Browse > Music** and tap a playlist.

When your playlists change, clear the old playlist files out of **Music** first, then download and extract the zip again. Skip that, and the ones you renamed or removed stay behind on the phone.

For a playlist to show up in VLC's **Playlists** tab, play it, open the player, tap **⋮** and choose **Save playlist**. That copy is VLC's own, so save it again after the playlist changes on the server.

**On an iPhone**

Copy a playlist's link as you would on a laptop, then paste it into VLC under **Network > Open Network Stream**.

The songs never leave the server, so your devices keep their space for everything else.

## 6. Listen away from home (optional)

WireGuard is a free, encrypted line between your phone and your server, and only your own devices can use it. Have everything humming at home first, because a problem is much easier to chase down one layer at a time.

### Check that your home can be reached

Find the internet address (often called **WAN IP**) in your router's settings and compare it with the IPv4 address on [whatismyip.com](https://www.whatismyip.com/).

- **They match:** carry on.
- **They're different:** your internet provider is sharing one address across many homes, so the outside can't find yours yet. Ask them for a public IP address.

### Set up your router

1. **Give your home a name.** Your home's address can shift under you, so sign up for a free dynamic DNS name, from [No-IP](https://www.noip.com/) for example, and enter it under **Dynamic DNS** in your router so the name keeps up.
2. **Forward one port.** Send **UDP port 51820** to your server's address. Leave 8080 alone, because forwarding it would set your music server out on the open internet.

### Set up the server

Install WireGuard and open an administrator session:

```sh
sudo apt install wireguard qrencode
sudo -i
```

Put your home's name in the first line, then paste the rest. It sets up the server, a phone and a laptop. If this computer already runs WireGuard, stop here, because this would overwrite its `wg0` settings.

```sh
HOME_NAME=yourname.ddns.net
```

```sh
cd /etc/wireguard && umask 077
for n in server phone laptop; do wg genkey | tee $n.key | wg pubkey > $n.pub; done

cat > wg0.conf <<EOF
[Interface]
Address = 10.8.0.1/24
ListenPort = 51820
PrivateKey = $(cat server.key)

[Peer]
PublicKey = $(cat phone.pub)
AllowedIPs = 10.8.0.2/32

[Peer]
PublicKey = $(cat laptop.pub)
AllowedIPs = 10.8.0.3/32
EOF

for device in phone:2 laptop:3; do
name=${device%:*}
cat > $name.conf <<EOF
[Interface]
PrivateKey = $(cat $name.key)
Address = 10.8.0.${device#*:}/32

[Peer]
PublicKey = $(cat server.pub)
Endpoint = $HOME_NAME:51820
AllowedIPs = 10.8.0.1/32
EOF
done

systemctl enable --now wg-quick@wg0
exit
```

**Check it:** `sudo wg show` should list `wg0`, "listening port: 51820" and two peers.

### Connect your phone

1. Install the **WireGuard** app.
2. On the server, show the phone's setup code:

   ```sh
   sudo qrencode -t ansiutf8 -r /etc/wireguard/phone.conf
   ```

3. In the app, tap **+**, choose to scan a QR code, and scan it.

Treat that code like a house key: don't share it, and don't keep a picture of it.

<details>
<summary>Connect a laptop too</summary>

Copy the laptop's settings to your home folder:

```sh
sudo install -m 600 -o $USER /etc/wireguard/laptop.conf ~/laptop.conf
```

Move that file to the laptop with a USB stick. In the WireGuard app, choose **Import tunnel(s) from file**. Then delete both copies, because that file is the same kind of key.

</details>

### Make the away-from-home playlists

```sh
python3 ~/make_stream_playlists.py /srv/music --host 10.8.0.1 --out _stream_vpn
```

Turn WireGuard on and repeat step 5, using `http://10.8.0.1:8080/_stream_vpn/` in place of the home address. On Android, extract this zip into its own folder inside **Music**, something like `Away`, since these playlists share names with the home ones. Run this line again whenever a playlist changes, too.

To make both sets in one pass, reading each song's details only once:

```sh
python3 ~/make_stream_playlists.py /srv/music --set 192.168.1.20=_stream --set 10.8.0.1=_stream_vpn
```

**Check it:** turn off your phone's Wi-Fi, switch WireGuard on, and play something.

You can leave WireGuard on. It sits silent until you press play, and costs next to nothing.

### Use one set of playlists everywhere (optional)

Two sets means remembering which one matches where you're standing. If your router can add a static route, the away-from-home playlists work at home too, with WireGuard off, and the home set can go.

1. In your router's settings, find **Routing** or **Static routing**, often under **Advanced**.
2. Add a route to `10.8.0.1`, with subnet mask `255.255.255.255` and your server's address, `192.168.1.20`, as the gateway.
3. **Check it:** on home Wi-Fi with WireGuard off, open `http://10.8.0.1:8080` in a browser. You should see your folders.

If it does, use just the `_stream_vpn` playlists on every device and delete the home ones. WireGuard only needs to be on when you're out.

To rebuild that one set with a single command, download [`update_playlists.sh`](/guides/music/update_playlists.sh) next to `make_stream_playlists.py`:

```sh
wget -P ~ https://setsunaya.com/guides/music/update_playlists.sh
sh ~/update_playlists.sh
```

If your music isn't in `/srv/music`, change the `MUSIC` line at the top first. The Windows laptop script from step 5 already uses this set.

### In the car

Android Auto refuses to connect while a VPN carries all of the phone's traffic, so give WireGuard only VLC to look after:

1. In the WireGuard app, edit your tunnel.
2. Tap **All applications**, choose **Include only** and tick **VLC**.
3. In the phone's VPN settings, turn off **Block connections without VPN** for WireGuard.

VLC keeps playing over WireGuard, and Android Auto connects like it always did.

## 7. Keep a backup

All of your music lives in one place now, and that makes the place precious. Keep a second copy on another drive, changing `/mnt/backup` to wherever yours is mounted:

```sh
rsync -a /srv/music/ /mnt/backup/music/
```

Run it again whenever you add music. It never deletes anything from the backup, so a song you lose by mistake is still sitting there for you.

## If something doesn't work

- **The page at step 3 doesn't open.** Check that both devices are on the same Wi-Fi. If your server's address doesn't start with `192.168.`, add an `allow` line for it in `/etc/nginx/sites-available/music`, then run `sudo systemctl reload nginx`.
- **It says "403 Forbidden", or new songs don't play.** Run `sudo chmod -R o+rX /srv/music` again.
- **A playlist opens but nothing plays.** Use the copies in `_stream`, not the originals. They hold full web addresses and end in `.m3u`.
- **VLC shows web addresses instead of song names.** Run `make_stream_playlists.py` again.
- **VLC says your input can't be opened.** Check the address against what `hostname -I` printed.
- **Files show lock icons in the file manager.** Run `sudo chown -R $USER: /srv/music`.
- **A song is marked broken but sounds fine.** Go by whether it plays to its real length, not by a glitch count.
- **It works on Wi-Fi but not away from home.** Run `sudo wg show` on the server. If your phone has no "latest handshake", check the forwarded port and your home's internet name.
- **The away-from-home playlists don't play at home.** Add the route in "Use one set of playlists everywhere". If your router can't, use the `_stream` ones at home.
- **The server has a firewall on.** Run `sudo ufw allow 8080/tcp` and `sudo ufw allow 51820/udp`.

## Good habits

- **Delete nothing your ears haven't checked.** Set copies aside and decide later, with fresh ears.
- **Log every move and keep it reversible.** A big reshuffle is far less daunting when nothing's final.
- **Get it right at home before you open the door to the outside.** One problem at a time is plenty.
