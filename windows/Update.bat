@echo off
setlocal

for %%I in ("%~dp0..") do set "APP_DIR=%%~fI"
set "REPO=skrohn/ableton-web-remote"
set "BRANCH=main"
set "ZIP_URL=https://github.com/%REPO%/archive/refs/heads/%BRANCH%.zip"

echo ============================================================
echo   Ableton Web Remote - Updater (Windows)
echo ============================================================
echo.
echo Downloading latest version from GitHub (%REPO%)...

powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$ErrorActionPreference = 'Stop';" ^
  "$tmp = Join-Path ([System.IO.Path]::GetTempPath()) ('awr-' + [guid]::NewGuid().ToString());" ^
  "New-Item -ItemType Directory -Path $tmp | Out-Null;" ^
  "try {" ^
  "  $zip = Join-Path $tmp 'latest.zip';" ^
  "  Invoke-WebRequest -Uri '%ZIP_URL%' -OutFile $zip;" ^
  "  Expand-Archive -Path $zip -DestinationPath $tmp -Force;" ^
  "  $src = Join-Path $tmp 'ableton-web-remote-%BRANCH%';" ^
  "  Copy-Item -Path (Join-Path $src '*') -Destination '%APP_DIR%' -Recurse -Force;" ^
  "  $targetBase = Join-Path $env:USERPROFILE 'Documents\Ableton\User Library\Remote Scripts';" ^
  "  $targetDir = Join-Path $targetBase 'AbletonWebRemote';" ^
  "  New-Item -ItemType Directory -Path $targetBase -Force | Out-Null;" ^
  "  if (Test-Path $targetDir) { Remove-Item -Path $targetDir -Recurse -Force };" ^
  "  Copy-Item -Path (Join-Path '%APP_DIR%' 'remote_script\AbletonWebRemote') -Destination $targetDir -Recurse -Force;" ^
  "  Write-Host 'Updated Ableton Remote Script in:' $targetDir;" ^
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
