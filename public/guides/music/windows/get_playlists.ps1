# Copyright (c) 2026 nickumia. MIT license: https://github.com/nickumia/world/blob/main/LICENSE
# Guide: https://setsunaya.com/commons/guides/music
# Downloads your playlists from the server into Music\Playlists\Streaming on this computer.
# One set plays everywhere: at home the router sends 10.8.0.1 straight to the server,
# and away from home WireGuard carries it.
# The playlists list songs by full web address, so VLC streams them; no songs are copied to this computer.
# Run it again whenever you change a playlist. Nothing else on this computer is touched.
param(
    [string]$Server = "http://10.8.0.1:8080",
    [string]$Folder = "_stream_vpn",
    [string]$Dest = (Join-Path ([Environment]::GetFolderPath("MyMusic")) "Playlists")
)
$ErrorActionPreference = "Stop"

function Get-PlaylistSet([string]$Server, [string]$Folder, [string]$Into) {
    $base = $Server.TrimEnd("/") + "/" + $Folder.Trim("/") + "/"
    try {
        $page = Invoke-WebRequest -Uri $base -UseBasicParsing -TimeoutSec 5
    } catch {
        return -1
    }
    $links = [regex]::Matches($page.Content, 'href="([^"?/]+\.m3u8?)"') | ForEach-Object { $_.Groups[1].Value } | Sort-Object -Unique
    # If a playlist exists as both .m3u and .m3u8, keep only the .m3u (VLC plays it over the web)
    $names = @{}
    foreach ($l in $links) {
        $stem = [System.IO.Path]::GetFileNameWithoutExtension([Uri]::UnescapeDataString($l))
        if (-not $names.ContainsKey($stem) -or $l.ToLower().EndsWith(".m3u")) { $names[$stem] = $l }
    }
    if ($names.Count -eq 0) { return 0 }
    # download into a fresh folder first, so a dropped connection never leaves a half-updated set
    $tmp = $Into + ".new"
    if (Test-Path $tmp) { Remove-Item -Recurse -Force $tmp }
    New-Item -ItemType Directory -Force -Path $tmp | Out-Null
    try {
        foreach ($stem in ($names.Keys | Sort-Object)) {
            Invoke-WebRequest -Uri ($base + $names[$stem]) -UseBasicParsing -OutFile (Join-Path $tmp ($stem + ".m3u")) -TimeoutSec 30
        }
    } catch {
        Remove-Item -Recurse -Force $tmp
        return -1
    }
    # keep the previous set as .old until the new one is in place
    $old = $Into + ".old"
    if (Test-Path $old) { Remove-Item -Recurse -Force $old }
    if (Test-Path $Into) { Rename-Item $Into $old }
    Rename-Item $tmp (Split-Path $Into -Leaf)
    if (Test-Path $old) { Remove-Item -Recurse -Force $old }
    return $names.Count
}

New-Item -ItemType Directory -Force -Path $Dest | Out-Null
$count = Get-PlaylistSet $Server $Folder (Join-Path $Dest "Streaming")

Write-Host ""
if ($count -gt 0) { Write-Host "Updated $count playlists in $(Join-Path $Dest 'Streaming')." }
else { Write-Host "Couldn't reach the server, so nothing changed. Check that the server is on, and that you're on home Wi-Fi or WireGuard is connected." }
foreach ($old in @("Home", "Away")) {
    if (Test-Path (Join-Path $Dest $old)) { Write-Host "The old $old folder in $Dest can be deleted now." }
}
Write-Host ""
Write-Host "In VLC, look under My Music > Playlists."
Read-Host "Press Enter to close"
