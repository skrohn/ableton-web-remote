@echo off
setlocal

for %%I in ("%~dp0..") do set "APP_DIR=%%~fI"
set "REPO=skrohn/ableton-web-remote"
set "FALLBACK_BRANCH=main"

echo ============================================================
echo   Ableton Web Remote - Updater (Windows)
echo ============================================================
echo.
echo Checking latest release on GitHub (%REPO%)...

powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$ErrorActionPreference = 'Stop';" ^
  "$repo = '%REPO%';" ^
  "$tag = $null;" ^
  "try {" ^
  "  $rel = Invoke-RestMethod -Uri ('https://api.github.com/repos/' + $repo + '/releases/latest') -Headers @{ 'User-Agent' = 'AbletonWebRemote-Updater' };" ^
  "  if ($rel.tag_name) { $tag = $rel.tag_name }" ^
  "} catch {}" ^
  "if ($tag) {" ^
  "  $zipUrl = 'https://github.com/' + $repo + '/archive/refs/tags/' + $tag + '.zip';" ^
  "  $label = $tag;" ^
  "} else {" ^
  "  $zipUrl = 'https://github.com/' + $repo + '/archive/refs/heads/%FALLBACK_BRANCH%.zip';" ^
  "  $label = '%FALLBACK_BRANCH% (latest)';" ^
  "}" ^
  "Write-Host ('Downloading Ableton Web Remote ' + $label + '...');" ^
  "$tmp = Join-Path ([System.IO.Path]::GetTempPath()) ('awr-' + [guid]::NewGuid().ToString());" ^
  "$extractRoot = Join-Path $tmp 'extracted';" ^
  "New-Item -ItemType Directory -Path $extractRoot -Force | Out-Null;" ^
  "try {" ^
  "  $zip = Join-Path $tmp 'release.zip';" ^
  "  Invoke-WebRequest -Uri $zipUrl -OutFile $zip;" ^
  "  Expand-Archive -Path $zip -DestinationPath $extractRoot -Force;" ^
  "  $src = (Get-ChildItem -Path $extractRoot -Directory | Select-Object -First 1).FullName;" ^
  "  if (-not $src -or -not (Test-Path (Join-Path $src 'remote_script\AbletonWebRemote'))) { throw 'Unexpected archive layout' }" ^
  "  Copy-Item -Path (Join-Path $src '*') -Destination '%APP_DIR%' -Recurse -Force;" ^
  "  $targetBase = Join-Path $env:USERPROFILE 'Documents\Ableton\User Library\Remote Scripts';" ^
  "  $targetDir = Join-Path $targetBase 'AbletonWebRemote';" ^
  "  New-Item -ItemType Directory -Path $targetBase -Force | Out-Null;" ^
  "  if (Test-Path $targetDir) { Remove-Item -Path $targetDir -Recurse -Force };" ^
  "  Copy-Item -Path (Join-Path '%APP_DIR%' 'remote_script\AbletonWebRemote') -Destination $targetDir -Recurse -Force;" ^
  "  Write-Host 'Updated Ableton Remote Script in:' $targetDir;" ^
  "  Write-Host ('Updated to ' + $label + '!');" ^
  "} finally { Remove-Item -Path $tmp -Recurse -Force -ErrorAction SilentlyContinue }"

if errorlevel 1 (
  echo.
  echo ERROR: Could not download or apply update. Check your internet connection.
  pause
  exit /b 1
)

echo.
echo ============================================================
echo   Update complete!
echo ============================================================
echo   If Ableton Live 12 is open, restart it once so the
echo   updated Remote Script loads.
echo.
pause
