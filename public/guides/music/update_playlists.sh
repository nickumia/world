#!/bin/sh
# Copyright (c) 2026 nickumia. MIT license: https://github.com/nickumia/world/blob/main/LICENSE
# Guide: https://setsunaya.com/commons/guides/music
# Rebuild the playlist copies in _stream_vpn: one set that plays everywhere.
# At home the router sends 10.8.0.1 straight to the server; away, WireGuard carries it.
# Run it after you add, change, rename or remove a playlist in the music folder.
# Change these lines if the folder or the server's WireGuard address ever change.
MUSIC="${MUSIC:-/srv/music}"
VPN_IP="${VPN_IP:-10.8.0.1}"
HERE="$(cd "$(dirname "$0")" && pwd)"
exec python3 -I "$HERE/make_stream_playlists.py" "$MUSIC" --set "$VPN_IP=_stream_vpn" "$@"
