---
title: Play your own music anywhere
tagline: Keep your songs on a computer at home and play them on your phone or laptop, with no subscription and no account.
draft: true
---

You'll put your music in one folder, share that folder on your home Wi-Fi, and play it in VLC. If you want it away from home too, the last part adds a private, encrypted connection back to your house.

Steps 1 to 5 get you listening at home. You can stop there, or carry on when you want more.

## What you need

- **A computer that stays on**, running Ubuntu or a similar Linux. This guide calls it the server. An old laptop is fine.
- **Your music files**, such as MP3s.
- **[VLC](https://www.videolan.org/vlc/)**, a free player, on every device you'll listen on.

The commands go in the server's Terminal. Copy each box as it is, changing only these when you see them:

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

Copy all your songs into `/srv/music`. Folders inside it are fine, and a few big ones are easier to live with than many small ones. Leave your old copies where they are until you're finished.

<details>
<summary>Optional: find duplicates and songs that cut off</summary>

This script plays every song silently and writes a report. It never changes your music.

```sh
sudo apt install ffmpeg
wget -P ~ https://setsunaya.com/guides/music/music_check.py
python3 ~/music_check.py /srv/music
```

Open `files.csv` in the new `music-report` folder in your home folder. Each song is marked:

- **keep**: the best copy, or the only one.
- **extra**: another copy of a song you already have.
- **broken**: it stops early or can't be read, and there's no better copy.

Listen before you delete an extra. Two different songs can share a name.

</details>

## 2. Make your playlists

1. On the server, open VLC and add songs from `/srv/music`.
2. Choose **Media > Save Playlist to File**.
3. Pick the **M3U8** type and save it directly in `/srv/music`, not in a folder inside it.

## 3. Share the folder at home

This installs nginx, a small web server, and sets it to hand out your music. Only devices on your home network, or on the private connection from step 6, can reach it, and they can't change anything.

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
}
CONF
sudo ln -sf /etc/nginx/sites-available/music /etc/nginx/sites-enabled/music
sudo chmod -R o+rX /srv/music
sudo nginx -t && sudo systemctl reload nginx
```

Now find your server's address:

```sh
hostname -I
```

It's the first one listed, something like `192.168.1.20`. In your router's settings, reserve that address for the server so it doesn't change.

**Check it:** on your phone or laptop, on the same Wi-Fi, open `http://192.168.1.20:8080` in a browser. You should see your folders, and tapping a song should play it.

## 4. Make playlists that work on other devices

The playlists from step 2 only work next to the music. This script makes copies that work from any device in your home. Your originals stay as they are.

```sh
sudo apt install ffmpeg
wget -P ~ https://setsunaya.com/guides/music/make_stream_playlists.py
python3 ~/make_stream_playlists.py /srv/music --host 192.168.1.20
```

Run the last line again whenever you change a playlist. The copies also show each song's name and cover picture in VLC.

## 5. Listen

**On a laptop**

1. Open `http://192.168.1.20:8080/_stream/` in a browser. Your playlists are listed there.
2. Right-click a playlist and copy its link.
3. In VLC, choose **Media > Open Network Stream**, paste the link and press **Play**.

**On an Android phone**

1. In the phone's browser, open `http://192.168.1.20:8080/_stream/playlists.zip` to download all your playlists.
2. In the Files app, extract the zip into your **Music** folder.
3. In VLC, go to **Browse > Music** and tap a playlist.

When you change your playlists later, delete the old playlist files from **Music** first, then download and extract the zip again. Otherwise playlists you renamed or removed stay on the phone.

**On an iPhone**

Copy a playlist's link as you would on a laptop, then paste it into VLC under **Network > Open Network Stream**.

The songs stay on the server, so they don't fill up your device.

## 6. Listen away from home (optional)

WireGuard is a free, encrypted connection between your phone and your server. Only your own devices can use it. Get everything working at home first.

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

**Check it:** turn off Wi-Fi on your phone, turn on WireGuard and play a playlist.

### Use one set of playlists everywhere (optional)

With two sets you have to pick the right one for where you are. If your router can add a static route, the away-from-home playlists can work at home too, with WireGuard off, and you can drop the home set.

1. In your router's settings, find **Routing** or **Static routing**, often under **Advanced**.
2. Add a route to `10.8.0.1`, with subnet mask `255.255.255.255` and your server's address, `192.168.1.20`, as the gateway.
3. **Check it:** on home Wi-Fi with WireGuard off, open `http://10.8.0.1:8080` in a browser. You should see your folders.

If it works, use only the `_stream_vpn` playlists on every device, and delete the home ones. Turn WireGuard on only when you're away.

### In the car

Android Auto won't connect while a VPN carries all of the phone's traffic. Limit WireGuard to VLC:

1. In the WireGuard app, edit your tunnel.
2. Tap **All applications**, choose **Include only** and tick **VLC**.
3. In the phone's VPN settings, turn off **Block connections without VPN** for WireGuard.

VLC still plays over WireGuard, and Android Auto connects as usual.

## 7. Keep a backup

Your music now lives in one place, so copy it to another drive. Change `/mnt/backup` to where your drive is:

```sh
rsync -a /srv/music/ /mnt/backup/music/
```

Run it again after you add music. It never deletes from the backup, so a song you remove by mistake is still there.

## If something doesn't work

- **The page at step 3 doesn't open.** Check that both devices are on the same Wi-Fi. If your server's address doesn't start with `192.168.`, add an `allow` line for it in `/etc/nginx/sites-available/music`, then run `sudo systemctl reload nginx`.
- **It says "403 Forbidden", or new songs don't play.** Run `sudo chmod -R o+rX /srv/music` again.
- **A playlist opens but nothing plays.** Use the copies in `_stream`, not the originals.
- **It works on Wi-Fi but not away from home.** Run `sudo wg show` on the server. If your phone has no "latest handshake", check the forwarded port and your home's internet name.
- **The away-from-home playlists don't play at home.** Add the route in "Use one set of playlists everywhere". If your router can't, use the `_stream` ones at home.
- **The server has a firewall on.** Run `sudo ufw allow 8080/tcp` and `sudo ufw allow 51820/udp`.
