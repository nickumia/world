@echo off
rem Double-click this to download your playlists from the server into Music\Playlists.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0get_playlists.ps1" %*
