---
title: Play your own music anywhere
tagline: Your whole collection, kept at home and playable anywhere, with no subscription and no account.
draft: true
---

Your music comes together in one folder, that folder is shared across your home Wi-Fi, and VLC plays it on whatever device is in your hand. If you want it away from home as well, the last part opens a private, encrypted line back to your house.

Steps 1 to 5 have you listening at home. That's a complete setup on its own, and the rest can wait until you want it.

## What you need

- **A computer that stays on**, running Ubuntu or a similar Linux. This guide calls it the server. An old laptop does nicely, and it's a good second life for one.
- **Your music files**, such as MP3s.
- **[VLC](https://www.videolan.org/vlc/)**, a free player, on every device you'll listen on.
- **Python 3** on the server, for the helper scripts. Ubuntu usually has it already.

Every command goes into the server's Terminal. Copy each box exactly as written, changing only these when they appear:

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

Copy all your songs into `/srv/music`. Folders inside it are fine, and a few broad ones are easier to live with than a maze of small ones. Leave your old copies where they are until everything works, since they're your safety net.

<details>
<summary>Optional: find duplicates and songs that cut off</summary>

This script listens to every song silently and writes up what it finds. It never touches the music itself.

```sh
sudo apt install ffmpeg
wget -P ~ https://setsunaya.com/guides/music/music_check.py
python3 ~/music_check.py /srv/music
```

Open `files.csv` in the new `music-report` folder in your home folder. Each song is marked:

- **keep**: the best copy, or the only one.
- **extra**: another copy of a song you already have.
- **broken**: it stops early or can't be read, and there's no better copy.

Two things worth knowing before you act on the report:

- **A few glitches aren't a broken song.** What matters is whether a song plays to its real length. A song with a tiny glitch that still plays to the end counts as fine.
- **Don't trust names for duplicates.** CD rips named "Track 1" or "Track 2" can match by name and be completely different songs. Listen before you delete an extra.

</details>

<details>
<summary>Optional: sort your music into groups</summary>

This script uses the report to keep the best copy of each song and sort it into a few big groups. It moves nothing until you say so, and every move can be undone.

```sh
wget -P ~ https://setsunaya.com/guides/music/organize_music.py
python3 ~/organize_music.py /srv/music
```

That writes a plan to `plan.csv` and `plan_summary.txt` in `music-report`, and moves nothing yet. Read the summary, and when it looks right, carry it out:

```sh
python3 ~/organize_music.py /srv/music --apply
```

- The best copy of each song goes into its group.
- Other copies go to `_extras`, so nothing is deleted.
- Songs with no good copy go to `_damaged`, and songs it can't place go to `_review`.
- Your old playlists are updated to point at the kept copies.

To put every file back where it was:

```sh
python3 ~/organize_music.py /srv/music --undo
```

The groups, and the words that decide which song goes where, sit near the top of the script. Shape them around your own music before you run it. A few things that help:

- **Fewer, broader groups beat a deep tree of folders.** Song details do the finer sorting.
- **Keep big groups flat**, with every song named `Artist - Title.mp3`, and keep a folder per album only where the album matters, like soundtracks.
- **Make decades into playlists, not folders**, so a song never has to live in two places.

</details>

<details>
<summary>Optional: sort the leftovers by ear</summary>

Some songs arrive with no useful name, and only your ear can place them. This script opens a small listening page on the server, and installs nothing.

```sh
wget -P ~ https://setsunaya.com/guides/music/review_music.py
python3 ~/review_music.py /srv/music
```

Open `http://127.0.0.1:8765` in the server's browser. For each song you can play it, skip around, pick a group, and type the artist and title if you know them. Your choices save as you go. To sort another folder, add `--folder _damaged`.

When you're done, move and rename what you sorted:

```sh
python3 ~/review_music.py /srv/music --apply
```

`--undo` puts it all back. To name songs that are already in their groups, give it a list of file paths with `--list`, and leave the group as it is.

It's fine to leave a few songs nameless. They play just the same.

</details>

<details>
<summary>Optional: fix song names and details safely</summary>

VLC shows each song's artist and title from details inside the file. This changes only the details and copies the sound as it is:

```sh
ffmpeg -i "in.mp3" -map 0 -c copy -metadata artist="Artist" -metadata title="Title" "out.mp3"
```

To be sure the sound didn't change, compare this for both files, and keep the new one only if they match:

```sh
ffmpeg -v error -i "in.mp3" -map 0:a:0 -c copy -f md5 -
```

`review_music.py --apply` does both for the names you type. If you look up details in [MusicBrainz](https://musicbrainz.org/), a free music database, keep to one lookup per second. You can add cover pictures to songs the same copy-only way.

</details>

## 2. Make your playlists

1. On the server, open VLC and add songs from `/srv/music`.
2. Choose **Media > Save Playlist to File**.
3. Pick the **M3U8** type and save it directly in `/srv/music`, not in a folder inside it.

Saving at the top lets VLC list songs by short paths like `English/Artist - Title.mp3`, which keep working when you move the whole folder. A full path like `C:\Users\...` breaks as soon as the songs move.

## 3. Share the folder at home

This installs nginx, a small web server, and sets it to serve your music. Only devices on your home network, or on the private connection from step 6, can reach it, and they can't change anything.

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

The `allow` lines let in only your home network and the private connection, and `limit_except` means it can only hand files out, never receive them.

Now find your server's address:

```sh
hostname -I
```

It's the first one listed, something like `192.168.1.20`. In your router's settings, reserve that address for the server so it doesn't change.

**Check it:** on your phone or laptop, on the same Wi-Fi, open `http://192.168.1.20:8080` in a browser. You should see your folders, and a tap on any song should start it playing.

## 4. Make playlists that work on other devices

The playlists from step 2 only work beside the music itself. This script makes copies that travel to any device in your home. Your originals stay as they are.

```sh
sudo apt install ffmpeg
wget -P ~ https://setsunaya.com/guides/music/make_stream_playlists.py
python3 ~/make_stream_playlists.py /srv/music --host 192.168.1.20
```

Run the last line again whenever you change a playlist. The copies also show each song's name and cover picture in VLC. Copies of playlists you renamed or removed are moved to `_extras/_stream_old`, so old names don't linger on your devices.

The copies end in `.m3u` on purpose. nginx labels `.m3u8` files as a live video stream, so VLC would open them and play nothing.

## 5. Listen

**On a laptop**

1. Open `http://192.168.1.20:8080/_stream/` in a browser. Your playlists are listed there.
2. Right-click a playlist and copy its link.
3. In VLC, choose **Media > Open Network Stream**, paste the link and press **Play**.

To keep the playlists on a Windows laptop, download [`Get playlists.bat`](/guides/music/windows/Get%20playlists.bat) and [`get_playlists.ps1`](/guides/music/windows/get_playlists.ps1) into the same folder. They're set up for the one set of playlists in step 6, so until then, edit the two lines at the top of `get_playlists.ps1` to `http://192.168.1.20:8080` and `_stream`. Double-click `Get playlists.bat`, and your playlists appear in VLC under **My Music > Playlists**. Only the small playlist files are stored, and the songs still stream from the server. Double-click it again whenever you change a playlist.

**On an Android phone**

1. In the phone's browser, open `http://192.168.1.20:8080/_stream/playlists.zip` to download all your playlists.
2. In the Files app, extract the zip into your **Music** folder.
3. In VLC, go to **Browse > Music** and tap a playlist.

When you change your playlists later, delete the old playlist files from **Music** first, then download and extract the zip again. Otherwise playlists you renamed or removed stay on the phone.

To see a playlist in VLC's **Playlists** tab, play it, open the player, tap **⋮** and choose **Save playlist**. That copy belongs to VLC, so save it again after you change the playlist on the server.

**On an iPhone**

Copy a playlist's link as you would on a laptop, then paste it into VLC under **Network > Open Network Stream**.

The songs stay on the server, so your device keeps its space.

## 6. Listen away from home (optional)

WireGuard is a free, encrypted connection between your phone and your server, open only to your own devices. Get everything working at home first, since it's far easier to troubleshoot one layer at a time.

### Check that your home can be reached

Find the internet address (often called **WAN IP**) in your router's settings and compare it with the IPv4 address on [whatismyip.com](https://www.whatismyip.com/).

- **They match:** carry on.
- **They're different:** your internet provider shares one address between many homes, so this won't work yet. Ask them for a public IP address.

### Set up your router

1. **Give your home a name.** Your home's address can change, so sign up for a free dynamic DNS name, such as one from [No-IP](https://www.noip.com/). Enter it under **Dynamic DNS** in your router so it stays up to date.
2. **Forward one port.** Send **UDP port 51820** to your server's address. Don't forward 8080, because that would put your music server on the open internet.

### Set up the server

Install WireGuard and open an administrator session:

```sh
sudo apt install wireguard qrencode
sudo -i
```

Put your own name in the first line, then paste the rest. It sets up the server, a phone and a laptop. If you already use WireGuard on this computer, stop here, because this replaces its `wg0` settings.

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

That code is a key to your server, so don't share it or save a picture of it.

<details>
<summary>Connect a laptop too</summary>

Copy the laptop's settings to your home folder:

```sh
sudo install -m 600 -o $USER /etc/wireguard/laptop.conf ~/laptop.conf
```

Move that file to the laptop with a USB stick. In the WireGuard app, choose **Import tunnel(s) from file**. Then delete both copies, because the file is a key to your server.

</details>

### Make the away-from-home playlists

```sh
python3 ~/make_stream_playlists.py /srv/music --host 10.8.0.1 --out _stream_vpn
```

Turn WireGuard on and repeat step 5, using `http://10.8.0.1:8080/_stream_vpn/` in place of the home address. On Android, extract this zip into a new folder inside **Music**, such as `Away`, because these playlists have the same names as the home ones. Run this line again too whenever you change a playlist.

To make both sets in one run, which reads each song's details only once:

```sh
python3 ~/make_stream_playlists.py /srv/music --set 192.168.1.20=_stream --set 10.8.0.1=_stream_vpn
```

**Check it:** turn off Wi-Fi on your phone, turn on WireGuard and play a playlist.

Leaving WireGuard on costs almost nothing, because it stays quiet until you press play.

### Use one set of playlists everywhere (optional)

Two sets means choosing the right one for wherever you happen to be. If your router can add a static route, the away-from-home playlists can work at home too, with WireGuard off, and you can drop the home set.

1. In your router's settings, find **Routing** or **Static routing**, often under **Advanced**.
2. Add a route to `10.8.0.1`, with subnet mask `255.255.255.255` and your server's address, `192.168.1.20`, as the gateway.
3. **Check it:** on home Wi-Fi with WireGuard off, open `http://10.8.0.1:8080` in a browser. You should see your folders.

If it works, use only the `_stream_vpn` playlists on every device, and delete the home ones. Turn WireGuard on only when you're away.

To remake that one set with a single command, download [`update_playlists.sh`](/guides/music/update_playlists.sh) next to `make_stream_playlists.py`:

```sh
wget -P ~ https://setsunaya.com/guides/music/update_playlists.sh
sh ~/update_playlists.sh
```

If your music isn't in `/srv/music`, change the `MUSIC` line at the top first. The Windows laptop script from step 5 already uses this set.

### In the car

Android Auto won't connect while a VPN carries all of the phone's traffic. Limit WireGuard to VLC:

1. In the WireGuard app, edit your tunnel.
2. Tap **All applications**, choose **Include only** and tick **VLC**.
3. In the phone's VPN settings, turn off **Block connections without VPN** for WireGuard.

VLC still plays over WireGuard, and Android Auto connects as usual.

## 7. Keep a backup

Your music now lives in one place, which makes it precious, so keep a second copy on another drive. Change `/mnt/backup` to where your drive is:

```sh
rsync -a /srv/music/ /mnt/backup/music/
```

Run it again after you add music. It never deletes from the backup, so a song you remove by mistake is still waiting there.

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

- **Delete nothing you haven't checked by ear.** Set copies aside first, and decide later with a clear head.
- **Keep every move logged and reversible.** Big changes feel far less daunting when nothing is final.
- **Settle it at home before you open it to the outside.** One problem at a time.
